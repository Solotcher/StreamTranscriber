"""whisper.cpp Vulkan GPU 엔진 — CLI 조립·모델 다운로드·WAV 추출·JSON 파싱.

transcriber_core의 포맷/검증 계약을 재사용하며, faster-whisper CPU 경로는
이 모듈의 존재와 무관하게 무손대 유지된다 (품질 동일성 계약).
"""

from __future__ import annotations

import json
import sys
import threading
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
