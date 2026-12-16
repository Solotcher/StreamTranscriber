"""선택형 Cohere CLI 실험 어댑터 — 기존 전사 파일을 게시하지 않는다."""

from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from whisper_cpp_engine import extract_audio_to_wav


class CohereEngineError(RuntimeError):
    """Cohere 실행 또는 출력 검증 실패 — 텍스트만 유효하면 raw_*에 원시 결과를 보존한다."""

    def __init__(self, message: str, *, raw_text: str = "",
                 raw_segments: tuple[tuple[float, float, str], ...] = ()):
        super().__init__(message)
        self.raw_text = raw_text
        self.raw_segments = raw_segments


class CohereCancelled(RuntimeError):
    """사용자 요청으로 Cohere 후보 실행을 취소했다."""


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
        raise CohereEngineError("Cohere 전사 오류 또는 입력 파일 불일치")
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


def _wait_for_cli(
    proc: subprocess.Popen, cancel_event: threading.Event | None, timeout_sec: float,
) -> int:
    deadline = time.monotonic() + timeout_sec
    try:
        while True:
            _check_cancel(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CohereEngineError("Cohere CLI 실행 시간 초과")
            try:
                code = proc.wait(timeout=min(remaining, 0.2))
            except subprocess.TimeoutExpired:
                continue
            _check_cancel(cancel_event)
            return code
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def transcribe_video_cohere(
    video: Path,
    model: Path,
    cli: Path,
    *,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 1800,
) -> CohereResult:
    """로컬 파일을 Cohere Vulkan으로 전사하고 기존 출력은 변경하지 않는다."""
    _check_cancel(cancel_event)
    if not video.is_file() or not model.is_file() or not cli.is_file():
        raise CohereEngineError("입력 파일, Cohere 모델 또는 CLI 없음")
    if not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise CohereEngineError("Cohere 실행 시간 제한은 양수여야 합니다")
    try:
        with tempfile.TemporaryDirectory(prefix="st-cohere-") as temp:
            work = Path(temp)
            wav, batch = work / "input.wav", work / "input.list"
            try:
                duration, complete = extract_audio_to_wav(video, wav)
            except Exception as exc:
                _check_cancel(cancel_event)
                raise CohereEngineError(f"Cohere WAV 추출 실패: {type(exc).__name__}") from exc
            _check_cancel(cancel_event)
            # Windows CLI가 한글 임시 경로를 파일 목록에서 직접 해석하지 않게 한다.
            batch.write_text(f"{wav.name}\n", encoding="utf-8")
            args = [
                str(cli.resolve()), "--backend", "vulkan", "-m", str(model.resolve()),
                "-l", "ko", "--style", "verbatim", "--timestamps", "segment",
                "--batch", batch.name, "--batch-jsonl",
            ]
            stdout_path, stderr_path = work / "stdout.jsonl", work / "stderr.log"
            with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
                _check_cancel(cancel_event)
                proc = subprocess.Popen(
                    args, cwd=work, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                code = _wait_for_cli(proc, cancel_event, timeout_sec)
            if code != 0:
                raise CohereEngineError(f"Cohere CLI 비정상 종료: {code}")
            text, segments = parse_cohere_output(
                stdout_path.read_text(encoding="utf-8"),
                stderr_path.read_text(encoding="utf-8", errors="replace"),
                wav, duration,
            )
    except (OSError, UnicodeError) as exc:
        _check_cancel(cancel_event)
        raise CohereEngineError(f"Cohere 임시 작업 I/O 실패: {type(exc).__name__}") from exc
    _check_cancel(cancel_event)
    return CohereResult(text, segments, duration, complete)
