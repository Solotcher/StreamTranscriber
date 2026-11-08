"""whisper.cpp Vulkan GPU 엔진 — CLI 조립·모델 다운로드·WAV 추출·JSON 파싱.

transcriber_core의 포맷/검증 계약을 재사용하며, faster-whisper CPU 경로는
이 모듈의 존재와 무관하게 무손대 유지된다 (품질 동일성 계약).
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from collections.abc import Callable
from pathlib import Path

# 모델 id → (GGUF 파일명, 정확한 바이트 크기 — HF API 실측 2026-11-08)
# large-v3: ggerganov/whisper.cpp q5_0 / small: q5_1 (small에는 q5_0 변형이 없다)
GGUF_MODEL_MAP: dict[str, tuple[str, int]] = {
    "large-v3": ("ggml-large-v3-q5_0.bin", 1081140203),
    "small": ("ggml-small-q5_1.bin", 190085487),
}

# silero VAD — whisper.cpp 공식 VAD 다운로더(models/download-vad-model.sh v1.9.5)와 동일 원본
VAD_MODEL_FILENAME: str = "ggml-silero-v5.1.2.bin"
VAD_MODEL_URL: str = "https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin"

_GGUF_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"


def models_cache_dir() -> Path:
    """GGUF·VAD 모델 캐시 디렉터리 — HF 캐시(CT2용)와 형식이 달라 분리 보관한다."""
    return Path.home() / ".cache" / "stream-transcriber"


def gguf_path_for(model_id: str) -> Path:
    """모델 id의 GGUF 캐시 경로 (미등록 id는 ValueError — MODEL_CHOICES 계약과 정렬)."""
    if model_id not in GGUF_MODEL_MAP:
        raise ValueError(f"GPU 미지원 모델 id: {model_id}")
    return models_cache_dir() / GGUF_MODEL_MAP[model_id][0]


def vad_model_path() -> Path:
    """silero VAD 모델의 캐시 경로."""
    return models_cache_dir() / VAD_MODEL_FILENAME


def gguf_url(filename: str) -> str:
    """HF whisper.cpp 저장소의 GGUF 다운로드 URL."""
    return f"{_GGUF_BASE_URL}/{filename}"


class ModelDownloadError(RuntimeError):
    """GGUF/VAD 모델 다운로드 실패 — 취소·네트워크·크기 불일치를 포괄한다."""


def download_model(
    url: str,
    dest: Path,
    expected_size: int,
    on_progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    fetcher: Callable[[str, Path, Callable[[int, int], None] | None, threading.Event | None], None] | None = None,
) -> None:
    """모델을 .part에 받은 뒤 원자적으로 rename한다 — 크기 검증 실패·취소·네트워크 오류 시 .part 정리.

    fetcher 주입점: 테스트는 네트워크 없이 동작을 검증한다 (기본 _urllib_fetch).
    완성본이 이미 있으면 아무 것도 하지 않는다 (재실행 시 재다운로드 방지).
    """
    if dest.is_file():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    if fetcher is None:
        fetcher = _urllib_fetch
    try:
        fetcher(url, part, on_progress, cancel_event)
        actual = part.stat().st_size
        if actual != expected_size:
            raise ModelDownloadError(
                f"다운로드 크기 불일치: {dest.name} (예상 {expected_size} / 실제 {actual})"
            )
        part.replace(dest)
    except ModelDownloadError:
        _discard_part(part)
        raise
    except BaseException as exc:  # 취소(KeyboardInterrupt)·네트워크 오류 전부 잔존 파일 없이 정리
        _discard_part(part)
        raise ModelDownloadError(f"다운로드 실패: {dest.name} — {type(exc).__name__}: {exc}") from exc


def _discard_part(part: Path) -> None:
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass


def _urllib_fetch(
    url: str,
    part: Path,
    on_progress: Callable[[int, int], None] | None,
    cancel_event: threading.Event | None,
) -> None:
    """urllib 스트리밍 다운로드 — 64KB 청크, 취소 이벤트 즉시 반영."""
    request = urllib.request.Request(url, headers={"User-Agent": "StreamTranscriber/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with part.open("wb") as fh:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("다운로드 취소 요청")
                chunk = response.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)


def find_whisper_cli() -> Path | None:
    """whisper-cli(Vulkan 빌드) 탐색 — PyInstaller 번들 → 개발 스테이징 순. 없으면 None."""
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "whisper-vulkan" / "whisper-cli.exe"
        if getattr(sys, "_MEIPASS", "")
        else None,
        Path(__file__).parent / "native" / "whisper-vulkan-x64" / "whisper-cli.exe",
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


_WAV_TARGET_RATE = 16000

STALL_TIMEOUT_SEC = 600
# cli.cpp v1.9.5: fprintf(stderr, "%s: progress = %3d%%\n", __func__, progress)
PROGRESS_RE = re.compile(r"progress =\s*(\d+)%")
CLI_OUT_FLAG = "-of"


class VulkanTranscribeError(RuntimeError):
    """whisper-cli 실행 실패 — 기동 불가·비정상 종료·JSON 부재·정지 감시를 포괄한다."""


class VulkanCancelledError(RuntimeError):
    """사용자 취소로 whisper-cli를 종료했다 — 호출부는 cancelled 결과로 변환한다."""


def build_cli_args(model: Path, wav: Path, out_prefix: Path, vad_model: Path) -> list[str]:
    """whisper-cli 인자 — faster-whisper 고정값과의 대응은 스펙 §6 (ko/beam5/no-context/VAD)."""
    return [
        "-m", str(model),
        "-f", str(wav),
        "-l", "ko",
        "-bs", "5",
        "-mc", "0",
        "--vad", "-vm", str(vad_model),
        "-pp",
        "-oj",
        "-of", str(out_prefix),
    ]


def _json_path_from_args(args: list[str]) -> Path:
    """args의 -of 접미 경로에서 whisper-cli가 쓸 JSON 경로를 유도한다."""
    if CLI_OUT_FLAG not in args:
        raise VulkanTranscribeError("args에 -of(출력 접두 경로)가 없습니다")
    return Path(str(args[args.index(CLI_OUT_FLAG) + 1]) + ".json")


def run_whisper_cli(
    cli: Path,
    args: list[str],
    on_progress: Callable[[int], None] | None = None,
    cancel_event: threading.Event | None = None,
    popen_factory: Callable[..., object] | None = None,
    stall_timeout_sec: int = STALL_TIMEOUT_SEC,
) -> Path:
    """whisper-cli를 서브프로세스로 실행한다 — 성공 시 JSON 경로 반환.

    stderr는 reader 스레드가 큐로 넘기고 본 루프는 0.5초 폴링으로 (a) 진행률 파싱
    (b) 취소(≤0.5초 반응) (c) stall_timeout_sec 무출력 감시를 수행한다.
    성공 판정은 returncode AND JSON 존재 — 알 수 없는 인자가 exit(0)하는 cli.cpp 함정 대응.
    """
    if popen_factory is None:
        popen_factory = subprocess.Popen
    json_path = _json_path_from_args(args)
    cmd = [str(cli), *args]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = popen_factory(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags,
    )
    lines_queue: queue.Queue = queue.Queue()
    stderr_lines: list[str] = []
    _EOF = object()

    def _drain_stderr() -> None:
        try:
            for raw in proc.stderr:
                line = raw if isinstance(raw, str) else raw.decode("utf-8", errors="replace")
                stderr_lines.append(line)
                lines_queue.put(line)
        finally:
            lines_queue.put(_EOF)

    def _drain_stdout() -> None:
        try:
            for _ in proc.stdout:
                pass
        except Exception:  # noqa: BLE001 — 파이프 소진이 목적이라 무시가 계약
            pass

    threading.Thread(target=_drain_stderr, daemon=True).start()
    threading.Thread(target=_drain_stdout, daemon=True).start()

    last_output = time.monotonic()
    while True:
        try:
            got = lines_queue.get(timeout=0.5)
        except queue.Empty:
            got = None
        if cancel_event is not None and cancel_event.is_set():
            proc.kill()
            raise VulkanCancelledError("전사 취소 요청 — whisper-cli 종료")
        if got is _EOF:
            break
        if got is None:
            if time.monotonic() - last_output > stall_timeout_sec:
                proc.kill()
                raise VulkanTranscribeError(
                    f"정지 감시({stall_timeout_sec}초 무출력) — whisper-cli 강제 종료"
                )
            continue
        last_output = time.monotonic()
        match = PROGRESS_RE.search(got)
        if match is not None and on_progress is not None:
            on_progress(int(match.group(1)))

    returncode = proc.wait()
    if returncode == 0 and json_path.is_file():
        return json_path
    tail = "".join(stderr_lines[-10:]).strip()[-500:]
    raise VulkanTranscribeError(
        f"whisper-cli 실패 (rc={returncode}) — {tail or 'stderr 출력 없음'}"
    )


def extract_audio_to_wav(video: Path, out_wav: Path) -> float:
    """미디어 전 구간의 오디오를 16kHz 모노 s16 WAV로 추출한다 — 반환값은 오디오 길이(초).

    whisper-cli는 공식 빌드 기준 flac/mp3/ogg/wav만 디코딩하므로(스파이크 실증) PyAV가
    디코딩을 담당한다. 원본 경로(한글·이모지)는 PyAV만 접촉한다 — Review Focus 1.
    실패 시 예외를 그대로 전파한다(호출부에서 GPU 실패로 분류).
    """
    import av

    container = av.open(str(video))
    try:
        audio_stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=_WAV_TARGET_RATE)
        chunks: list[bytes] = []
        total_samples = 0
        for packet in container.demux(audio_stream):
            for frame in packet.decode():
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray()  # s16 mono → shape (1, N)
                    data = arr.reshape(-1).tobytes()
                    chunks.append(data)
                    total_samples += len(data) // 2
    finally:
        container.close()

    duration_sec = total_samples / _WAV_TARGET_RATE
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_WAV_TARGET_RATE)
        for data in chunks:
            wf.writeframes(data)
    return duration_sec


def parse_transcription_json(json_text: str) -> list[tuple[float, str]]:
    """whisper-cli -oj JSON을 (시작초, 텍스트) 리스트로 변환한다 — 빈 텍스트 세그먼트는 건너뛴다.

    offsets.from/to는 밀리초(v1.9.5 cli.cpp의 t0*10 출력 계약). faster-whisper의
    seg.text strip 처리와 동일하게 앞뒤 공백을 제거한다.
    """
    data = json.loads(json_text)
    segments: list[tuple[float, str]] = []
    for entry in data.get("transcription", []):
        text = entry.get("text", "").strip()
        if not text:
            continue
        start_sec = entry["offsets"]["from"] / 1000
        segments.append((start_sec, text))
    return segments


def build_header_gpu(video_name: str, model_id: str, language: str) -> str:
    """GPU 경로 스크립트 머리 — 검증기는 1~2행만 검사하므로 3행 엔진 표기 변형은 안전하다."""
    return "\n".join(
        [
            "# 대화 스크립트",
            f"# 원본: {video_name}",
            f"# 모델: {model_id} (whisper.cpp Vulkan) / 언어: {language}",
        ]
    )
