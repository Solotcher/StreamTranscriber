"""P1.7 실패 복구 폴백 계약 — 재분할 한계 도달 청크의 Whisper 대체 전사를 고정한다.

정확도 개선 하이브리드와 무관한 실패 복구 전용 경로다. 512토큰 상한·재시도
제한은 변경하지 않는다.
"""
import threading
from pathlib import Path

import pytest

import cohere_chunked_engine as chunked
from test_cohere_chunked_batch import batch_stub, make_wav


def test_resplit_exhausted_chunk_falls_back_to_whisper(tmp_path, monkeypatch):
    """재분할 한계 도달 청크만 Whisper large-v3로 대체 전사한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 20.0)  # 단일 청크 — 배치에서 잘림 → 동일 크기 재시도 → 재분할 불가(최소 10초)
    batch_stub(monkeypatch, fail_ids={"chunk-0000"})
    fallback_calls = []

    def fake_fallback(piece, *, cancel_event=None):
        fallback_calls.append(Path(piece).name)
        return chunked.ChunkOutcome(
            first=0, last=0, status="ok", text="폴백 발화",
            segments=((1.0, 3.0, "폴백 발화"),), engine="whisper-fallback:large-v3-f16")

    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback", fake_fallback)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c")
    assert result.status == "ok" and result.audio_complete
    assert len(fallback_calls) == 1  # 폴백은 청크당 1회
    assert result.segments == ((1.0, 3.0, "폴백 발화"),)  # 원본 시간축(청크 오프셋 0)
    chunk = result.chunks[0]
    assert chunk.engine == "whisper-fallback:large-v3-f16"  # 엔진·모델 기록
    assert chunk.status == "ok"
    assert any("Whisper 폴백" in w for w in result.warnings)  # 폴백 사용 사실 명시


def test_fallback_preserves_cohere_error_info(tmp_path, monkeypatch):
    """Cohere 오류 정보는 폴백 결과에도 보존된다 — 임의 삭제 금지."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 20.0)
    batch_stub(monkeypatch, fail_ids={"chunk-0000"})

    def fake_fallback(piece, *, cancel_event=None):
        return chunked.ChunkOutcome(first=0, last=0, status="ok", text="폴백",
                                    segments=((0.5, 2.0, "폴백"),),
                                    error="cohere 미회수: 배치 개별 오류: output truncated",
                                    engine="whisper-fallback:large-v3-f16")

    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback", fake_fallback)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c")
    chunk = result.chunks[0]
    assert chunk.status == "ok" and chunk.engine.startswith("whisper-fallback")
    assert "cohere 미회수" in chunk.error  # Cohere 오류 보존
    assert result.input_range_verified is True


def test_fallback_failure_keeps_incomplete(tmp_path, monkeypatch):
    """Whisper 폴백도 실패하면 incomplete 유지 — 부분 게시·삭제 없음."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 20.0)
    batch_stub(monkeypatch, fail_ids={"chunk-0000"})

    def failing_fallback(piece, *, cancel_event=None):
        return None  # 폴백 실패

    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback", failing_fallback)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c")
    assert result.status == "incomplete" and not result.audio_complete
    assert result.truncated_chunks == 1
    assert result.input_range_verified is False
    assert not any("Whisper 폴백" in w for w in result.warnings)


def test_fallback_not_used_for_successful_cohere_chunks(tmp_path, monkeypatch):
    """Cohere가 성공한 청크에는 폴백을 호출하지 않는다 — 회귀 방지."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch)
    fallback_calls = []

    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback",
                        lambda *a, **k: fallback_calls.append(a))
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and result.ok_chunks == 2
    assert fallback_calls == []
    assert all(c.engine == "cohere" for c in result.chunks)


def test_fallback_offset_restored_for_offset_chunk(tmp_path, monkeypatch):
    """오프셋 청크(2번째)의 폴백 세그먼트도 원본 시간축으로 복원된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    # 두 청크 모두 잘림 → 각각 폴백. 청크2(115초 시작)의 세그먼트 10~12초 → 125~127초
    batch_stub(monkeypatch, fail_ids={"chunk-0000", "chunk-0001"})

    def fake_fallback(piece, *, cancel_event=None):
        return chunked.ChunkOutcome(first=0, last=0, status="ok", text="폴백 발화",
                                    segments=((10.0, 12.0, "폴백 발화"),),
                                    engine="whisper-fallback:large-v3-f16")

    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback", fake_fallback)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    assert result.segments[-1][:2] == (125.0, 127.0)  # 115 + 10~12


def test_fallback_and_cohere_boundary_merge(tmp_path, monkeypatch):
    """정상 Cohere 청크와 폴백 청크의 경계에서도 겹침 중복이 병합된다.

    엔진이 달라도 병합 계약(원본 시간축·겹침 정렬)은 동일해야 한다(P1.7 감수 §4·§5).
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    # 청크1(0~120초)은 Cohere 성공, 청크2(115~130초)는 잘림 → 폴백
    batch_stub(monkeypatch, fail_ids={"chunk-0001"}, first_spawn_only=True)

    def fake_fallback(piece, *, cancel_event=None):
        return chunked.ChunkOutcome(first=0, last=0, status="ok", text="경계 발화",
                                    segments=((1.5, 3.5, "경계 발화"),),
                                    engine="whisper-fallback:large-v3-f16")

    # 청크1의 배치 행: 118~119.5초 발화(청크 내부) — 폴백(원본 116.5~118.5)과 겹침
    # first_spawn_only 없음 — 재시도·재분할 전부 실패해야 폴백에 도달한다(15초 청크).
    batch_stub(monkeypatch, fail_ids={"chunk-0001"},
               row_overrides={
                   "chunk-0000.wav": {"text": "경계 발화",
                                      "segments": [{"t0_ms": 118000, "t1_ms": 119500,
                                                    "text": "경계 발화"}]}})
    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback", fake_fallback)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    engines = {c.engine for c in result.chunks}
    assert engines == {"cohere", "whisper-fallback:large-v3-f16"}
    # 겹침 구간(원본 116.5~119.5)의 동일 발화 → 1개로 병합
    assert sum(1 for _, _, t in result.segments if t == "경계 발화") == 1


def test_fallback_result_survives_resume(tmp_path, monkeypatch):
    """폴백으로 완료된 청크는 재개에서도 엔진 정보가 보존된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"
    batch_stub(monkeypatch, fail_ids={"chunk-0000"}, first_spawn_only=False)
    # 폴백 스텁: 첫 실행에서만 성공 파일 생성 — 재개 시 해시 검증으로 재사용
    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback",
                        lambda piece, *, cancel_event=None: chunked.ChunkOutcome(
                            first=0, last=0, status="ok", text="폴백 발화",
                            segments=((1.0, 2.0, "폴백 발화"),),
                            engine="whisper-fallback:large-v3-f16"))
    spawn_seen = []

    def fake_fallback2(piece, *, cancel_event=None):
        spawn_seen.append(piece)
        return chunked.ChunkOutcome(first=0, last=0, status="ok", text="폴백 발화",
                                    segments=((1.0, 2.0, "폴백 발화"),),
                                    engine="whisper-fallback:large-v3-f16")

    # 1차: 일부만 완료되게 취소 대신 전체 실행 후 2차 재개로 재사용 확인
    first = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                       chunk_sec=120.0, overlap_sec=5.0, job_dir=job_dir)
    assert first.status == "ok"
    fallback_chunk = next(c for c in first.chunks if c.engine != "cohere")
    assert fallback_chunk.engine == "whisper-fallback:large-v3-f16"

    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback", fake_fallback2)
    second = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0, job_dir=job_dir)
    assert second.status == "ok"
    assert spawn_seen == []  # 재개 — 폴백 포함 전 청크 재전사 0건
    reused = next(c for c in second.chunks if c.engine != "cohere")
    assert reused.engine == "whisper-fallback:large-v3-f16"  # 엔진 정보 보존


def test_fallback_cancel_propagates(tmp_path, monkeypatch):
    """폴백 중 취소는 CohereCancelled로 일관 변환된다 — 실제 폴백 함수 계약."""
    import cohere_cpp_engine as adapter
    import whisper_cpp_engine as whisper

    def fake_gpu(*_a, **_kw):
        raise whisper.VulkanCancelledError("사용자 취소")

    monkeypatch.setattr(whisper, "transcribe_video_gpu", fake_gpu)
    monkeypatch.setattr(whisper, "find_whisper_cli", lambda: None)
    with pytest.raises(adapter.CohereCancelled):
        chunked.transcribe_chunk_wav_whisper_fallback(
            tmp_path / "any.wav", cancel_event=threading.Event())


def test_fallback_engine_error_returns_none(tmp_path, monkeypatch):
    """폴백의 일반 실패는 None — 호출부가 기존 truncated 상태를 유지한다."""
    import whisper_cpp_engine as whisper

    def broken_gpu(*_a, **_kw):
        raise whisper.VulkanTranscribeError("whisper 실행 실패")

    monkeypatch.setattr(whisper, "transcribe_video_gpu", broken_gpu)
    monkeypatch.setattr(whisper, "find_whisper_cli", lambda: None)
    assert chunked.transcribe_chunk_wav_whisper_fallback(
        tmp_path / "any.wav") is None
