# 시작 검증 기준 상향(B안) + lead-in 장치 정리 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 3~10분 인트로 영상의 검증 오타견을 해소한다 — 시작 기준을 고정 60초(+lead-in 보정)에서 묵음 갭 한도(MAX_GAP_SEC=600초)로 상향하고, 소비자를 잃은 lead-in 측정 장치를 제거한다.

**Architecture:** transcriber_core의 시작 검증 1곳 수정 + 11-19에 도입한 lead-in 계측 계약(extract 튜플 반환·TranscribeOutcome.lead_in_sec·verify lead_in_sec 파라미터)을 역방향으로 제거해 원래 시그니처로 복귀. 검증의 나머지 계약(푸터 일치·역순·종료 커버리지·묵음 갭)은 무변경.

**Tech Stack:** Python 3.12 (.venv), tkinter/ttkbootstrap, PyAV, pytest 155 기반

**Spec:** 사용자 재보고(2026-11-23, "3~10분 공백 영상이 계속 FAIL") + 재현 실증(.tmp\repro_noisy_intro.py — 노이즈 인트로 lead_in=0.00s → FAIL) + 사용자 선택 B안. 근원: 인트로 "공백"은 디지털 무음이 아니라 미세 노이즈(진폭 800 ≈ -32dB > 임계 300)일 수 있어 진폭 기반 lead-in이 0으로 측정됨.

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- 각 태스크 TDD, 게이트: `.venv\Scripts\python.exe -m pytest tests/ -q` (플레이크 시 재실행 기준 — 11-20 룰링)
- 종료 시 exe 재빌드 + 스모크 (검증 로직이 dist에 반영)
- 커밋 전 전체 게이트 확인 (11-20 재범 방지 룰링)

## Review Focus

- **노이즈 인트로(음성 아닌 미세 신호)에서도 FAIL이 나지 않아야 한다** → Task 1의 150초 첫 발화 케이스가 핀
- **10분을 넘는 첫 발화는 여전히 검출**되어야 한다(시작 검증의 잔존 가치) → Task 1의 700초 케이스가 핀
- **lead-in 제거 후에도 extract·verify 계약이 원래 형태로 복귀**했는가(죽은 코드 잔존 금지) → Task 2의 grep 0건 + 기존 테스트 복귀가 핀

---

### Task 1: 시작 기준을 묵음 갭 한도(600초)로 상향

**Files:**
- Modify: `transcriber_core.py` (`_stamp_issues` 시작 검사)
- Test: `tests/test_core_verify.py` (기존 lead_in 테스트를 B안 계약으로 교체)

**Interfaces:** verify_transcript는 이 태스크에서 시그니처 무변경(lead_in_sec 파라미터 제거는 Task 2)

- [ ] **Step 1: 실패 테스트** — test_start_check_relative_to_leading_silence를 교체

```python
def test_start_check_uses_gap_limit_not_fixed_60s(tmp_path):
    """사용자 버그 B안 — 시작 기준은 묵음 갭 한도(600초): 3~10분 인트로는 OK, 그 이상은 검출."""
    txt = make_txt(tmp_path, [150.0, 590.0], duration=600.0)
    ok = verify_transcript(txt, "clip", 600.0)
    assert ok.ok  # 첫 발화 150초(2.5분 인트로) — 600초 한도 내
    late = make_txt(tmp_path, [700.0, 900.0], duration=900.0)
    result = verify_transcript(late, "clip", 900.0)
    assert not result.ok and any("시작" in i for i in result.issues)  # 11.6분 인트로 → 여전 검출
```

(기존 테스트 test_start_check_relative_to_leading_silence는 삭제 — lead_in_sec 계약이 Task 2에서 제거되기 때문)

- [ ] **Step 2: RED 확인** — `pytest tests/test_core_verify.py -v` → 신규 FAIL(현재 60초 기준으로 150초 첫 발화 FAIL)

- [ ] **Step 3: 구현** — 시작 검사를 `if _stamp_seconds(stamps[0]) >= MAX_GAP_SEC:` 로 교체, 문구의 기준 표시도 `format_timestamp(MAX_GAP_SEC)`

- [ ] **Step 4: GREEN 확인** — `pytest tests/test_core_verify.py -q` PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: raise start-check threshold to the silence-gap limit"`

### Task 2: 소비자를 잃은 lead-in 장치 제거 (죽은 코드 정리)

**Files:**
- Modify: `whisper_cpp_engine.py`(extract float 반환 복귀, `_signal_index` 삭제, 호출부 복귀), `transcriber_core.py`(TranscribeOutcome.lead_in_sec 삭제, verify_transcript lead_in_sec 파라미터 삭제), `gui_app.py`(`_finish_row` verify 호출 원복)
- Test: `tests/test_gpu_wav.py`(언팩 원복 + lead-in 측정 테스트 2건 삭제), `tests/test_core_verify.py`(Task 1에서 정리됨)

**Interfaces:** extract_audio_to_wav → float(11-19 Task 3 이전 계약), TranscribeOutcome 원래 5필드, verify_transcript 3파라미터

- [ ] **Step 1: 계약 원복** — extract는 `(duration, lead_in)` → `duration` float, `_signal_index` 삭제, 호출부 `duration_sec = extract_audio_to_wav(video, wav_path)` 복귀
- [ ] **Step 2: 상류 원복** — TranscribeOutcome에서 `lead_in_sec` 필드 삭제, GPU outcome 인자 제거, verify_transcript에서 `lead_in_sec` 파라미터·`_stamp_issues` 전달 제거, `_finish_row`의 `lead_in_sec=outcome.lead_in_sec` 제거
- [ ] **Step 3: 테스트 정리** — test_gpu_wav의 언팩 2건 float 복귀, `test_measures_leading_silence`·`test_signal_index_detects_fullscale_negative` 삭제
- [ ] **Step 4: 검증** — `pytest tests/ -q` 전부 PASS + `Select-String lead_in *.py tests\*.py` → 매치 0건(문서·로그 제외)
- [ ] **Step 5: 커밋** — `git commit -m "refactor: drop lead-in measurement after threshold change"`

### Task 3: 게이트 + 재빌드 + 스모크 + 로그

- [ ] **Step 1:** `pytest tests/ -q` 전부 PASS(플레이크 재실행 기준)
- [ ] **Step 2:** `.\build.ps1` BUILD OK
- [ ] **Step 3:** 스모크(10초 생존)
- [ ] **Step 4:** `logs\work.log` 7필드 기록, 최종 리뷰(신규 서브에이전트) 후 보고
