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
    duration = extract_audio_to_wav(src, out)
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
