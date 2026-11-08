"""whisper.cpp Vulkan GPU 엔진 — CLI 조립·모델 다운로드·WAV 추출·JSON 파싱.

transcriber_core의 포맷/검증 계약을 재사용하며, faster-whisper CPU 경로는
이 모듈의 존재와 무관하게 무손대 유지된다 (품질 동일성 계약).
"""

from __future__ import annotations

import json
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
