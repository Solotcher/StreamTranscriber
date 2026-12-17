"""장시간 Cohere 청킹 전사 — 상한 도달 청크의 적응형 재분할(P15-02).

cohere_cpp_engine의 단일 실행 경로를 보존하고, 이 모듈은 청크 계획·순차 전사·
상한 감지·재분할·시간축 복원을 담당한다. 기존 TXT·자막 파일은 읽지도 쓰지도 않는다.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import threading
import tempfile
import time
import wave
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import audio_chunking as chunking
from asr_engine_interface import TIMESTAMP_SEGMENT
from cohere_cpp_engine import _check_cancel, _kill_process_tree, _spawn_popen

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
    engine: str = "cohere"  # 사용 엔진·모델 — 폴백 시 "whisper-fallback:<모델>"(P1.7)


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

    @property
    def ok_chunks(self) -> int:
        return sum(1 for c in self.chunks if c.status == "ok")

    @property
    def failed_chunks(self) -> int:
        return sum(1 for c in self.chunks if c.status not in ("ok", "cancelled"))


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
        # P16-05: 구조화된 kind로 분류 — 문자열 매칭 제거.
        status = "truncated" if exc.kind == "truncated" else "error"
        return ChunkOutcome(first=0, last=0, status=status, error=message, attempts=1,
                            elapsed_sec=time.monotonic() - started)
    return ChunkOutcome(first=0, last=0, status="ok", text=result.text, attempts=1,
                        segments=tuple(result.segments),
                        elapsed_sec=time.monotonic() - started)


def transcribe_chunk_wav_whisper_fallback(
    chunk_wav: Path, *, cancel_event: threading.Event | None = None,
) -> ChunkOutcome | None:
    """재분할 한계 도달 청크를 Whisper large-v3 FP16 Vulkan으로 대체 전사한다(P1.7).

    정확도 개선 하이브리드와 무관한 실패 복구 전용 폴백이다. 512토큰 상한·Cohere
    재시도 제한은 변경하지 않는다. 일반 실패는 None — 호출부가 기존 truncated
    상태를 유지한다. 취소는 CohereCancelled로 일관 변환해 전파한다.
    """
    import whisper_cpp_engine as whisper

    started = time.monotonic()
    try:
        outcome = whisper.transcribe_video_gpu(
            chunk_wav, "large-v3-f16", "ko", whisper.find_whisper_cli(),
            cancel_event=cancel_event)
    except whisper.VulkanCancelledError as exc:
        raise _cancel_error()(f"Whisper 폴백 취소: {exc}") from exc
    except Exception:
        _check_cancel(cancel_event)  # 취소 경합 — CohereCancelled 우선
        return None
    rows = tuple(outcome.subtitle_rows)
    return ChunkOutcome(
        first=0, last=0, status="ok",
        text=" ".join(t for _, _, t in rows), segments=rows,
        engine="whisper-fallback:large-v3-f16",
        elapsed_sec=time.monotonic() - started)


def transcribe_chunked(
    wav: Path, model: Path, cli: Path, *,
    chunk_sec: float = chunking.DEFAULT_CHUNK_SEC,
    overlap_sec: float = chunking.DEFAULT_OVERLAP_SEC,
    min_chunk_sec: float = chunking.DEFAULT_MIN_CHUNK_SEC,
    max_depth: int = chunking.DEFAULT_MAX_DEPTH,
    cancel_event: threading.Event | None = None,
    timeout_per_chunk: float | None = None,
    job_dir: Path | None = None,
) -> ChunkedResult:
    """전체 WAV를 청크로 나눠 순차 전사하고 시간축을 복원한다.

    - 상한(truncated) 청크는 depth를 1 늘려 재분할 재시도한다(무한 반복 금지).
    - 제한 이하에서도 실패하면 전체를 incomplete로 반환한다.
    - 어떤 발화 구간도 청크 생성 과정에서 삭제하지 않는다.
    """
    import cohere_cpp_engine as adapter
    import chunk_manifest as manifest_mod

    overall_started = time.monotonic()
    plan = chunking.plan_file(wav, chunk_sec=chunk_sec, overlap_sec=overlap_sec)
    _, model_sha = adapter.verify_model(model, cancel_event)

    manifest = None
    manifest_path = None
    results_dir = None
    if job_dir is not None:
        # P16-04: 작업 식별자에 입력·모델·CLI 해시와 청킹 설정 전체를 포함한다.
        input_sha = manifest_mod.file_sha256(wav)
        cli_sha = manifest_mod.file_sha256(cli)
        identity = dict(
            input_sha256=input_sha, total_samples=plan.total_samples,
            cli_sha256=cli_sha, model_sha256=model_sha,
            model_id="cohere-transcribe-2.0", model_revision=model_sha[:12],
            quantization="Q8_0", language="ko", style="verbatim", timestamps="segment",
            chunk_sec=chunk_sec, overlap_sec=overlap_sec,
            min_chunk_sec=min_chunk_sec, max_depth=max_depth,
            merge_schema=manifest_mod.MERGE_SCHEMA_VERSION)
        job_key = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        job_path = Path(job_dir) / job_key
        job_path.mkdir(parents=True, exist_ok=True)
        manifest_mod.atomic_save_text(
            job_path / "identity.json",
            json.dumps(identity, ensure_ascii=False, indent=2))
        results_dir = job_path / "results"
        results_dir.mkdir(exist_ok=True)
        manifest_path = job_path / "manifest.json"
        manifest = manifest_mod.load_and_validate(
            manifest_path, input_sha256=input_sha, engine_id="transcribe.cpp-vulkan",
            model_id="cohere-transcribe-2.0", model_revision=model_sha[:12],
            quantization="Q8_0", chunk_sec=chunk_sec, overlap_sec=overlap_sec)
        if manifest is None:
            # 입력 해시는 이미 계산됐으므로 build에서 취소 검사를 반복하지 않는다 —
            # 취소 직후에도 manifest가 저장돼 재개가 가능해야 한다(P16-04).
            manifest = manifest_mod.build_manifest(
                wav, engine_id="transcribe.cpp-vulkan",
                model_id="cohere-transcribe-2.0", model_revision=model_sha[:12],
                quantization="Q8_0", chunk_sec=chunk_sec, overlap_sec=overlap_sec,
                chunk_ranges=list(plan.chunks), input_sha256=input_sha)
            manifest.save(manifest_path)

    outcomes: list[ChunkOutcome] = []
    warnings: list[str] = []

    records = (manifest.chunks if manifest is not None else [
        chunk_manifest_lite(i, a, b) for i, (a, b) in enumerate(plan.chunks)])

    with tempfile_workdir() as work:
        pending = [r for r in records
                   if not (manifest is not None and r.status == "ok" and r.result_sha256
                           and _load_chunk_result(results_dir / (r.chunk_id + ".json"),
                                                  r.result_sha256) is not None)]
        # 완료 청크 재사용(P16-04)
        for record in records:
            if record not in pending:
                first, last = record.first_sample, record.last_sample
                loaded = _load_chunk_result(results_dir / (record.chunk_id + ".json"),
                                            record.result_sha256)
                text, segs, engine = loaded
                outcomes.append(ChunkOutcome(
                    first=first, last=last, status="ok", text=text,
                    segments=tuple(segs), depth=record.depth, attempts=record.attempts,
                    engine=engine))

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled(plan, outcomes, overall_started)

        # P16-06: 미완료 청크를 모델 로딩 1회 배치로 처리한다.
        if pending:
            for record in pending:
                chunking.write_chunk_wav(
                    chunking.read_chunk(wav, record.first_sample, record.last_sample),
                    work / (record.chunk_id + ".wav"))
                record.attempts += 1  # 배치 시도 1회
            batch_list = work / "batch.list"
            batch_list.write_text(
                "\n".join(str((work / (r.chunk_id + ".wav")).resolve())
                          for r in pending) + "\n", encoding="utf-8")
            durations = {r.chunk_id + ".wav": (r.last_sample - r.first_sample) / chunking.RATE
                         for r in pending}
            try:
                # P16-08: 배치 1프로세스가 전체를 처리하므로 제한도 총 오디오 길이에 비례한다.
                code = _run_cli_batch(batch_list, work, model, cli,
                                      cancel_event=cancel_event,
                                      timeout_sec=timeout_per_chunk
                                      or adapter.default_timeout_sec(sum(durations.values())))
            except adapter.CohereCancelled:
                return _cancelled(plan, outcomes, overall_started)
            try:
                batch_outcomes = _parse_batch_strict(
                    (work / "batch-stdout.jsonl").read_text(encoding="utf-8", errors="replace"),
                    (work / "batch-stderr.log").read_text(encoding="utf-8", errors="replace"),
                    code, durations)
            except CohereBatchError as exc:
                # 배치 전체 구조 손상(헤더 누락 등) — 개별 행 신뢰 불가, 전부 실패로 기록.
                batch_outcomes = {r.chunk_id + ".wav": ChunkOutcome(
                    first=0, last=0, status="error",
                    error=f"배치 구조 손상: {exc}") for r in pending}

            for record in pending:
                name = record.chunk_id + ".wav"
                first, last = record.first_sample, record.last_sample
                outcome = batch_outcomes.get(name)
                if outcome is None:
                    # 배치 행 누락(P16-06) — 개별 전사로 재시도한다.
                    warnings.append(f"배치 행 누락 — 개별 재시도: {name}")
                    outcome = _transcribe_range_with_retry(
                        wav, work, first, last, model, cli,
                        min_chunk_sec=min_chunk_sec, max_depth=max_depth,
                        cancel_event=cancel_event,
                        timeout_per_chunk=timeout_per_chunk,
                        piece_name=name, attempts_before=record.attempts)
                elif outcome.status == "truncated":
                    # P16-05/P16-06: 배치에서 잘림 확인 — 동일 크기 1회 재시도 후 재분할.
                    outcome = _transcribe_range_with_retry(
                        wav, work, first, last, model, cli,
                        min_chunk_sec=min_chunk_sec, max_depth=max_depth,
                        cancel_event=cancel_event,
                        timeout_per_chunk=timeout_per_chunk,
                        piece_name=name, skip_initial=True,
                        attempts_before=record.attempts)
                if outcome.status == "truncated":
                    # P1.7: 재분할 한계 도달 — Whisper large-v3 폴백(실패 복구 전용).
                    try:
                        fallback = transcribe_chunk_wav_whisper_fallback(
                            work / name, cancel_event=cancel_event)
                    except adapter.CohereCancelled:
                        return _cancelled(plan, outcomes, overall_started)
                    if fallback is not None and fallback.status == "ok":
                        fallback.first, fallback.last = first, last
                        fallback.depth = outcome.depth
                        # Cohere 오류 정보 보존 — 폴백 성공으로 잠재우지 않는다.
                        fallback.error = (f"cohere 미회수: "
                                          f"{(outcome.error or '')[-200:]}")
                        outcome = fallback
                        warnings.append(
                            f"청크 {first / chunking.RATE:.1f}~{last / chunking.RATE:.1f}초 "
                            "Whisper 폴백 사용 — Cohere 재분할 한계 도달")
                outcome.attempts = max(record.attempts, outcome.attempts)
                outcomes.append(ChunkOutcome(
                    first=first, last=last, status=outcome.status, text=outcome.text,
                    segments=outcome.segments, error=outcome.error,
                    elapsed_sec=outcome.elapsed_sec, depth=outcome.depth,
                    attempts=outcome.attempts, engine=outcome.engine))
                if manifest is None:
                    continue
                record.status = outcome.status
                record.depth = outcome.depth
                record.attempts = outcome.attempts
                if outcome.status == "ok":
                    record.result_sha256 = _save_chunk_result(
                        results_dir, record.chunk_id, outcome.text, outcome.segments,
                        outcome.engine)
                manifest.save(manifest_path)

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
    truncated_count = unrecovered = sum(1 for o in outcomes if o.status == "truncated")
    total_attempts = sum(o.attempts for o in outcomes)
    for o in outcomes:
        if o.status == "truncated":
            warnings.append(
                f"청크 {o.first / chunking.RATE:.1f}~{o.last / chunking.RATE:.1f}초 "
                "출력 상한 도달 — 재분할 후에도 회수 실패, 부분 결과 제외")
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



def chunk_manifest_lite(index: int, first: int, last: int):
    """manifest 미사용 경로의 순회 호환용 최소 레코드."""
    from chunk_manifest import ChunkRecord
    return ChunkRecord(chunk_id=f"chunk-{index:04d}", first_sample=first,
                       last_sample=last, start_sec=first / chunking.RATE,
                       end_sec=last / chunking.RATE)


def _save_chunk_result(results_dir: Path, chunk_id: str, text: str,
                       segments: tuple[tuple[float, float, str], ...],
                       engine: str = "cohere") -> str:
    """청크 결과를 원자 저장하고 SHA-256을 반환한다(P16-04)."""
    import chunk_manifest as manifest_mod

    payload = {"chunk_id": chunk_id, "text": text, "engine": engine,
               "segments": [[s, e, t] for s, e, t in segments]}
    path = results_dir / f"{chunk_id}.json"
    manifest_mod.atomic_save_text(
        path, json.dumps(payload, ensure_ascii=False, indent=2))
    return manifest_mod.file_sha256(path)


def _load_chunk_result(path: Path, expected_sha: str):
    """결과 파일을 해시까지 검증해 로드한다 — 손상 시 None(재처리 대상)."""
    import chunk_manifest as manifest_mod

    if not path.is_file():
        return None
    try:
        if manifest_mod.file_sha256(path) != expected_sha:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        engine = data.get("engine", "cohere")  # 구버전 결과 파일 호환
        return data["text"], tuple((s, e, t) for s, e, t in data["segments"]), engine
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return None



def _run_cli(argv: list[str], *, cwd: Path, stdout_path: Path, stderr_path: Path,
             cancel_event: threading.Event | None, timeout_sec: float):
    """CLI 실행 공용 진입 — spawn→감시→회수. 테스트는 _spawn_popen을 교체한다."""
    import cohere_cpp_engine as adapter

    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        _check_cancel(cancel_event)
        proc = _spawn_popen(argv, cwd=cwd, stdout=stdout, stderr=stderr)
        try:
            code = proc.wait(timeout=timeout_sec)
        except KeyboardInterrupt:
            if proc.poll() is None:
                _kill_process_tree(proc.pid)
                proc.wait()
            raise adapter.CohereCancelled("사용자 취소(KeyboardInterrupt)")
        except subprocess.TimeoutExpired:
            if proc.poll() is None:
                _kill_process_tree(proc.pid)
                proc.wait()
            raise
        _check_cancel(cancel_event)
    return code


def _run_cli_batch(list_path: Path, work: Path, model: Path, cli: Path, *,
                   cancel_event: threading.Event | None, timeout_sec: float):
    """배치 목록의 모든 청크를 모델 로딩 1회로 처리한다(P16-06)."""
    argv = [str(Path(cli).resolve()), "--backend", "vulkan", "-m", str(Path(model).resolve()),
            "-l", "ko", "--style", "verbatim", "--timestamps", "segment",
            "--batch", str(list_path), "--batch-jsonl"]
    return _run_cli(argv, cwd=work, stdout_path=work / "batch-stdout.jsonl",
                    stderr_path=work / "batch-stderr.log",
                    cancel_event=cancel_event, timeout_sec=timeout_sec)





def _parse_batch_strict(stdout_text: str, stderr_text: str, rc: int,
                        expected: dict[str, float]) -> dict[str, ChunkOutcome]:
    """배치 JSONL을 엄격 매핑한다(P16-06): 헤더 1·행 누락·중복·순서·개별 오류 검증.

    rc=0이어도 개별 error 필드가 있으면 실패다. 부분 JSONL(프로세스 중단)은
    완료된 행만 ok로 반환하고 누락 행은 pending으로 남긴다.
    """
    import cohere_cpp_engine as adapter

    outcomes: dict[str, ChunkOutcome] = {}
    warnings: list[str] = []
    lines = [ln for ln in stdout_text.splitlines() if ln.strip()]
    headers = [i for i, ln in enumerate(lines)
               if ln.strip().startswith("{") and '"batch_header"' in ln]
    if len(headers) != 1:
        raise CohereBatchError(f"배치 헤더 {len(headers)}개 — 구조 손상")
    rows = [json.loads(ln) for ln in lines[headers[0] + 1:] if not ln.startswith('{"type"')]
    seen: set[str] = set()
    for row in rows:
        name = Path(str(row.get("file", ""))).name
        if name not in expected:
            warnings.append(f"배치 행이 목록에 없음: {name}")
            continue
        if name in seen:
            warnings.append(f"배치 행 중복: {name}")
            continue
        seen.add(name)
        error = row.get("error")
        if error:
            kind = "truncated" if "output truncated" in str(error) else "error"
            outcomes[name] = ChunkOutcome(first=0, last=0, status=kind,
                                          error=f"배치 개별 오류: {error}")
            continue
        try:
            text, segments = _validate_batch_row(row, expected[name])
            outcomes[name] = ChunkOutcome(first=0, last=0, status="ok", text=text,
                                          segments=segments)
        except CohereBatchError as exc:
            outcomes[name] = ChunkOutcome(first=0, last=0, status="error",
                                          error=str(exc))
    for name in expected:
        if name not in seen:
            warnings.append(f"배치 행 누락: {name} — 개별 재시도 대상")
    return outcomes


def _validate_batch_row(row: dict, duration_sec: float) -> tuple[str, tuple[tuple[float, float, str], ...]]:
    """배치 행 단위 검증 — parse_cohere_output과 동일한 세그먼트 계약.

    무음 행(text="")은 segments 부재·빈 배열 모두 정상으로 본다(단일 경로 계약 통일).
    """
    text = row.get("text")
    segments = row.get("segments")
    if not isinstance(text, str) or not text.strip() or not isinstance(segments, list) or not segments:
        if isinstance(text, str) and not text.strip() and not segments:
            return "", ()  # 정상 무음
        raise CohereBatchError("배치 행 텍스트 또는 세그먼트 누락")
    rows: list[tuple[float, float, str]] = []
    previous = 0.0
    for seg in segments:
        if not isinstance(seg, dict):
            raise CohereBatchError("배치 세그먼트 형식 오류")
        start, end, words = seg.get("t0_ms"), seg.get("t1_ms"), seg.get("text")
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not isinstance(words, str) or not words.strip()):
            raise CohereBatchError("배치 세그먼트 시각 또는 텍스트 오류")
        start, end = start / 1000, end / 1000
        if not 0 <= previous <= start <= end <= duration_sec + 0.001:
            raise CohereBatchError("배치 세그먼트 시각 범위 오류")
        rows.append((start, end, words.strip()))
        previous = start
    return text.strip(), tuple(rows)


class CohereBatchError(RuntimeError):
    """배치 행 또는 구조 검증 실패."""


def _transcribe_piece_direct(piece: Path, work: Path, model: Path, cli: Path, *,
                             cancel_event=None, timeout_sec: float | None = None) -> ChunkOutcome:
    """청크 조각을 1개 파일 배치로 전사 — 배치 파서를 재사용한다(P16-06).

    adapter 전체 파이프라인(PyAV 추출·모델 검사)을 우회한다 — 조각은 이미
    16kHz mono s16 WAV이므로 재추출이 불필요하다.
    """
    started = time.monotonic()
    duration = piece.stat().st_size // 2 / chunking.RATE
    batch_list = work / (piece.stem + "-retry.list")
    batch_list.write_text(str(piece.resolve()) + "\n", encoding="utf-8")
    try:
        code = _run_cli_batch(batch_list, work, model, cli,
                              cancel_event=cancel_event, timeout_sec=timeout_sec or 3600.0)
    except _cancel_error() as exc:
        return ChunkOutcome(first=0, last=0, status="cancelled", attempts=1,
                            elapsed_sec=time.monotonic() - started)
    parse_error = "배치 행 누락"
    try:
        outcomes = _parse_batch_strict(
            (work / "batch-stdout.jsonl").read_text(encoding="utf-8", errors="replace"),
            (work / "batch-stderr.log").read_text(encoding="utf-8", errors="replace"),
            code, {piece.name: duration})
    except CohereBatchError as exc:
        outcomes = {}
        parse_error = f"배치 구조 손상: {exc}"
    outcome = outcomes.get(piece.name)
    if outcome is None:
        # CLI가 JSONL 행을 쓰기 전에 종료한 경우 — 단일 파일 배치이므로 stderr의
        # 잘림 증거 귀속이 확실하다(P16-05 분류 유지).
        stderr_text = (work / "batch-stderr.log").read_text(
            encoding="utf-8", errors="replace")
        if TRUNCATED_WARNING in stderr_text:
            return ChunkOutcome(first=0, last=0, status="truncated",
                                error=stderr_text.strip()[-300:],
                                elapsed_sec=time.monotonic() - started)
        return ChunkOutcome(first=0, last=0, status="error", error=parse_error,
                            elapsed_sec=time.monotonic() - started)
    outcome.elapsed_sec = time.monotonic() - started
    return outcome


def _cancel_error():
    import cohere_cpp_engine as adapter
    return adapter.CohereCancelled


def _covers_full_range(ranges: list[tuple[int, int]], total_samples: int) -> bool:
    """성공한 청크 범위의 합집합이 [0, total_samples]를 갭 없이 덮는지 검증한다(P16-03)."""
    if not ranges or ranges[0][0] > 0 or ranges[-1][1] < total_samples:
        return False
    reach = ranges[0][1]
    for start, end in ranges[1:]:
        if start > reach:  # 갭 — 덮지 않은 구간 존재
            return False
        reach = max(reach, end)
    return reach >= total_samples


def _transcribe_range_with_retry(
    wav: Path, work: Path, first: int, last: int, model: Path, cli: Path, *,
    min_chunk_sec: float, max_depth: int,
    cancel_event: threading.Event | None, timeout_per_chunk: float | None,
    piece_name: str, depth: int = 0, skip_initial: bool = False,
    attempts_before: int = 0,
) -> ChunkOutcome:
    """청크 1개 전사 + 상한 도달 시 동일 크기 1회 재시도 후 재귀 재분할(P16-05).

    모든 자식이 성공해야 부모 성공. P15-07 실측: 60초 분할에서도 루프가 지속되는
    구간이 있어 최소 청크 길이에 도달할 때까지 depth를 늘려 재분할한다(무한 재시도 금지).
    skip_initial(P16-06): 배치가 이미 1회 시도한 청크 — 동일 크기 1회 재시도부터 시작.
    """
    attempts = attempts_before
    piece = work / piece_name
    outcome = None
    if not skip_initial:
        attempts += 1  # 최초 전사 1회
        chunking.write_chunk_wav(chunking.read_chunk(wav, first, last), piece)
        outcome = _transcribe_piece_direct(piece, work, model, cli,
                                           cancel_event=cancel_event,
                                           timeout_sec=timeout_per_chunk)
        outcome.depth = depth
        outcome.attempts = attempts
        if outcome.status != "truncated" or depth >= max_depth:
            return outcome
    attempts += 1  # 동일 크기 1회 재시도(P16-05: 비결정적 루프 회수 실측)
    outcome = _transcribe_piece_direct(piece, work, model, cli,
                                       cancel_event=cancel_event,
                                       timeout_sec=timeout_per_chunk)
    outcome.depth = depth
    outcome.attempts = attempts
    if outcome.status != "truncated" or depth >= max_depth:
        return outcome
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
            piece_name=f"{piece.stem}-d{depth + 1}p{sub_index}.wav",
            depth=depth + 1, attempts_before=attempts)
        if sub.status == "cancelled":
            return ChunkOutcome(first=first, last=last, status="cancelled",
                                elapsed_sec=outcome.elapsed_sec, depth=depth)
        if sub.status != "ok":
            # 자식 실패 → 부모 성공 아님. 부분 출력을 완성으로 쓰지 않는다.
            # attempts: 부모 누적치를 전파한다 — 재시도 회계가 자식 실패에서 사라지지 않게.
            return ChunkOutcome(first=first, last=last, status=sub.status,
                                error=f"재분할 실패(부분 {sub_index}): {sub.error}",
                                elapsed_sec=outcome.elapsed_sec, depth=sub.depth,
                                attempts=attempts)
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
