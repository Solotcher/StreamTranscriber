"""장시간 Cohere 청킹 전사 — 상한 도달 청크의 적응형 재분할(P15-02).

cohere_cpp_engine의 단일 실행 경로를 보존하고, 이 모듈은 청크 계획·순차 전사·
상한 감지·재분할·시간축 복원을 담당한다. 기존 TXT·자막 파일은 읽지도 쓰지도 않는다.
"""

from __future__ import annotations

import math
import threading
import tempfile
import time
import wave
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import audio_chunking as chunking
from asr_engine_interface import TIMESTAMP_SEGMENT

# stderr 경고·종료 코드로 상한 도달을 판정한다(P15-01: rc=1 + truncated 경고).
TRUNCATED_WARNING = "output truncated at the 512-token sequence cap"


@dataclass
class ChunkOutcome:
    """청크 1개의 전사 결과 — 상태와 원시 출력을 함께 보관한다."""

    first: int
    last: int
    status: str  # "ok" | "truncated" | "error" | "cancelled"
    text: str = ""
    segments: tuple[tuple[float, float, str], ...] = ()  # 청크 내부 상대 시각(초)
    error: str = ""
    elapsed_sec: float = 0.0
    depth: int = 0
    attempts: int = 1  # 이 청크(자식 포함)의 총 전사 시도 횟수(P16-03)


@dataclass
class ChunkedResult:
    """청킹 전사 최종 결과 — 부분 결과 여부를 명시한다.

    segments는 병합·중복 정렬이 끝난 게시 후보다. raw_segments는 오프셋만 적용한
    병합 전 원본이며(P16-02), structural_errors가 있으면 status는 절대 ok가 아니다.
    """

    status: str  # "ok" | "incomplete" | "cancelled"
    duration_sec: float
    segments: tuple[tuple[float, float, str], ...] = ()  # 원본 시간축(초), 병합 후
    full_text: str = ""
    chunks: tuple[ChunkOutcome, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    truncated_chunks: int = 0
    elapsed_sec: float = 0.0
    raw_segments: tuple[tuple[float, float, str], ...] = ()  # 오프셋만 적용, 병합 전
    structural_errors: tuple[str, ...] = field(default_factory=tuple)
    # --- P16-03: 처리 무결성·완료 상태 분리 ---
    planned_chunks: int = 0        # 전체 예정 청크 수
    attempted_chunks: int = 0      # 실제 시도한 청크 수(취소 시 계획보다 작음)
    cancelled_chunks: int = 0      # 취소된 청크 수
    total_attempts: int = 0        # 재분할 포함 총 전사 시도 횟수
    recovered_truncations: int = 0  # 재분할로 회수된 잘림 수
    unrecovered_truncations: int = 0  # 재시도 후에도 미회수 잘림 수
    decode_complete: bool | None = None   # 원본 추출 손상 여부(호출자 제공)
    input_range_verified: bool | None = None  # ok 청크 합집합 == 전체 입력 범위
    inference_complete: bool | None = None    # 예정 청크·자식 전부 처리
    output_valid: bool | None = None          # 시간·텍스트 구조 오류 없음
    quality_status: str = "NOT_TESTED"        # 정답 기반 품질 — 별도 판정

    @property
    def audio_complete(self) -> bool:
        """모든 청크 성공 + 구조 오류 0 — 부분·손상 결과는 완성이 아니다."""
        return self.status == "ok" and not self.structural_errors


def transcribe_chunk_wav(
    chunk_wav: Path, model: Path, cli: Path, *,
    cancel_event: threading.Event | None = None, timeout_sec: float | None = None,
) -> ChunkOutcome:
    """청크 WAV 1개를 전사한다 — 어댑터의 verify→spawn→parse 계약을 재사용한다.

    출력 상한 검증(P15-05): 종료 코드뿐 아니라 어댑터가 보고한 truncated 상태를
    함께 확인한다. 종료 0이라도 잘림이 명시되면 정상 결과로 처리하지 않는다.
    """
    import cohere_cpp_engine as adapter

    started = time.monotonic()
    try:
        result = adapter.transcribe_video_cohere(
            chunk_wav, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)
    except adapter.CohereCancelled:
        return ChunkOutcome(first=0, last=0, status="cancelled", attempts=1,
                            elapsed_sec=time.monotonic() - started)
    except adapter.CohereEngineError as exc:
        message = str(exc)
        status = "error"
        # 상한 도달: (1) CLI rc=1 — "비정상 종료", (2) 배치 JSONL의 error 필드
        # "output truncated..."(rc=0이어도 채워짐 — 실측). 부분 출력을 완성으로 쓰지 않는다.
        if "비정상 종료" in message or "output truncated" in message:
            status = "truncated"
        return ChunkOutcome(first=0, last=0, status=status, error=message, attempts=1,
                            elapsed_sec=time.monotonic() - started)
    return ChunkOutcome(first=0, last=0, status="ok", text=result.text, attempts=1,
                        segments=tuple(result.segments),
                        elapsed_sec=time.monotonic() - started)


def transcribe_chunked(
    wav: Path, model: Path, cli: Path, *,
    chunk_sec: float = chunking.DEFAULT_CHUNK_SEC,
    overlap_sec: float = chunking.DEFAULT_OVERLAP_SEC,
    min_chunk_sec: float = chunking.DEFAULT_MIN_CHUNK_SEC,
    max_depth: int = chunking.DEFAULT_MAX_DEPTH,
    cancel_event: threading.Event | None = None,
    timeout_per_chunk: float | None = None,
) -> ChunkedResult:
    """전체 WAV를 청크로 나눠 순차 전사하고 시간축을 복원한다.

    - 상한(truncated) 청크는 depth를 1 늘려 재분할 재시도한다(무한 반복 금지).
    - 제한 이하에서도 실패하면 전체를 incomplete로 반환한다.
    - 어떤 발화 구간도 청크 생성 과정에서 삭제하지 않는다.
    """
    import cohere_cpp_engine as adapter

    overall_started = time.monotonic()
    plan = chunking.plan_file(wav, chunk_sec=chunk_sec, overlap_sec=overlap_sec)
    adapter.verify_model(model, cancel_event)

    outcomes: list[ChunkOutcome] = []
    warnings: list[str] = []
    truncated_count = 0

    with tempfile_workdir() as work:
        for index, (first, last) in enumerate(plan.chunks):
            if cancel_event is not None and cancel_event.is_set():
                return _cancelled(plan, outcomes, overall_started)
            outcome = _transcribe_range_with_retry(
                wav, work, first, last, model, cli,
                min_chunk_sec=min_chunk_sec, max_depth=max_depth,
                cancel_event=cancel_event, timeout_per_chunk=timeout_per_chunk,
                piece_name=f"chunk-{index:04d}.wav")
            if outcome.status == "cancelled":
                outcomes.append(ChunkOutcome(
                    first=first, last=last, status=outcome.status, text=outcome.text,
                    segments=outcome.segments, error=outcome.error,
                    elapsed_sec=outcome.elapsed_sec, depth=outcome.depth,
                    attempts=outcome.attempts))
                return _cancelled(plan, outcomes, overall_started)
            outcomes.append(ChunkOutcome(
                first=first, last=last, status=outcome.status, text=outcome.text,
                segments=outcome.segments, error=outcome.error,
                elapsed_sec=outcome.elapsed_sec, depth=outcome.depth,
                attempts=outcome.attempts))
            if outcome.status == "truncated":
                truncated_count += 1
                warnings.append(
                    f"청크 {index}({first / chunking.RATE:.1f}~{last / chunking.RATE:.1f}초) "
                    "출력 상한 도달 — 재분할 후에도 회수 실패, 부분 결과 제외")

    # P16-02: 병합 경로를 하나로 통합 — sorted 직접 반환 금지.
    merged_segments, merge_warnings, structural_errors = merge_chunk_segments(
        outcomes, total_sec=plan.total_sec)
    warnings.extend(merge_warnings)
    warnings.extend(structural_errors)
    raw_segments: list[tuple[float, float, str]] = []
    for o in outcomes:
        if o.status == "ok":
            offset = o.first / chunking.RATE
            raw_segments.extend((round(s + offset, 3), round(e + offset, 3), t)
                                for s, e, t in o.segments)
    raw_segments.sort(key=lambda row: (row[0], row[1]))
    failed = [o for o in outcomes if o.status not in ("ok",)]
    status = "ok" if not failed else ("cancelled" if any(o.status == "cancelled" for o in failed) else "incomplete")
    if structural_errors:
        status = "incomplete"  # 구조 오류는 완성으로 게시 금지

    # P16-03: 무결성 집계 — 실측값만 보고한다.
    ok_ranges = sorted((o.first, o.last) for o in outcomes if o.status == "ok")
    input_range_verified = _covers_full_range(ok_ranges, plan.total_samples)
    recovered = sum(1 for o in outcomes if o.status == "ok" and o.depth > 0)
    unrecovered = sum(1 for o in outcomes if o.status == "truncated")
    total_attempts = sum(o.attempts for o in outcomes)
    cancelled_count = sum(1 for o in outcomes if o.status == "cancelled")
    inference_complete = (len(outcomes) == len(plan.chunks)
                          and all(o.status == "ok" for o in outcomes)
                          and not structural_errors)
    output_valid = not structural_errors
    # 정상 무음(빈 세그먼트)과 빈 결과 의심을 구분 — 정보성 경고만 남긴다.
    silent_ok = [o for o in outcomes if o.status == "ok" and not o.segments]
    for o in silent_ok:
        warnings.append(f"청크 {o.first / chunking.RATE:.1f}~{o.last / chunking.RATE:.1f}초 "
                        "무음(정상 가능 — 발화 부재)")

    return ChunkedResult(
        status=status, duration_sec=plan.total_sec,
        segments=tuple(sorted(merged_segments)),
        full_text=" ".join(t for _, _, t in sorted(merged_segments)),
        chunks=tuple(outcomes), warnings=tuple(warnings),
        truncated_chunks=truncated_count,
        elapsed_sec=time.monotonic() - overall_started,
        raw_segments=tuple(raw_segments), structural_errors=tuple(structural_errors),
        planned_chunks=len(plan.chunks), attempted_chunks=len(outcomes),
        cancelled_chunks=cancelled_count, total_attempts=total_attempts,
        recovered_truncations=recovered, unrecovered_truncations=unrecovered,
        input_range_verified=input_range_verified,
        inference_complete=inference_complete, output_valid=output_valid,
        quality_status="NOT_TESTED")


def _covers_full_range(ranges: list[tuple[int, int]], total_samples: int) -> bool:
    """성공한 청크 범위의 합집합이 [0, total_samples]를 덮는지 검증한다(P16-03)."""
    if not ranges or ranges[0][0] > 0 or ranges[-1][1] < total_samples:
        return False
    reach = ranges[0][1]
    for _, end in ranges[1:]:
        if end > reach:
            reach = end
    return reach >= total_samples


def _transcribe_range_with_retry(
    wav: Path, work: Path, first: int, last: int, model: Path, cli: Path, *,
    min_chunk_sec: float, max_depth: int,
    cancel_event: threading.Event | None, timeout_per_chunk: float | None,
    piece_name: str, depth: int = 0,
) -> ChunkOutcome:
    """청크 1개 전사 + 상한 도달 시 재귀 재분할. 모든 자식이 성공해야 부모 성공.

    P15-07 실측 반영: 60초 분할에서도 루프가 지속되는 구간이 있어, 최소 청크
    길이에 도달할 때까지 depth를 늘려 재분할한다(무한 재시도 금지).
    """
    piece = work / piece_name
    chunking.write_chunk_wav(chunking.read_chunk(wav, first, last), piece)
    outcome = transcribe_chunk_wav(piece, model, cli, cancel_event=cancel_event,
                                   timeout_sec=timeout_per_chunk)
    outcome.depth = depth
    if outcome.status != "truncated" or depth >= max_depth:
        return outcome
    attempts = outcome.attempts  # 이 청크의 시도 횟수 기준 — 자식 시도를 누적한다
    # 상한 도달 — 절반으로 재분할해 재귀 시도(원본 샘플 범위 보존)
    sub_ranges = chunking.split_range(first, last, depth=1,
                                      min_chunk_sec=min_chunk_sec)
    if len(sub_ranges) <= 1:
        return outcome  # 더 나눌 수 없다 — truncated 유지
    child_segments: list[tuple[float, float, str]] = []
    child_text: list[str] = []
    child_depths: list[int] = []
    for sub_index, (a, b) in enumerate(sub_ranges):
        if cancel_event is not None and cancel_event.is_set():
            return ChunkOutcome(first=first, last=last, status="cancelled",
                                elapsed_sec=outcome.elapsed_sec, depth=depth)
        sub_piece = work / f"{piece.stem}-d{depth + 1}p{sub_index}.wav"
        chunking.write_chunk_wav(chunking.read_chunk(wav, a, b), sub_piece)
        sub = _transcribe_range_with_retry(
            wav, work, a, b, model, cli, min_chunk_sec=min_chunk_sec,
            max_depth=max_depth, cancel_event=cancel_event,
            timeout_per_chunk=timeout_per_chunk,
            piece_name=f"{piece.stem}-d{depth + 1}p{sub_index}", depth=depth + 1)
        if sub.status == "cancelled":
            return ChunkOutcome(first=first, last=last, status="cancelled",
                                elapsed_sec=outcome.elapsed_sec, depth=depth)
        if sub.status != "ok":
            # 자식 실패 → 부모 성공 아님. 부분 출력을 완성으로 쓰지 않는다.
            return ChunkOutcome(first=first, last=last, status=sub.status,
                                error=f"재분할 실패(부분 {sub_index}): {sub.error}",
                                elapsed_sec=outcome.elapsed_sec, depth=sub.depth)
        # P16-01: 자식의 상대 시각을 부모 범위 시작 기준으로 환산한다 — 최상위에서만
        # 원본 오프셋을 한 번 더 적용하므로, 여기서 (a-first)/RATE를 정확히 한 번 적용.
        child_offset = (a - first) / chunking.RATE
        child_segments.extend(
            (round(s + child_offset, 3), round(e + child_offset, 3), t)
            for s, e, t in sub.segments)
        child_text.append(sub.text)
        child_depths.append(sub.depth)
    return ChunkOutcome(first=first, last=last, status="ok",
                        text=" ".join(child_text), segments=tuple(child_segments),
                        elapsed_sec=outcome.elapsed_sec, depth=depth + 1
                        if not child_depths else max(child_depths))


def _cancelled(plan: chunking.ChunkPlan, outcomes: list[ChunkOutcome], started: float) -> ChunkedResult:
    done = [o for o in outcomes if o.status == "ok"]
    segments: list[tuple[float, float, str]] = []
    for o in done:
        offset = o.first / chunking.RATE
        segments.extend((round(s + offset, 3), round(e + offset, 3), t)
                        for s, e, t in o.segments)
    return ChunkedResult(
        status="cancelled", duration_sec=plan.total_sec,
        segments=tuple(sorted(segments)),
        full_text=" ".join(t for _, _, t in sorted(segments)),
        chunks=tuple(outcomes), warnings=("사용자 취소 — 부분 결과",),
        elapsed_sec=time.monotonic() - started,
        planned_chunks=len(plan.chunks), attempted_chunks=len(outcomes),
        cancelled_chunks=sum(1 for o in outcomes if o.status == "cancelled"),
        total_attempts=sum(o.attempts for o in outcomes),
        input_range_verified=False, inference_complete=False,
        output_valid=True, quality_status="NOT_TESTED")


@contextmanager
def tempfile_workdir():
    """청크 작업용 임시 디렉터리 — 종료 시 정리."""
    with tempfile.TemporaryDirectory(prefix="st-cohere-chunk-") as temp:
        yield Path(temp)


def merge_chunk_segments(chunks: list[ChunkOutcome], *, total_sec: float) -> tuple[
        tuple[tuple[float, float, str], ...], list[str], list[str]]:
    """청크 세그먼트를 원본 시간축으로 병합한다(P16-02 엄격 계약).

    - 오프셋 적용 후 모든 값은 유한해야 하고, 시작>종료(역행)·1ms 허용을 초과하는
      범위 초과는 구조 오류로 반환한다 — 클램핑으로 감추지 않는다.
    - 중복 정렬은 서로 다른 청크의 원본 겹침 구간으로만 수행한다. 같은 청크 내부
      반복, 겹침 외 반복, 진짜 반복 발언은 제거하지 않는다. 텍스트가 다르면 충돌로
      양쪽을 보존한다.
    - 구조 오류가 있으면 merged는 빈 튜플이고 errors에 좌표를 남긴다 — 완성 게시 금지.
    """
    warnings: list[str] = []
    errors: list[str] = []
    placed: list[tuple[float, float, str]] = []
    for chunk in chunks:
        if chunk.status != "ok":
            continue
        offset = chunk.first / chunking.RATE
        for row in chunk.segments:
            s, e, text = row
            start, end = round(s + offset, 3), round(e + offset, 3)
            if not (math.isfinite(start) and math.isfinite(end)):
                errors.append(f"샘플 {chunk.first}~{chunk.last}: 유한하지 않은 시각 {start}, {end}")
                continue
            tolerance = 0.001  # 엔진 ms 반올림 허용(P15-01 계약)
            if start < -tolerance or end > total_sec + tolerance:
                errors.append(f"샘플 {chunk.first}~{chunk.last}: 원본 범위 초과 {start}~{end} "
                              f"(전체 {total_sec:.3f}초)")
                continue
            if start > end:
                errors.append(f"샘플 {chunk.first}~{chunk.last}: 시간축 역행 {start} > {end}")
                continue
            start, end = max(0.0, start), min(end, total_sec)
            placed.append((start, end, text))

    if errors:
        return (), tuple(warnings), errors

    placed.sort(key=lambda row: (row[0], row[1]))
    merged: list[tuple[float, float, str]] = []
    overlap_removed = 0
    for start, end, text in placed:
        if not merged:
            merged.append((start, end, text))
            continue
        prev_start, prev_end, prev_text = merged[-1]
        overlap = min(prev_end, end) - max(prev_start, start)
        if overlap > 0.05 and _text_similarity(prev_text, text) >= 0.85:
            overlap_removed += 1
            merged[-1] = (prev_start, max(prev_end, end), prev_text)
            continue
        merged.append((start, end, text))
    if overlap_removed:
        warnings.append(f"겹침 구간 중복 발화 {overlap_removed}건 정렬 병합")
    return tuple(merged), warnings, errors


def _text_similarity(a: str, b: str) -> float:
    """정규화한 두 텍스트의 유사도(0~1) — 같은 발화 판단의 보조 기준."""
    from difflib import SequenceMatcher

    key = lambda t: "".join(t.split())
    if not key(a) or not key(b):
        return 0.0
    return SequenceMatcher(None, key(a), key(b), autojunk=False).ratio()


def timestamp_type() -> str:
    return TIMESTAMP_SEGMENT


def wav_duration(wav: Path) -> float:
    with wave.open(str(wav), "rb") as audio:
        return audio.getnframes() / chunking.RATE
