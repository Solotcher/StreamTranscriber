"""§6 공통 엔진 인터페이스 계약 — 변환기의 표준 구조를 고정한다."""
import sys
import threading
from types import SimpleNamespace

import pytest

import asr_engine_interface as iface
from asr_engine_interface import (
    TIMESTAMP_NONE,
    TIMESTAMP_SEGMENT,
    EngineSegment,
    EngineResult,
)


def test_engine_result_reports_timestamp_type():
    result = EngineResult(
        engine_id="transcribe.cpp-vulkan", model_id="cohere-transcribe-2.0",
        model_revision="x", quantization="Q8_0", backend="vulkan", language="ko",
        duration_sec=2.0, elapsed_sec=0.1,
        segments=(EngineSegment(0, 1, "한국어", TIMESTAMP_SEGMENT),),
        full_text="한국어", audio_complete=True, cancelled=False)
    assert result.timestamp_type == TIMESTAMP_SEGMENT


def test_mixed_timestamp_types_report_as_none():
    result = EngineResult(
        engine_id="x", model_id="m", model_revision="r", quantization="q",
        backend="vulkan", language="ko", duration_sec=2, elapsed_sec=0,
        segments=(EngineSegment(0, 1, "가", TIMESTAMP_SEGMENT),
                  EngineSegment(1, 2, "나", "word")),
        full_text="가 나", audio_complete=True, cancelled=False)
    assert result.timestamp_type == TIMESTAMP_NONE


def test_whisper_outcome_conversion_preserves_rows_and_flags():
    outcome = SimpleNamespace(
        segment_count=1, elapsed_sec=3.0, duration_sec=10.0, cancelled=False,
        subtitle_rows=((0.5, 2.5, "안녕"),), audio_complete=True)
    result = iface.from_whisper_outcome(
        outcome, model_id="whisper-large-v3", model_revision="ggml-q5_0",
        quantization="Q5_0", language="ko")
    assert result.engine_id == "whisper.cpp-vulkan" and result.backend == "vulkan"
    assert result.segments[0].timestamp_type == TIMESTAMP_SEGMENT
    assert result.segments[0].confidence is None  # 근거 없는 신뢰도 생성 금지
    assert result.full_text == "안녕"


def test_cancelled_whisper_outcome_has_no_segments():
    outcome = SimpleNamespace(
        segment_count=0, elapsed_sec=1.0, duration_sec=0.0, cancelled=True,
        subtitle_rows=(), audio_complete=True)
    result = iface.from_whisper_outcome(
        outcome, model_id="whisper-large-v3", model_revision="r", quantization="q",
        language="ko")
    assert result.cancelled and result.timestamp_type == TIMESTAMP_NONE


def test_cohere_result_conversion_and_warning():
    result = SimpleNamespace(
        text="한국어 전사", segments=((0.12, 1.34, "한국어 전사"),),
        duration_sec=2.0, audio_complete=True)
    converted = iface.from_cohere_result(result, model_revision="fcdf11c")
    assert converted.engine_id == "transcribe.cpp-vulkan"
    assert converted.quantization == "Q8_0"
    assert converted.segments[0].timestamp_type == TIMESTAMP_SEGMENT
    assert converted.warnings == ()


def test_incomplete_audio_adds_warning():
    result = SimpleNamespace(
        text="", segments=(), duration_sec=1.0, audio_complete=False)
    converted = iface.from_cohere_result(result, model_revision="fcdf11c")
    assert converted.audio_complete is False and converted.warnings == ("불완전한 오디오 추출",)


def test_chunked_result_conversion_reports_chunk_stats():
    """P15-06 — 청킹 상태를 실측값으로 보고한다(임의 생성 금지)."""
    from types import SimpleNamespace
    chunked = SimpleNamespace(
        status="incomplete", duration_sec=300.0,
        segments=((0.0, 2.0, "가"),), full_text="가", audio_complete=False,
        chunks=(SimpleNamespace(status="ok", depth=0),
                SimpleNamespace(status="ok", depth=1),
                SimpleNamespace(status="error", depth=1)),
        warnings=("청크 2 실패",), truncated_chunks=1)
    result = iface.from_chunked_result(
        chunked, model_revision="fcdf11c", model_id="cohere-transcribe-2.0",
        quantization="Q8_0", elapsed_sec=42.0)
    assert result.total_chunks == 3 and result.ok_chunks == 2
    assert result.failed_chunks == 1 and result.retried_chunks == 2
    assert result.output_truncations == 1
    assert result.partial_result is True and result.audio_complete is False
    assert result.elapsed_sec == 42.0  # 실측값


def test_cohere_result_elapsed_only_when_measured():
    from types import SimpleNamespace
    result = SimpleNamespace(text="가", segments=((0.0, 1.0, "가"),),
                             duration_sec=2.0, audio_complete=True)
    assert iface.from_cohere_result(result, model_revision="r").elapsed_sec == 0.0
    measured = iface.from_cohere_result(result, model_revision="r", elapsed_sec=9.5)
    assert measured.elapsed_sec == 9.5


def test_existing_interface_consumers_unchanged():
    """기존 소비자 호환 — 기본 확장 필드는 None."""
    outcome = SimpleNamespace(
        segment_count=1, elapsed_sec=1.0, duration_sec=2.0, cancelled=False,
        subtitle_rows=((0.0, 1.0, "가"),), audio_complete=True)
    result = iface.from_whisper_outcome(
        outcome, model_id="m", model_revision="r", quantization="q", language="ko")
    assert result.total_chunks is None and result.partial_result is False
