"""whisper_cpp_engine 모델 매핑·경로·URL 테스트."""

import pytest

from whisper_cpp_engine import (
    GGUF_MODEL_MAP,
    gguf_path_for,
    gguf_url,
    models_cache_dir,
)


def test_large_v3_maps_to_q5_0_with_measured_size():
    filename, size = GGUF_MODEL_MAP["large-v3"]
    assert filename == "ggml-large-v3-q5_0.bin"
    assert size == 1081140203


def test_small_maps_to_q5_1_with_measured_size():
    filename, size = GGUF_MODEL_MAP["small"]
    assert filename == "ggml-small-q5_1.bin"
    assert size == 190085487


def test_unknown_model_id_raises():
    with pytest.raises(ValueError):
        gguf_path_for("medium")


def test_paths_live_in_user_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("whisper_cpp_engine.Path.home", lambda: tmp_path)
    assert models_cache_dir() == tmp_path / ".cache" / "stream-transcriber"
    assert gguf_path_for("large-v3") == models_cache_dir() / "ggml-large-v3-q5_0.bin"


def test_urls_match_huggingface_layout():
    assert gguf_url("ggml-small-q5_1.bin") == (
        "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin"
    )
