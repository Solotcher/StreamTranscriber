# 엔진 인터페이스 설계 (§6)

## 목적

Whisper와 Cohere라는 서로 다른 CLI/출력 형식을 하나의 계약으로 통일해, UI·하이브리드 PoC·벤치마크가 엔진별 분기 없이 결과를 소비하게 한다. 기존 `transcriber_core.TranscribeOutcome`·`whisper_cpp_engine`·`cohere_cpp_engine` 구현은 재작성하지 않는다 — 어댑터 함수가 표준 구조로 변환한다.

## 구조 (`asr_engine_interface.py`)

```python
@dataclass(frozen=True)
class EngineSegment:
    start_sec: float          # 초
    end_sec: float            # 초
    text: str
    timestamp_type: str       # "segment" | "word" | "none"
    confidence: float | None  # 엔진이 실제 제공할 때만 (근거 없는 생성 금지)

@dataclass(frozen=True)
class EngineResult:
    engine_id: str            # "whisper.cpp-vulkan" | "transcribe.cpp-vulkan"
    model_id: str
    model_revision: str
    quantization: str
    backend: str              # 사용자가 지정한 엔진을 조용히 바꾸지 않는다
    language: str
    duration_sec: float
    elapsed_sec: float        # 측정값이 없으면 0.0 (임의 생성 금지)
    segments: tuple[EngineSegment, ...]
    full_text: str
    audio_complete: bool
    cancelled: bool
    warnings: tuple[str, ...]
```

## 설계 규칙

1. **시각 근거 명시**: `timestamp_type`으로 세그먼트/단어/없음을 구분한다. Cohere는 세그먼트 시각만 제공하므로 "segment"이고, 이를 단어 시각으로 표기하지 않는다. 혼합 타입은 "none"으로 보고해 검증이 단순해진다.
2. **근거 없는 값 생성 금지**: `confidence`는 엔진이 제공할 때만 채운다. CohereResult에 elapsed가 없으면 0.0으로 두고 임의 측정값을 만들지 않는다.
3. **엔진 전환 금지**: `backend`는 사용자가 선택한 것을 그대로 보고한다. CPU 폴백 시에는 백엔드 값이 바뀌므로 UI가 차이를 공개할 수 있다.
4. **불완전 오디오 경고**: `audio_complete=False`면 `warnings`에 원인을 남긴다.

## 변환기

- `from_whisper_outcome(outcome, ...)`: whisper_cpp_engine.TranscribeOutcome → EngineResult (세그먼트 시각은 json offsets에서 온 것으로 "segment")
- `from_cohere_result(result, model_revision)`: cohere_cpp_engine.CohereResult → EngineResult

## 테스트

`tests/test_asr_engine_interface.py` — 6개: timestamp_type 판정(단일/혼합/빈), Whisper 변환(행 보존, confidence None, 취소), Cohere 변환(양자화 표기, 불완전 오디오 경고).
