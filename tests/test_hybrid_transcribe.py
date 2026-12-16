"""§8 하이브리드 PoC 계약 — 탐지·병합·구간 재전사 보고를 고정한다."""
import json
import math
import struct
import wave
from pathlib import Path

import pytest

import hybrid_transcribe as hybrid
import cohere_cpp_engine as engine_module  # retranscribe가 임포트하는 모듈과 동일 객체

hybrid.engine = engine_module  # 테스트 접근용 별칭(모듈 내부는 지연 임포트)


def make_wav(path, samples):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def test_detect_flags_long_timestamp_repeat_and_speech_gap():
    segments = [
        dict(start_sec=0.0, end_sec=70.0, text="아주 긴 세그먼트"),  # 60초 초과
        dict(start_sec=70.0, end_sec=75.0, text="같은 말"),
        dict(start_sec=75.0, end_sec=80.0, text="같은 말"),          # 반복
    ]
    # 80~95초: 에너지가 있는데 전사 없음
    energy = [0.0] * 80 + [0.5] * 15
    flags = hybrid.detect_suspicious(segments, energy, 95.0)
    reasons = {f["reason"].split()[0] for f in flags}
    assert any("긴" in r for r in reasons) and any("반복" in r for r in reasons)
    assert any(f["start"] >= 80 for f in flags)  # 전사 공백 탐지


def test_low_energy_gap_not_flagged():
    segments = [dict(start_sec=0.0, end_sec=10.0, text="발화")]
    energy = [0.0] * 10 + [0.001] * 10  # 무음 — 보조 신호로 의심 처리 안 함
    assert hybrid.detect_suspicious(segments, energy, 20.0) == []


def test_merge_overlaps_with_padding():
    merged = hybrid.merge_ranges([(10, 12), (13, 14)], pad_sec=3.0, audio_sec=100.0)
    assert merged == [(7.0, 17.0)]  # 패딩으로 겹쳐 하나로 병합(중복 방지)


def test_extract_range_wav_slices_exactly(tmp_path):
    src = tmp_path / "full.wav"
    make_wav(src, [100, -100] * 32000)  # 4초
    dest = tmp_path / "piece.wav"
    seconds = hybrid.extract_range_wav(src, 1.0, 2.5, dest)
    assert seconds == 1.5
    with wave.open(str(dest), "rb") as audio:
        assert audio.getnframes() == 24000


def test_retranscribe_reuses_adapter_contracts(tmp_path, monkeypatch):
    """재전사는 어댑터의 verify→spawn→parse 계약을 그대로 재사용한다."""
    calls = []
    monkeypatch.setattr(hybrid.engine, "verify_model",
                        lambda model, cancel=None: calls.append("verify"))
    monkeypatch.setattr(hybrid.engine, "_spawn_popen",
                        lambda *a, **kw: calls.append("spawn") or object())

    class FakeProc:
        returncode = 0
        pid = 0

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

        def kill(self):
            pytest.fail("no kill expected")

    monkeypatch.setattr(hybrid.engine, "_wait_for_cli",
                        lambda proc, cancel, timeout: calls.append("wait") or 0)
    # spawn 목이 반환한 객체는 parse_cohere_output가 아니라 파일에서 읽는다 — 파일 준비
    # (parse_cohere_output는 이미 스텁으로 대체했으므로 파일 불필요)
    wav = tmp_path / "piece.wav"
    make_wav(wav, [0] * 32000)
    stdout_rows = json.dumps({
        "file": wav.name, "text": "재전사 결과",
        "segments": [{"t0_ms": 0, "t1_ms": 1500, "text": "재전사 결과"}]})
    monkeypatch.setattr(hybrid.engine, "parse_cohere_output",
                        lambda stdout, stderr, w, dur: (
                            "재전사 결과", [(0.0, 1.5, "재전사 결과")]))
    text, rows = hybrid.retranscribe_range(wav, tmp_path / "m.gguf", tmp_path / "cli.exe")
    assert text == "재전사 결과" and rows and "verify" in calls and "spawn" in calls
