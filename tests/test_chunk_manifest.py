"""P15-05 manifest 재개 계약 — 설정 불일치 재사용 금지, 상태 전이, 취소."""
import hashlib
import json
import threading
from pathlib import Path

import pytest

import chunk_manifest as cm


def make_wav(path, seconds):
    import wave
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(int(seconds * 16000) * 2))


def test_build_manifest_records_required_fields(tmp_path):
    wav = tmp_path / "in.wav"
    make_wav(wav, 10.0)
    sha = cm.file_sha256(wav)
    assert len(sha) == 64
    manifest = cm.build_manifest(
        wav, engine_id="transcribe.cpp-vulkan", model_id="cohere-transcribe-2.0",
        model_revision="fcdf11c", quantization="Q8_0", chunk_sec=120.0, overlap_sec=5.0,
        chunk_ranges=[(0, 160000), (150000, 300000)], input_sha256=sha)
    assert manifest.chunks[0].chunk_id == "chunk-0000"
    assert manifest.chunks[1].start_sec == pytest.approx(150000 / 16000, abs=0.01)
    assert manifest.chunks[0].status == "pending"


def test_resume_rejects_mismatched_settings(tmp_path):
    """원본 또는 설정이 다른 작업의 부분 결과를 재사용하지 않는다."""
    manifest = cm.Manifest(
        input_sha256="a" * 64, engine_id="transcribe.cpp-vulkan",
        model_id="cohere-transcribe-2.0", model_revision="fcdf11c", quantization="Q8_0",
        chunk_sec=120.0, overlap_sec=5.0, total_samples=100)
    manifest.chunks.append(cm.ChunkRecord(chunk_id="chunk-0000", first_sample=0,
                                          last_sample=100, start_sec=0.0, end_sec=0.01,
                                          status="ok"))
    path = tmp_path / "manifest.json"
    manifest.save(path)
    reloaded = cm.load_and_validate(
        path, input_sha256="a" * 64, engine_id="transcribe.cpp-vulkan",
        model_id="cohere-transcribe-2.0", model_revision="fcdf11c",
        quantization="Q8_0", chunk_sec=120.0, overlap_sec=5.0)
    assert reloaded is not None and reloaded.chunks[0].status == "ok"

    # 입력 해시 다름 → 재사용 금지
    assert cm.load_and_validate(
        path, input_sha256="b" * 64, engine_id="transcribe.cpp-vulkan",
        model_id="cohere-transcribe-2.0", model_revision="fcdf11c",
        quantization="Q8_0", chunk_sec=120.0, overlap_sec=5.0) is None
    # 청킹 설정 다름 → 재사용 금지
    assert cm.load_and_validate(
        path, input_sha256="a" * 64, engine_id="transcribe.cpp-vulkan",
        model_id="cohere-transcribe-2.0", model_revision="fcdf11c",
        quantization="Q8_0", chunk_sec=60.0, overlap_sec=5.0) is None
    # 손상된 manifest → 재사용 금지
    path.write_text("{broken", encoding="utf-8")
    assert cm.load_and_validate(
        path, input_sha256="a" * 64, engine_id="transcribe.cpp-vulkan",
        model_id="cohere-transcribe-2.0", model_revision="fcdf11c",
        quantization="Q8_0", chunk_sec=120.0, overlap_sec=5.0) is None


def test_file_sha256_respects_cancel(tmp_path):
    path = tmp_path / "big.bin"
    path.write_bytes(b"\0" * (4 << 20))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(KeyboardInterrupt):
        cm.file_sha256(path, cancel_event=cancel)


def test_pending_chunks_skips_completed():
    manifest = cm.Manifest(
        input_sha256="a" * 64, engine_id="e", model_id="m", model_revision="r",
        quantization="q", chunk_sec=1.0, overlap_sec=0.0, total_samples=3)
    manifest.chunks = [
        cm.ChunkRecord(chunk_id="c0", first_sample=0, last_sample=1, start_sec=0,
                       end_sec=0, status="ok"),
        cm.ChunkRecord(chunk_id="c1", first_sample=1, last_sample=2, start_sec=0,
                       end_sec=0, status="pending"),
        cm.ChunkRecord(chunk_id="c2", first_sample=2, last_sample=3, start_sec=0,
                       end_sec=0, status="error"),
    ]
    assert [c.chunk_id for c in manifest.pending_chunks()] == ["c1", "c2"]
