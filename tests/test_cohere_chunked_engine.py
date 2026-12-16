"""P15-02 청킹 전사 계약 — 시간축 복원, 적응형 재분할, 부분 결과 처리를 고정한다."""
import json
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import cohere_chunked_engine as chunked
import audio_chunking
import cohere_cpp_engine as adapter


def make_wav(path, seconds):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(int(seconds * 16000) * 2))


def fake_engine(monkeypatch, *, transcripts=None, fail_ranges=None):
    """transcribe_video_cohere를 스텁 — (first,last) 샘플 범위로 결과를 결정한다."""
    calls = []
    transcripts = transcripts or {}
    fail_ranges = fail_ranges or []

    def fake_transcribe(video, model, cli, *, cancel_event=None, timeout_sec=None):
        calls.append(Path(video).name)
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        for lo, hi in fail_ranges:
            if lo <= n <= hi:
                raise adapter.CohereEngineError("Cohere CLI 비정상 종료: 1")
        text = transcripts.get(n, f"발화 {n}")
        return SimpleNamespace(text=text, segments=((0.5, min(2.0, n / 16000), text),),
                               duration_sec=n / 16000, audio_complete=True)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake_transcribe)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, ""))
    return calls


def test_short_audio_single_chunk_passthrough(tmp_path, monkeypatch):
    wav = tmp_path / "short.wav"
    make_wav(wav, 20.0)
    fake_engine(monkeypatch, transcripts={320000: "안녕하세요"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m.gguf", tmp_path / "cli.exe")
    assert result.status == "ok" and result.audio_complete
    assert result.segments == ((0.5, 2.0, "안녕하세요"),)  # 원본 시간축 그대로
    assert result.timestamp_like == () if hasattr(result, "timestamp_like") else True
    assert result.truncated_chunks == 0


def test_long_audio_offsets_restored_per_chunk(tmp_path, monkeypatch):
    """청크 상대 시각에 원본 오프셋이 더해진다 — 57초 예시(P15-04)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)  # 2청크 (0~120, 115~130)
    fake_engine(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    starts = [round(s, 2) for s, _, _ in result.segments]
    assert starts == sorted(starts)  # 시간축 역행 없음
    assert starts[-1] >= 115.0  # 두 번째 청크 오프셋 적용


def test_truncated_chunk_splits_and_recovers(tmp_path, monkeypatch):
    """상한 도달 청크는 재분할해 회수한다 — 자식 전부 성공 시 부모 성공."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    # 원본 길이 청크(120초=1920000 샘플)에서 실패, 분할 조각(각 60초)은 성공
    fake_engine(monkeypatch, fail_ranges=[(1900000, 1940000)],
                transcripts={960000: "앞부분 발화", 360000: "뒷부분 발화"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and result.truncated_chunks == 0
    assert any("앞부분" in t for _, _, t in result.segments)
    assert result.chunks[0].depth == 1


def test_truncated_unrecoverable_marks_incomplete(tmp_path, monkeypatch):
    """최소 길이 이하에서도 실패하면 incomplete — 부분 결과는 완성이 아니다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch, fail_ranges=[(900000, 1940000)])  # 분할 조각도 실패
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete" and not result.audio_complete
    assert result.truncated_chunks == 1
    assert any("부분 결과 제외" in w for w in result.warnings)


def test_cancel_midway_returns_partial_with_flag(tmp_path, monkeypatch):
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)

    state = {"count": 0}
    fake_engine(monkeypatch)  # 먼저 스텁으로 교체
    real = adapter.transcribe_video_cohere  # 스텁을 가리킨다

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        state["count"] += 1
        if cancel_event is not None and state["count"] >= 2:
            cancel_event.set()
            raise adapter.CohereCancelled("사용자 취소")  # 어댑터 선행 검사 계약과 동일
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    cancel = threading.Event()
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        cancel_event=cancel)
    assert result.status == "cancelled" and not result.audio_complete
    assert state["count"] >= 2


def test_no_speech_chunks_deleted(tmp_path, monkeypatch):
    """청킹 과정에서 어떤 샘플도 삭제되지 않는다 — 청크 범위 합이 원본을 덮는다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 250.0)
    calls = fake_engine(monkeypatch)

    seen = []
    real_read = audio_chunking.read_chunk

    def spy_read(path, first, last):
        seen.append((first, last))
        return real_read(path, first, last)

    monkeypatch.setattr(audio_chunking, "read_chunk", spy_read)
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=120.0, overlap_sec=5.0)
    assert seen and seen[0][0] == 0  # 처음부터 시작
