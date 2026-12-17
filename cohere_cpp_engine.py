"""선택형 Cohere CLI 실험 어댑터 — 기존 전사 파일을 게시하지 않는다."""

from __future__ import annotations

import json
import hashlib
import logging
import math
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from whisper_cpp_engine import extract_audio_to_wav

_log = logging.getLogger(__name__)


class CohereEngineError(RuntimeError):
    """Cohere 실행 또는 출력 검증 실패 — 텍스트만 유효하면 raw_*에 원시 결과를 보존한다.

    kind(P16-05): truncated | model_invalid | timeout | io | unknown — 호출부가
    재분할 대상(truncated)과 일반 오류를 문자열 매칭 없이 구분하게 한다.
    """

    def __init__(self, message: str, *, kind: str = "unknown", raw_text: str = "",
                 raw_segments: tuple[tuple[float, float, str], ...] = ()):
        super().__init__(message)
        self.kind = kind
        self.raw_text = raw_text
        self.raw_segments = raw_segments


class CohereCancelled(RuntimeError):
    """사용자 요청으로 Cohere 후보 실행을 취소했다."""


# 모델 출처·리비전 고정 — 2026-12-16 HF handy-computer 실측
COHERE_MODEL_SPEC: dict[str, tuple[str, str, int, str]] = {
    # id: (파일명, HuggingFace 저장소, 바이트 크기, SHA-256)
    "cohere-transcribe-2.0-nano-Q8_0": (
        "cohere-transcribe-2.0-nano-Q8_0.gguf", "handy-computer/cohere-transcribe-2.0-nano-gguf",
        527797280, "2afb16bce03e75f2c25aefc3dbc0eaba8734a98a6ddb3bba50147d6b6fcbcd89"),
    "cohere-transcribe-2.0-Q8_0": (
        "cohere-transcribe-2.0-Q8_0.gguf", "handy-computer/cohere-transcribe-2.0-gguf",
        2352361856, "5541edf296d1c2eac72aa299d653ad750dc1161c8986e1a3df560c3f1507d9ca"),
}  # 실측 SHA-256: 5541edf296d1c2eac72aa299d653ad750dc1161c8986e1a3df560c3f1507d9ca


@dataclass(frozen=True)
class CohereResult:
    text: str
    segments: tuple[tuple[float, float, str], ...]
    duration_sec: float
    audio_complete: bool


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"비표준 JSON 값: {token}")


def parse_cohere_output(
    stdout: str, stderr: str, wav: Path, duration_sec: float,
) -> tuple[str, tuple[tuple[float, float, str], ...]]:
    """고정 CLI의 JSONL에서 검증된 전사와 초 단위 세그먼트를 반환한다.

    무음 파일은 text="" + segments 필드 부재가 성공 계약이다(실제 CLI 실측).
    시각 검증 실패 시 raw_text/raw_segments에 원시 결과를 보존해 예외로 전달한다.
    """
    backends = re.findall(r"^\[info\] cohere_v2: using (.+?) backend: (\S+)\s*$", stderr, re.M)
    if len(backends) != 1 or backends[0][0] != "vulkan" or not re.fullmatch(r"Vulkan\d+", backends[0][1]):
        raise CohereEngineError("Cohere Vulkan 백엔드 확인 실패")
    try:
        header, result = (json.loads(line, parse_constant=_reject_json_constant)
                          for line in stdout.strip().split("\n"))
    except ValueError as exc:
        raise CohereEngineError("Cohere JSONL 헤더·결과 형식 오류") from exc
    if (not isinstance(header, dict) or header.get("type") != "batch_header" or "error" in header
            or not isinstance(result, dict) or "type" in result):
        raise CohereEngineError("Cohere JSONL 헤더·결과 형식 오류")
    file = result.get("file")
    if "error" in result or not isinstance(file, str) or Path(file) not in (wav, Path(wav.name)):
        engine_error = result.get("error")
        detail = f" — 엔진 보고: {engine_error}" if engine_error else ""
        raise CohereEngineError(f"Cohere 전사 오류 또는 입력 파일 불일치{detail}")
    text, segments = result.get("text"), result.get("segments")
    if not isinstance(text, str):
        raise CohereEngineError("Cohere 전사 텍스트 누락")
    if not text.strip() and segments is None:
        return "", ()  # 완전 무음 — 정상 처리(실제 CLI 계약)
    if not isinstance(segments, list) or (not text.strip()) != (not segments):
        raise CohereEngineError("Cohere 전사 텍스트 또는 세그먼트 누락")
    rows: list[tuple[float, float, str]] = []
    previous = 0.0
    for segment in segments:
        if not isinstance(segment, dict):
            raise CohereEngineError("Cohere 세그먼트 형식 오류")
        start, end, words = segment.get("t0_ms"), segment.get("t1_ms"), segment.get("text")
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not isinstance(words, str) or not words.strip()):
            raise CohereEngineError("Cohere 세그먼트 시각 또는 텍스트 오류")
        try:
            start, end = start / 1000, end / 1000
        except OverflowError as exc:
            raise CohereEngineError("Cohere 세그먼트 시각 범위 오류") from exc
        # 엔진은 ms 반올림으로 1ms까지 초과할 수 있다(실측: 2.010s 경계). 1ms만 허용.
        if not (0 <= previous <= start <= end <= max(duration_sec, 0.0) + 0.001):
            raise CohereEngineError("Cohere 세그먼트 시각 범위 오류",
                                    raw_text=text.strip(), raw_segments=tuple(rows))
        rows.append((start, end, words.strip()))
        previous = start
    # 전체 텍스트가 세그먼트 내용과 일치하는지 — 결합 후 비교(누락 검사)
    joined = " ".join(words for _, _, words in rows)
    if "".join(joined.split()) != "".join(text.split()):
        raise CohereEngineError("Cohere 세그먼트 내용 누락: 전체 텍스트 불일치",
                                raw_text=text.strip(), raw_segments=tuple(rows))
    return text.strip(), tuple(rows)


def _check_cancel(event: threading.Event | None) -> None:
    if event is not None and event.is_set():
        raise CohereCancelled("Cohere 전사 취소")


def _run_taskkill(pid: int) -> None:
    """taskkill /F /T 실행 — 감시 루프를 막지 않게 파이프를 붙이지 않는다.

    실패(부재·권한·시간 초과)는 삼켜 원래 예외(취소·시간 초과)를 가리지 않되
    경고를 남긴다 — 잔류 프로세스가 남을 수 있어 성공으로 보고하지 않는다(P16-07).
    rc=128(대상 없음)은 poll-kill 경합상 정상이므로 경고 대상이 아니다.
    """
    DETACHED = 0x00000008  # DETACHED_PROCESS — 부모 콘솔·파이프에 붙지 않는다
    try:
        result = subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            creationflags=DETACHED,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _log.warning("taskkill 실패(pid=%s): %s — 프로세스 트리 잔류 가능, 수동 확인 필요",
                     pid, type(exc).__name__)
        return
    if result.returncode not in (0, 128):
        _log.warning("taskkill 비정상 종료(pid=%s, rc=%s) — 잔류 프로세스 확인 필요",
                     pid, result.returncode)


def _kill_process_tree(pid: int) -> None:
    """Windows 자식 프로세스 트리를 종료한다 — 실패해도 본 kill이 프로세스를 회수한다."""
    _run_taskkill(pid)


def _wait_for_cli(
    proc: subprocess.Popen, cancel_event: threading.Event | None, timeout_sec: float,
) -> int:
    """지정 시간까지 CLI를 감시한다 — 취소는 폴링 간 즉시, 시간 초과는 트리 종료 후 실패."""
    deadline = time.monotonic() + timeout_sec
    timed_out = False
    try:
        while True:
            _check_cancel(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                raise CohereEngineError("Cohere CLI 실행 시간 초과", kind="timeout")
            try:
                code = proc.wait(timeout=min(remaining, 0.2))
            except subprocess.TimeoutExpired:
                continue
            _check_cancel(cancel_event)
            return code
    finally:
        if proc.poll() is None:
            if getattr(proc, "pid", None):
                _kill_process_tree(proc.pid)  # CLI가 남긴 자식 프로세스까지 회수
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass  # 회수 실패도 취소·시간 초과 예외를 방해하지 않는다
        elif timed_out and getattr(proc, "pid", None):
            # 비정상 정지 감지: 이미 종료했어도 남은 자식 트리를 회수한다.
            _kill_process_tree(proc.pid)


# CLI 상한 실측: 6175.6초 오디오에서 Nano decode ~43초 → 실측 처리 속도의 안전 계수.
# 하한 60초: 로드가 지배하는 짧은 파일 보호. 상한 7200초: 2시간 파일의 비정상 정지 감시.
_MIN_TIMEOUT_SEC = 60.0
_MAX_TIMEOUT_SEC = 7200.0
_TIMEOUT_PER_AUDIO_SEC = 12.0


def default_timeout_sec(duration: float) -> float:
    """입력 길이 기반 실행 시간 제한 — 실측 처리 속도의 안전 계수, 하한·상한 고정."""
    return max(_MIN_TIMEOUT_SEC, min(_MAX_TIMEOUT_SEC, duration * _TIMEOUT_PER_AUDIO_SEC))


def models_cache_dir() -> Path:
    """Cohere 전용 모델 캐시 — whisper.cpp 캐시와 분리한다(동명 파일 충돌 방지)."""
    return Path.home() / ".cache" / "stream-transcriber" / "cohere"


def model_path_for(model_id: str) -> Path:
    """고정 스펙의 모델 캐시 경로 — 미등록 id는 ValueError."""
    if model_id not in COHERE_MODEL_SPEC:
        raise ValueError(f"미등록 Cohere 모델 id: {model_id}")
    return models_cache_dir() / COHERE_MODEL_SPEC[model_id][0]


def verify_model(model: Path, cancel_event: threading.Event | None = None,
                 chunk_bytes: int = 8 << 20) -> tuple[int, str]:
    """모델 파일을 스펙과 대조해 (바이트 수, SHA-256)을 반환한다 — 불일치·부재는 실행 거부.

    대형 파일이므로 청크 단위로 읽고 취소를 확인한다. 크기 불일치는 해시 계산 전에 거부해
    손상 파일의 전체 읽기를 피한다. 임의 크기 스펙(테스트)도 허용한다.
    """
    _check_cancel(cancel_event)
    if not model.is_file():
        raise CohereEngineError(f"Cohere 모델 파일 없음: {model}")
    spec = next((spec for spec in COHERE_MODEL_SPEC.values() if spec[0] == model.name), None)
    if spec is None:
        raise CohereEngineError(f"Cohere 모델 스펙 미등록: {model.name}")
    size = model.stat().st_size
    if size != spec[2]:
        raise CohereEngineError(f"Cohere 모델 크기 불일치: {model.name} (예상 {spec[2]} / 실제 {size})")
    digest = hashlib.sha256()
    with model.open("rb") as fh:
        while chunk := fh.read(chunk_bytes):
            digest.update(chunk)
            _check_cancel(cancel_event)
    actual = digest.hexdigest()
    if actual != spec[3]:
        raise CohereEngineError(f"Cohere 모델 SHA-256 불일치: {model.name} — 손상 가능성, 실행 거부")
    return size, actual


def _spawn_popen(args: list[str], *, cwd: Path, stdout, stderr) -> subprocess.Popen:
    """CLI 프로세스 기동 간접층 — 테스트가 전역 subprocess를 건드리지 않게 한다."""
    return subprocess.Popen(
        args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def transcribe_video_cohere(
    video: Path,
    model: Path,
    cli: Path,
    *,
    cancel_event: threading.Event | None = None,
    timeout_sec: float | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> CohereResult:
    """로컬 파일을 Cohere Vulkan으로 전사하고 기존 출력은 변경하지 않는다.

    on_progress는 실제 단계명(extracting/transcribing/verifying)만 보고한다.
    CLI가 진행률을 제공하지 않으므로 임의의 정밀 진행률을 생성하지 않는다.
    """
    _check_cancel(cancel_event)
    if on_progress is not None:
        on_progress("extracting")
    if not video.is_file() or not cli.is_file():
        raise CohereEngineError("입력 파일 또는 Cohere CLI 없음", kind="model_invalid")
    verify_model(model, cancel_event)  # §5.3 — 손상 모델은 CLI 기동 전 거부
    if timeout_sec is not None and (not math.isfinite(timeout_sec) or timeout_sec <= 0):
        raise CohereEngineError("Cohere 실행 시간 제한은 양수여야 합니다", kind="invalid_output")
    temp_dir = tempfile.TemporaryDirectory(prefix="st-cohere-")
    try:
        work = Path(temp_dir.name)
        wav, batch = work / "input.wav", work / "input.list"
        try:
            # P16-07: 공유 추출기에 취소 전달 — 추출 중에도 즉시 중단된다(P15-05 계약).
            duration, complete = extract_audio_to_wav(video, wav, cancel_event=cancel_event)
        except Exception as exc:
            _check_cancel(cancel_event)
            raise CohereEngineError(f"Cohere WAV 추출 실패: {type(exc).__name__}", kind="io") from exc
        _check_cancel(cancel_event)
        # Windows CLI가 한글 임시 경로를 파일 목록에서 직접 해석하지 않게 한다.
        batch.write_text(f"{wav.name}\n", encoding="utf-8")
        args = [
            str(cli.resolve()), "--backend", "vulkan", "-m", str(model.resolve()),
            "-l", "ko", "--style", "verbatim", "--timestamps", "segment",
            "--batch", batch.name, "--batch-jsonl",
        ]
        if on_progress is not None:
            on_progress("transcribing")
        stdout_path, stderr_path = work / "stdout.jsonl", work / "stderr.log"
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            _check_cancel(cancel_event)
            proc = _spawn_popen(args, cwd=work, stdout=stdout, stderr=stderr)
            limit = default_timeout_sec(duration) if timeout_sec is None else timeout_sec
            code = _wait_for_cli(proc, cancel_event, limit)
        if code != 0:
            raise CohereEngineError(f"Cohere CLI 비정상 종료: {code}")
        if on_progress is not None:
            on_progress("verifying")
        text, segments = parse_cohere_output(
            stdout_path.read_text(encoding="utf-8"),
            stderr_path.read_text(encoding="utf-8", errors="replace"),
            wav, duration,
        )
    except (OSError, UnicodeError) as exc:
        _check_cancel(cancel_event)
        raise CohereEngineError(f"Cohere 임시 작업 I/O 실패: {type(exc).__name__}") from exc
    finally:
        try:
            temp_dir.cleanup()
        except OSError:
            pass  # 정리 실패가 원래 취소·실패 원인을 가리지 않는다(P15-10)
    _check_cancel(cancel_event)
    return CohereResult(text, segments, duration, complete)
