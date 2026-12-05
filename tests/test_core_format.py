"""transcriber_core 순수 포맷 함수 테스트 — 계획 Task 2의 고정 기댓값을 핀다."""

from transcriber_core import (
    build_footer,
    build_header,
    format_eta,
    format_segment,
    format_timestamp,
    model_id_for,
)


def test_format_timestamp_zero():
    assert format_timestamp(0) == "[00:00:00]"


def test_format_timestamp_hours_minutes_seconds():
    assert format_timestamp(3661) == "[01:01:01]"


def test_format_timestamp_negative_clamped():
    assert format_timestamp(-5) == "[00:00:00]"


def test_format_segment_strips_text():
    assert format_segment(61.2, " 안녕 ") == "[00:01:01] 안녕"


def test_format_eta_under_minute_shows_seconds():
    assert format_eta(30) == "남은 약 30초"


def test_format_eta_minutes():
    assert format_eta(2820) == "남은 약 47분"


def test_format_eta_hours_and_minutes():
    assert format_eta(5520) == "남은 약 1시간 32분"


def test_build_header_contains_metadata():
    header = build_header("a.mp4", "large-v3", "ko", "int8")
    lines = header.splitlines()
    assert lines[0] == "# 대화 스크립트"
    assert "# 원본: a.mp4" in lines
    assert "# 모델: large-v3 (faster-whisper, int8) / 언어: ko" in lines


def test_build_footer_counts_and_elapsed():
    assert build_footer(3, 8.4) == "# 완료: 세그먼트 3개, 소요 8초"


def test_model_id_for_known_display_names():
    assert model_id_for("large-v3 (빠름)") == "large-v3-q5_0"
    assert model_id_for("large-v3 (고품질)") == "large-v3-f16"
    assert model_id_for("small (빠름)") == "small"


def test_default_model_is_fast_q5_0():
    """리뷰 Important — 기본 모델 회귀 핀: 빠른 q5_0이 기본(전사 시간 불만 해소 계약)."""
    from transcriber_core import MODEL_CHOICES, TranscribeConfig

    assert MODEL_CHOICES[0] == ("large-v3 (빠름)", "large-v3-q5_0")
    assert TranscribeConfig().model_id == "large-v3-q5_0"


def test_load_model_maps_quant_ids_to_base(monkeypatch):
    """CPU 경로 — 양자화 id(q5_0/f16)도 faster-whisper base 모델로 로드되어야 한다(결과 동일)."""
    import sys
    import types

    from transcriber_core import TranscribeConfig, load_model

    captured = {}
    fake_fw = types.ModuleType("faster_whisper")

    class FakeWhisperModel:
        def __init__(self, model_id, **kw):
            captured["model_id"] = model_id

    fake_fw.WhisperModel = FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    load_model(TranscribeConfig(model_id="large-v3-q5_0"))
    assert captured["model_id"] == "large-v3"  # 양자화 id → base 매핑
    load_model(TranscribeConfig(model_id="large-v3-f16"))
    assert captured["model_id"] == "large-v3"  # f16도 동일 base
    load_model(TranscribeConfig(model_id="small"))
    assert captured["model_id"] == "small"  # 기존 id 무변경


def test_model_id_for_unknown_display_raises():
    import pytest

    with pytest.raises(ValueError):
        model_id_for("없는 모델")
