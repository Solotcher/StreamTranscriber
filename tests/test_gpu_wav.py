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
    duration, complete = extract_audio_to_wav(src, out)
    assert abs(duration - 1.0) < 0.05
    assert complete is True  # 손상 스킵 없음 = 무결성 확인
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


def test_skips_corrupt_packets(monkeypatch, tmp_path):
    """녹화 비정상 종료 — 손상된 패킷은 건너뛰고 나머지는 전부 기록한다(2026-11-27 진단)."""
    import sys
    import types

    import av as real_av
    import numpy as np

    class FakeFrame:
        def __init__(self, value):
            self._value = value

        def to_ndarray(self):
            return np.full((1, 160), self._value, dtype=np.int16)

    def make_packet(kind, value):
        if kind == "corrupt":
            def decode():
                raise real_av.error.InvalidDataError(
                    1094995529, "Invalid data found when processing input", None, None
                )
            return types.SimpleNamespace(decode=decode)
        frame = FakeFrame(value)
        return types.SimpleNamespace(decode=lambda: iter([frame]))

    fake_av = types.SimpleNamespace()
    fake_av.error = real_av.error
    fake_av.AudioResampler = lambda **k: types.SimpleNamespace(resample=lambda f: [f])
    fake_av.open = lambda path: types.SimpleNamespace(
        streams=types.SimpleNamespace(audio=[object()]),
        demux=lambda s: iter(
            [make_packet("good", 100), make_packet("corrupt", None), make_packet("good", 300)]
        ),
        close=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "av", fake_av)

    out = tmp_path / "out.wav"
    duration, complete = extract_audio_to_wav(tmp_path / "in.wav", out)
    with wave.open(str(out), "rb") as wf:
        assert wf.getnframes() == 320  # 손상 앞뒤 정상 패킷 2개(160×2)만 기록
    assert abs(duration - 320 / 16000) < 1e-6
    assert complete is False  # 손상 스킵 1건 → 무결성 False


def test_reports_audio_integrity(monkeypatch, tmp_path):
    """무결성 신호 — 손상 스킵 0건이면 True, 스킵이 있으면 False."""
    import sys
    import types

    import av as real_av
    import numpy as np

    class FakeFrame:
        def __init__(self, value):
            self._value = value

        def to_ndarray(self):
            return np.full((1, 160), self._value, dtype=np.int16)

    def make_packet(kind, value):
        if kind == "corrupt":
            def decode():
                raise real_av.error.InvalidDataError(1094995529, "Invalid data", None, None)
            return types.SimpleNamespace(decode=decode)
        frame = FakeFrame(value)
        return types.SimpleNamespace(decode=lambda: iter([frame]))

    fake_av = types.SimpleNamespace()
    fake_av.error = real_av.error
    fake_av.AudioResampler = lambda **k: types.SimpleNamespace(resample=lambda f: [f])
    fake_av.open = lambda path: types.SimpleNamespace(
        streams=types.SimpleNamespace(audio=[object()]),
        demux=lambda s: iter([make_packet("good", 1), make_packet("corrupt", None), make_packet("good", 2)]),
        close=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "av", fake_av)

    _duration, complete = extract_audio_to_wav(tmp_path / "in.wav", tmp_path / "out.wav")
    assert complete is False  # 손상 스킵 1건 → 유실 있음


def test_extract_audio_respects_cancel(tmp_path):
    """P15-05 — 추출 중 협력 취소: 패킷 경계에서 KeyboardInterrupt."""
    import threading
    from pathlib import Path
    import pytest
    from whisper_cpp_engine import extract_audio_to_wav
    # 1초짜리 wav를 mp4처럼 열 수 없으므로 PyAV 입력이 필요 — 실제 wav는 디코딩 불가.
    # 대신 cancel이 set된 상태에서 wav 입력 시 KeyboardInterrupt가 추출 시작 직후 발생하는지 확인.
    import wave as wave_mod
    wav_in = tmp_path / "in.wav"
    with wave_mod.open(str(wav_in), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(16000 * 2))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(KeyboardInterrupt):
        extract_audio_to_wav(wav_in, tmp_path / "out.wav", cancel_event=cancel)


def test_extract_audio_without_cancel_unchanged(tmp_path):
    """cancel_event=None이면 기존 동작 유지(호환성)."""
    import wave as wave_mod
    from whisper_cpp_engine import extract_audio_to_wav
    wav_in = tmp_path / "in.wav"
    with wave_mod.open(str(wav_in), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(32000 * 2))  # 2초분
    duration, complete = extract_audio_to_wav(wav_in, tmp_path / "out.wav")
    assert abs(duration - 2.0) < 0.1 and complete
