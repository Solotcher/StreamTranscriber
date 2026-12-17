"""P15-02 청킹 계약 — 샘플 인덱스 경계, 전체 덮기, 적응형 재분할을 고정한다."""
import wave

import pytest

import audio_chunking as ac


def write_wav(path, seconds):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(int(seconds * 16000) * 2))


def test_plan_chunks_covers_full_range_without_gaps(tmp_path):
    """전체 샘플을 덮고 — 겹침을 제외한 구간 사이에 갭이 없다(발화 삭제 금지)."""
    plan = ac.plan_file(_make(tmp_path, 300.0))
    assert plan.chunks[0][0] == 0
    assert plan.chunks[-1][1] == plan.total_samples
    for (a1, b1), (a2, b2) in zip(plan.chunks, plan.chunks[1:]):
        assert a2 < b1  # 겹침 유지
        assert b1 <= a2 + int(5.0 * 16000) + 1  # 겹침은 지정 값 이내
    assert all(b - a == int(120 * 16000) for a, b in plan.chunks[:-1])


def _make(tmp_path, seconds):
    path = tmp_path / f"audio-{seconds}.wav"
    write_wav(path, seconds)
    return path


def test_last_chunk_may_be_shorter():
    chunks = ac.plan_chunks(int(125.0 * 16000), chunk_sec=120.0, overlap_sec=5.0)
    assert chunks[-1][1] - chunks[-1][0] < int(120 * 16000)


def test_integer_sample_indices_no_rounding_drift(tmp_path):
    """반올림 누적 오류 방지 — 경계가 항상 정수 샘플 인덱스다."""
    plan = ac.plan_file(_make(tmp_path, 61.0), chunk_sec=30.0, overlap_sec=2.0)
    assert all(isinstance(a, int) and isinstance(b, int) for a, b in plan.chunks)
    assert plan.chunks[-1][1] == plan.total_samples


def test_short_audio_single_chunk():
    assert ac.plan_chunks(int(20 * 16000)) == [(0, int(20 * 16000))]


def test_invalid_inputs_rejected():
    with pytest.raises(ValueError):
        ac.plan_chunks(0)
    with pytest.raises(ValueError):
        ac.plan_chunks(1000, chunk_sec=5.0, overlap_sec=10.0)


def test_read_chunk_returns_exact_frame_count(tmp_path):
    path = _make(tmp_path, 10.0)
    pcm = ac.read_chunk(path, 16000, 32000)
    assert len(pcm) == 16000 * 2  # s16 mono: 1초 = 32000 바이트


def test_read_chunk_detects_short_pcm_read(tmp_path):
    """P16-03 — 잘린 PCM(짧은 읽기)은 조용히 반환하지 않고 손상으로 보고한다."""
    path = _make(tmp_path, 10.0)
    raw = path.read_bytes()
    path.write_bytes(raw[: len(raw) // 2])  # 데이터 청크를 절반으로 잘라 헤더와 불일치
    with pytest.raises(ValueError, match="짧은 읽기"):
        ac.read_chunk(path, 0, int(10 * 16000))


def test_split_range_preserves_span_and_min_length():
    first, last = 0, int(120 * 16000)
    ranges = ac.split_range(first, last, depth=2)
    assert ranges[0][0] == first and ranges[-1][1] == last  # 원본 범위 보존
    assert all(b - a >= int(10 * 16000) for a, b in ranges)  # 최소 길이 보장
    for (_, b1), (a2, _) in zip(ranges, ranges[1:]):
        assert b1 == a2  # 균등 분할 — 누락·중복 없음


def test_split_range_stops_at_min_chunk():
    first, last = 0, int(12 * 16000)  # 최소 10초보다 조금 큼
    assert ac.split_range(first, last, depth=3) == [(first, last)]


def test_split_range_depth_zero_returns_single():
    first, last = 0, 100000
    assert ac.split_range(first, last, depth=0) == [(first, last)]
