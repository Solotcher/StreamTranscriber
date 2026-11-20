"""whisper_cpp_engine WAV 추출 테스트 — 1초 스테레오 WAV → 16kHz 모노 변환 + 이모지 파일명."""

import math
import wave

from whisper_cpp_engine import extract_audio_to_wav


def write_stereo_wav(path, seconds: float = 1.0, rate: int = 44100):
    """440Hz 정현파 스테레오 WAV 생성 — 외부 의존 없이 실측 가능한 오디오 입력 확보."""
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            v = int(12000 * math.sin(2 * math.pi * 440 * i / rate))
            frames += v.to_bytes(2, "little", signed=True) * 2
        wf.writeframes(bytes(frames))


def test_extracts_16k_mono_with_duration(tmp_path):
    src = tmp_path / "src.wav"
    write_stereo_wav(src, seconds=1.0)
    out = tmp_path / "out.wav"
    duration, lead_in = extract_audio_to_wav(src, out)
    assert abs(duration - 1.0) < 0.05
    with wave.open(str(out), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert abs(wf.getnframes() / 16000 - 1.0) < 0.05


def test_handles_emoji_filename(tmp_path):
    src = tmp_path / "🔥제목만 있는 영상.mp4 대신 wav로 준비"
    write_stereo_wav(src)
    out = tmp_path / "out.wav"
    extract_audio_to_wav(src, out)
    assert out.is_file()


def test_measures_leading_silence(tmp_path):
    """사용자 버그 — 2초 무음 뒤 신호가 오면 lead_in ≈ 2.0초."""
    src = tmp_path / "src.wav"
    with wave.open(str(src), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * (44100 * 2))  # 2초 디지털 무음
        wf.writeframes(b"\x00\x40" * 44100)  # 1초 신호 (진폭 16384 > 임계값 300)
    duration, lead_in = extract_audio_to_wav(src, tmp_path / "out.wav")
    assert abs(duration - 3.0) < 0.05
    assert abs(lead_in - 2.0) < 0.2


def test_negative_fullscale_sample_counts_as_signal(tmp_path):
    """리뷰 Minor — 풀스케일 음의 피크 구간에서도 lead_in이 신호 시작에서 잡힌다(통합 관측)."""
    src = tmp_path / "src.wav"
    with wave.open(str(src), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * 22050)  # 0.5초 디지털 무음
        wf.writeframes(b"\x00\x80" * 4410)  # 0.1초 -32768 풀스케일 음의 피크
    duration, lead_in = extract_audio_to_wav(src, tmp_path / "out.wav")
    assert abs(lead_in - 0.5) < 0.05


def test_signal_index_detects_fullscale_negative():
    """리뷰 Minor — int16 abs 오버플로우(-32768 → -32768)도 신호로 검출해야 한다."""
    import numpy as np

    from whisper_cpp_engine import _signal_index

    arr = np.array([0, -32768, 1000], dtype=np.int16)
    assert _signal_index(arr, 22050) == 22051
    assert _signal_index(np.zeros(5, dtype=np.int16), 0) == -1


def test_opens_wav_before_decode_finished(monkeypatch, tmp_path):
    """감사 Should — chunks 전체 축적(~660MB) 대신 스트리밍 기록을 핀다."""
    import sys
    import types

    import numpy as np

    import whisper_cpp_engine as wce

    events = []
    real_open = wave.open

    def spy_open(*a, **k):
        events.append("wav-open")
        return real_open(*a, **k)

    class FakeResampled:
        def to_ndarray(self):
            return np.zeros((1, 160), dtype=np.int16)

    fake_av = types.SimpleNamespace()
    fake_av.AudioResampler = lambda **k: types.SimpleNamespace(
        resample=lambda frame: (events.append("decode"), [FakeResampled()])[1]
    )
    fake_av.open = lambda path: types.SimpleNamespace(
        streams=types.SimpleNamespace(audio=[object()]),
        demux=lambda s: iter([types.SimpleNamespace(decode=lambda: iter([object()]))]),
        close=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "av", fake_av)
    monkeypatch.setattr(wce.wave, "open", spy_open)

    out = tmp_path / "out.wav"
    extract_audio_to_wav(tmp_path / "in.wav", out)
    assert events == ["wav-open", "decode"]  # 열기가 디코딩보다 먼저 = 스트리밍
