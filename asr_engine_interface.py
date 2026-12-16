"""공통 엔진 인터페이스 — Whisper·Cohere 결과를 하나의 계약으로 통일한다(§6).

기존 transcriber_core.TranscribeOutcome과 whisper_cpp_engine/cohere_cpp_engine의
결과를 재작성하지 않고, 어댑터가 이 모듈의 표준 구조로 변환해 반환한다.
UI·하이브리드 PoC는 이 구조만 소비한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# 표기 단위 — 엔진이 실제로 제공하는 것만 허용한다(근거 없는 시각 생성 금지).
TIMESTAMP_SEGMENT = "segment"
TIMESTAMP_WORD = "word"
TIMESTAMP_NONE = "none"


@dataclass(frozen=True)
class EngineSegment:
    """전사 세그먼트 1개 — 초 단위 시각과 시각의 근거 유형을 함께 보고한다."""

    start_sec: float
    end_sec: float
    text: str
    timestamp_type: str  # TIMESTAMP_* 상수
    confidence: float | None = None  # 엔진이 실제 제공할 때만 채운다


@dataclass(frozen=True)
class EngineResult:
    """엔진 실행 결과 표준 구조 — 지시서 §6 필수 반환 정보.

    P15-06 확장 필드: 청킹 실행의 상태를 실측값으로 보고한다. 기본값은
    기존 소비자(테스트·UI)와의 호환성을 유지한다.
    """

    engine_id: str
    model_id: str
    model_revision: str
    quantization: str
    backend: str  # "vulkan" | "cpu" 등 — 사용자 지정 엔진을 조용히 바꾸지 않는다
    language: str
    duration_sec: float
    elapsed_sec: float
    segments: tuple[EngineSegment, ...]
    full_text: str
    audio_complete: bool
    cancelled: bool
    warnings: tuple[str, ...] = field(default_factory=tuple)
    # --- P15-06 확장: 청킹 실행 상태 (기본값 None = 단일 실행 경로) ---
    total_chunks: int | None = None
    ok_chunks: int | None = None
    failed_chunks: int | None = None
    retried_chunks: int | None = None
    input_range_verified: bool | None = None
    output_truncations: int | None = None
    partial: bool | None = None

    @property
    def timestamp_type(self) -> str:
        """세그먼트 전체의 시각 근거 — 혼합은 허용하지 않는다(검증이 단순해진다)."""
        if not self.segments:
            return TIMESTAMP_NONE
        kinds = {segment.timestamp_type for segment in self.segments}
        return kinds.pop() if len(kinds) == 1 else TIMESTAMP_NONE

    @property
    def partial_result(self) -> bool:
        """부분 결과 여부 — audio_complete=True만으로 완전 전사를 단정하지 않는다."""
        return bool(self.partial) or bool(self.failed_chunks)


def from_whisper_outcome(
    outcome: Any,
    *,
    engine_id: str = "whisper.cpp-vulkan",
    model_id: str,
    model_revision: str,
    quantization: str,
    language: str,
) -> EngineResult:
    """whisper_cpp_engine.TranscribeOutcome을 표준 구조로 변환한다.

    Whisper 세그먼트 시각은 json offsets에서 온 세그먼트 단위 근거다. 취소 결과는
    subtitle_rows가 비어 있고 cancelled=True로 보고한다.
    """
    rows = tuple(
        EngineSegment(start, end, text, TIMESTAMP_SEGMENT)
        for start, end, text in (outcome.subtitle_rows or ())
    )
    return EngineResult(
        engine_id=engine_id,
        model_id=model_id,
        model_revision=model_revision,
        quantization=quantization,
        backend="vulkan",
        language=language,
        duration_sec=outcome.duration_sec,
        elapsed_sec=outcome.elapsed_sec,
        segments=rows,
        full_text=" ".join(text for _, _, text in (outcome.subtitle_rows or ())),
        audio_complete=outcome.audio_complete,
        cancelled=outcome.cancelled,
    )


def from_cohere_result(
    result: Any, *, model_revision: str, model_id: str = "cohere-transcribe-2.0",
    quantization: str = "Q8_0", elapsed_sec: float | None = None,
    backend: str = "vulkan",
) -> EngineResult:
    """cohere_cpp_engine.CohereResult를 표준 구조로 변환한다.

    elapsed_sec는 실측값이 전달될 때만 채운다 — 없으면 0.0(측정 안 함)을 유지해
    임의 시간을 생성하지 않는다. 청킹 실행 상태는 from_chunked_result로 변환한다.
    """
    rows = tuple(
        EngineSegment(start, end, text, TIMESTAMP_SEGMENT)
        for start, end, text in result.segments
    )
    return EngineResult(
        engine_id="transcribe.cpp-vulkan",
        model_id=model_id,
        model_revision=model_revision,
        quantization=quantization,
        backend=backend,
        language="ko",
        duration_sec=result.duration_sec,
        elapsed_sec=elapsed_sec or 0.0,  # 실측값이 없으면 0.0 — 임의 생성 금지
        segments=rows,
        full_text=result.text,
        audio_complete=result.audio_complete,
        cancelled=False,
        warnings=() if result.audio_complete else ("불완전한 오디오 추출",),
    )


def from_chunked_result(
    result: Any, *, model_revision: str, model_id: str, quantization: str,
    elapsed_sec: float,
) -> EngineResult:
    """cohere_chunked_engine.ChunkedResult를 표준 구조로 변환한다(P15-06).

    청크 상태 통계를 실측값으로 보고하고, 미완료 청크가 있으면 partial_result=True.
    """
    rows = tuple(
        EngineSegment(start, end, text, TIMESTAMP_SEGMENT)
        for start, end, text in result.segments
    )
    ok = sum(1 for c in result.chunks if c.status == "ok")
    failed = sum(1 for c in result.chunks if c.status not in ("ok", "cancelled"))
    retried = sum(1 for c in result.chunks if c.depth > 0)
    return EngineResult(
        engine_id="transcribe.cpp-vulkan",
        model_id=model_id,
        model_revision=model_revision,
        quantization=quantization,
        backend="vulkan",
        language="ko",
        duration_sec=result.duration_sec,
        elapsed_sec=elapsed_sec,
        segments=rows,
        full_text=result.full_text,
        audio_complete=result.audio_complete,
        cancelled=result.status == "cancelled",
        warnings=tuple(result.warnings),
        total_chunks=len(result.chunks),
        ok_chunks=ok,
        failed_chunks=failed,
        retried_chunks=retried,
        input_range_verified=result.status == "ok",
        output_truncations=result.truncated_chunks,
        partial=result.status != "ok",
    )
