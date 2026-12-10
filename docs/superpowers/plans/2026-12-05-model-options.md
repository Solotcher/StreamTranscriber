# 모델 선택 옵션 복원(빠름 q5_0 기본 + 고품질 f16) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 전사 시간 불만(사용자 재보고)을 해소하기 위해 이전 모델(large-v3 q5_0, 1.08GB)을 **기본 선택**으로 복원하고, 정확도 우선용 f16(3.1GB)을 **고품질 옵션**으로 유지한다 — 두 파일 모두 이미 캐시에 존재(다운로드 불요).

**Architecture:** 모델 id 체계를 2개로 분리 — `large-v3-q5_0`(빠름, GPU GGUF q5_0)과 `large-v3-f16`(고품질, GPU GGUF f16). CPU(faster-whisper) 경로는 두 id 모두 동일 large-v3 CT2 모델로 매핑(양자화 차이는 GGUF에만 존재). 표시명은 MODEL_CHOICES 순서로 콤보박스 기본값(첫 항목)이 빠름이 되게 한다.

**Tech Stack:** Python 3.12 (.venv), tkinter/ttkbootstrap, whisper.cpp Vulkan, faster-whisper, pytest 157 기반

**Spec:** 사용자 요구("전사 시간이 너무 오래걸림 — 이전모델로 돌리거나 선택사항에 넣어줘") + 12-04 A/B 실측(q5_0 말구간 양호·노래 환각, f16 노래 개선·~15% 느림). 캐시 실측: ggml-large-v3-q5_0.bin(1.08GB)·ggml-large-v3.bin(3,095,033,483B) 모두 존재.

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- TDD, 게이트: `pytest tests/ -q --basetemp=".tmp/pytest-tmp"`, 커밋 전 전체 게이트
- 종료 시 exe 재빌드 + 스모크 (빌드 전 실행 중 프로세스 확인 — 11-23 룰링)

## Review Focus

- **GPU 경로: 두 id 모두 gguf_path_for로 해석**되어야 한다 → Task 1 맵 핀이 것
- **CPU 경로: 두 id 모두 faster-whisper large-v3로 로드**되어야 한다(양자화 차이는 GGUF에만 존재 — CPU 결과 동일) → Task 2의 load_model 매핑 테스트가 핀
- **콤보박스 기본값(첫 항목)이 빠름(q5_0)**이어야 한다(사용자 불만 해소) → Task 2의 MODEL_CHOICES 순서 단정이 핀
- 표시명→id 변환(model_id_for)이 신규 표시명을 정확히 변환 → Task 1 테스트가 핀

---

### Task 1: 모델 id 체계 재편 (GGUF_MODEL_MAP + MODEL_CHOICES + model_id_for)

**Files:**
- Modify: `whisper_cpp_engine.py`(GGUF_MODEL_MAP), `transcriber_core.py`(MODEL_CHOICES·TranscribeConfig 기본값)
- Test: `tests\test_gpu_paths.py`, `tests\test_core_format.py`

**Interfaces:**
- Produces: `GGUF_MODEL_MAP` = {`large-v3-q5_0`: (q5_0파일, 1081140203), `large-v3-f16`: (f16파일, 3095033483), `small`: (small파일, 190085487)}, `MODEL_CHOICES` = (("large-v3 (빠름)", "large-v3-q5_0"), ("large-v3 (고품질)", "large-v3-f16"), ("small (빠름)", "small")), `TranscribeConfig.model_id` 기본값 "large-v3-q5_0"

- [ ] **Step 1: 실패 테스트** — test_gpu_paths의 맵 핀을 3항목 계약으로 교체 + test_core_format의 model_id_for 테스트 교체

```python
# test_gpu_paths.py
def test_model_map_has_speed_and_quality_variants():
    assert GGUF_MODEL_MAP["large-v3-q5_0"] == ("ggml-large-v3-q5_0.bin", 1081140203)
    assert GGUF_MODEL_MAP["large-v3-f16"] == ("ggml-large-v3.bin", 3095033483)
    assert GGUF_MODEL_MAP["small"][0] == "ggml-small-q5_1.bin"

def test_paths_live_in_user_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("whisper_cpp_engine.Path.home", lambda: tmp_path)
    assert models_cache_dir() == tmp_path / ".cache" / "stream-transcriber"
    assert gguf_path_for("large-v3-q5_0") == models_cache_dir() / "ggml-large-v3-q5_0.bin"
    assert gguf_path_for("large-v3-f16") == models_cache_dir() / "ggml-large-v3.bin"
```

```python
# test_core_format.py — model_id_for 테스트 교체
def test_model_id_for_new_choices():
    assert model_id_for("large-v3 (빠름)") == "large-v3-q5_0"
    assert model_id_for("large-v3 (고품질)") == "large-v3-f16"
    with pytest.raises(ValueError):
        model_id_for("large-v3")  # 구 표시명 제거 확인
```

- [ ] **Step 2: RED 확인** — 두 파일 실행 → FAIL(KeyError·ValueError)

- [ ] **Step 3: 구현** — ①GGUF_MODEL_MAP 교체(위 계약대로) ②MODEL_CHOICES 교체(빠름이 첫 항목) ③TranscribeConfig.model_id 기본값 "large-v3-q5_0"

- [ ] **Step 4: GREEN 확인** — `pytest tests/test_gpu_paths.py tests/test_core_format.py -q` PASS

- [ ] **Step 5: 커밋** — `git commit -m "feat: restore fast q5_0 as default and keep f16 as quality option"`

### Task 2: CPU 매핑 + GUI 라벨 + 기존 핀 정리

**Files:**
- Modify: `transcriber_core.py`(`load_model` 매핑 1줄), `gui_app.py`(hint 라벨 1줄)
- Test: `tests\test_core_engine.py` 또는 test_core_format(로드 매핑 핀), `tests\test_ui_layout.py`(힌트 문구 핀 갱신)

**Interfaces:**
- Produces: `load_model`이 "large-v3-q5_0"·"large-v3-f16"을 faster-whisper "large-v3"으로 매핑(CPU 결과 동일)

- [ ] **Step 1: 실패 테스트** — load_model 매핑: TranscribeConfig(model_id="large-v3-q5_0")으로 load_model이 faster-whisper "large-v3"을 로드하는지 — 실제 로드는 무거우므로 monkeypatch로 WhisperModel 호출 인자를 캡처해 단정

```python
def test_load_model_maps_quant_ids_to_base(monkeypatch, tmp_path):
    """CPU 경로 — 양자화 id도 faster-whisper base 모델로 로드되어야 한다."""
    import transcriber_core
    captured = {}
    fake_fw = types.ModuleType("faster_whisper")
    class FakeWhisperModel:
        def __init__(self, model_id, **kw):
            captured["model_id"] = model_id
    fake_fw.WhisperModel = FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    transcriber_core.load_model(TranscribeConfig(model_id="large-v3-q5_0"))
    assert captured["model_id"] == "large-v3"  # 양자화 id → base 매핑
```

- [ ] **Step 2: RED 확인** — FAIL(captured가 "large-v3-q5_0" 그대로)

- [ ] **Step 3: 구현** — load_model 내 `fw_id = {"large-v3-q5_0": "large-v3", "large-v3-f16": "large-v3"}.get(config.model_id, config.model_id)` 후 WhisperModel(fw_id, ...)

- [ ] **Step 4: GUI 라벨 갱신** — hint "모델 캐시: large-v3 · small" → "모델 캐시: large-v3 (빠름/고품질) · small" + test_ui_layout 힌트 핀 갱신

- [ ] **Step 5: GREEN 확인** — 전체 게이트 PASS

- [ ] **Step 6: 커밋** — `git commit -m "feat: map quant model ids on cpu path and update labels"`

### Task 3: 게이트 + 재빌드 + 스모크 + 로그

- [ ] **Step 1:** 전체 게이트 PASS
- [ ] **Step 2:** 실행 중 프로세스 확인 후 `.\build.ps1` BUILD OK
- [ ] **Step 3:** 스모크(10초 생존)
- [ ] **Step 4:** `logs\work.log` 7필드 기록, 최종 리뷰(신규 서브에이전트) 후 보고
