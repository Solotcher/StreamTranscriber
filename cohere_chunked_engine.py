"""장시간 Cohere 청킹 전사 — 상한 도달 청크의 적응형 재분할(P15-02).

cohere_cpp_engine의 단일 실행 경로를 보존하고, 이 모듈은 청크 계획·순차 전사·
상한 감지·재분할·시간축 복원을 담당한다. 기존 TXT·자막 파일은 읽지도 쓰지도 않는다.
"""

from __future__ import annotations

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


@dataclass
class ChunkedResult:
    """청킹 전사 최종 결과 — 부분 결과 여부를 명시한다."""

    status: str  # "ok" | "incomplete" | "cancelled"
    duration_sec: float
    segments: tuple[tuple[float, float, str], ...] = ()  # 원본 시간축(초)
    full_text: str = ""
    chunks: tuple[ChunkOutcome, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    truncated_chunks: int = 0
    elapsed_sec: float = 0.0

    @property
    def audio_complete(self) -> bool:
        """모든 청크가 성공했을 때만 True — 부분 결과는 완성이 아니다."""
        return self.status == "ok"


def transcribe_chunk_wav(
    chunk_wav: Path, model: Path, cli: Path, *,
    cancel_event: threading.Event | None = None, timeout_sec: float | None = None,
) -> ChunkOutcome:
    """청크 WAV 1개를 전사한다 — 어댑터의 verify→spawn→parse 계약을 재사용한다."""
    import cohere_cpp_engine as adapter

    started = time.monotonic()
    try:
        result = adapter.transcribe_video_cohere(
            chunk_wav, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)
    except adapter.CohereCancelled:
        return ChunkOutcome(first=0, last=0, status="cancelled",
                            elapsed_sec=time.monotonic() - started)
    except adapter.CohereEngineError as exc:
        message = str(exc)
        status = "error"
        # 상한 도달: 종료 1 + truncated 경고. 부분 출력을 완성으로 쓰지 않는다.
        if "비정상 종료" in message:
            status = "truncated"  # CLI rc=1 — stderr 경고는 호출부가 함께 확인
        return ChunkOutcome(first=0, last=0, status=status, error=message,
                            elapsed_sec=time.monotonic() - started)
    return ChunkOutcome(first=0, last=0, status="ok", text=result.text,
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
    final_segments: list[tuple[float, float, str]] = []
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
                return _cancelled(plan, outcomes, overall_started)
            outcomes.append(ChunkOutcome(
                first=first, last=last, status=outcome.status, text=outcome.text,
                segments=outcome.segments, error=outcome.error,
                elapsed_sec=outcome.elapsed_sec, depth=outcome.depth))
            offset = first / chunking.RATE
            if outcome.status == "ok":
                final_segments.extend(
                    (round(s + offset, 3), round(e + offset, 3), t)
                    for s, e, t in outcome.segments)
            elif outcome.status == "truncated":
                truncated_count += 1
                warnings.append(
                    f"청크 {index}({first / chunking.RATE:.1f}~{last / chunking.RATE:.1f}초) "
                    "출력 상한 도달 — 재분할 후에도 회수 실패, 부분 결과 제외")

    failed = [o for o in outcomes if o.status not in ("ok",)]
    status = "ok" if not failed else ("cancelled" if any(o.status == "cancelled" for o in failed) else "incomplete")
    return ChunkedResult(
        status=status, duration_sec=plan.total_sec,
        segments=tuple(sorted(final_segments)),
        full_text=" ".join(t for _, _, t in sorted(final_segments)),
        chunks=tuple(outcomes), warnings=tuple(warnings),
        truncated_chunks=truncated_count,
        elapsed_sec=time.monotonic() - overall_started)


def _transcribe_range_with_retry(
    wav: Path, work: Path, first: int, last: int, model: Path, cli: Path, *,
    min_chunk_sec: float, max_depth: int,
    cancel_event: threading.Event | None, timeout_per_chunk: float | None,
    piece_name: str,
) -> ChunkOutcome:
    """청크 1개 전사 + 상한 도달 시 적응형 재분할. 모든 자식이 성공해야 부모 성공."""
    piece = work / piece_name
    chunking.write_chunk_wav(chunking.read_chunk(wav, first, last), piece)
    outcome = transcribe_chunk_wav(piece, model, cli, cancel_event=cancel_event,
                                   timeout_sec=timeout_per_chunk)
    if outcome.status != "truncated" or max_depth <= 0:
        return outcome
    # 상한 도달 — 더 짧은 조각으로 재분할(원본 샘플 범위 보존)
    sub_ranges = chunking.split_range(first, last, depth=min(max_depth, 1),
                                      min_chunk_sec=min_chunk_sec)
    if len(sub_ranges) <= 1:
        return outcome  # 더 나눌 수 없다 — truncated 유지
    child_segments: list[tuple[float, float, str]] = []
    child_text: list[str] = []
    for sub_index, (a, b) in enumerate(sub_ranges):
        if cancel_event is not None and cancel_event.is_set():
            return ChunkOutcome(first=first, last=last, status="cancelled",
                                elapsed_sec=outcome.elapsed_sec)
        sub_piece = work / f"{piece.stem}-part{sub_index}.wav"
        chunking.write_chunk_wav(chunking.read_chunk(wav, a, b), sub_piece)
        sub = transcribe_chunk_wav(sub_piece, model, cli, cancel_event=cancel_event,
                                   timeout_sec=timeout_per_chunk)
        if sub.status == "cancelled":
            return ChunkOutcome(first=first, last=last, status="cancelled",
                                elapsed_sec=outcome.elapsed_sec)
        if sub.status != "ok":
            # 자식 실패 → 부모 성공 아님. 부분 출력을 완성으로 쓰지 않는다.
            return ChunkOutcome(first=first, last=last, status=sub.status,
                                error=f"재분할 실패(부분 {sub_index}): {sub.error}",
                                elapsed_sec=outcome.elapsed_sec, depth=1)
        child_segments.extend(sub.segments)
        child_text.append(sub.text)
    return ChunkOutcome(first=first, last=last, status="ok",
                        text=" ".join(child_text), segments=tuple(child_segments),
                        elapsed_sec=outcome.elapsed_sec, depth=1)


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
        elapsed_sec=time.monotonic() - started)


@contextmanager
def tempfile_workdir():
    """청크 작업용 임시 디렉터리 — 종료 시 정리."""
    with tempfile.TemporaryDirectory(prefix="st-cohere-chunk-") as temp:
        yield Path(temp)


def timestamp_type() -> str:
    return TIMESTAMP_SEGMENT


def wav_duration(wav: Path) -> float:
    with wave.open(str(wav), "rb") as audio:
        return audio.getnframes() / chunking.RATE
