# 디코드 무결성 신호 연동(묵음 갭·커버리지 오타견 제거) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 오디오가 온전히 디코드됐으면(손상 스킵 0건) 묵음 갭·종료 커버리지·시작 검증을 건너뛰고, 오디오 유실(손상 스킵 있음)이 있을 때만 FAIL로 전환한다 — 실제 방송의 AFK·잔잔한 종료를 오타견하지 않으면서 유실 감지는 유지한다.

**Architecture:** ①`extract_audio_to_wav`가 `(duration_sec, audio_complete)`을 반환(스킵 0건이면 True) ②`TranscribeOutcome`에 `audio_complete: bool = True` 추가 ③`verify_transcript`의 타임스탬프 파생 검사(시작·커버리지·갭)를 `audio_complete=True일 때만` 실행 — 구조 검사(part·헤더·푸터·역순·세그먼트 0개)는 항상 실행. CPU 경로는 디코더가 오류 시 예외로 실패하므로 완료 시 무손실이 확실해 True 고정.

**Tech Stack:** Python 3.12 (.venv), tkinter/ttkbootstrap, PyAV, pytest 153 기반

**Spec:** 사용자 재보고(2026-11-29, "실패 안 되게 보강") + 진단 실증(.tmp\scan_1129.py — 특정 방송 녹화물(3시간 54분) 파일: 디코드 14,054.8초 = 영상 길이 정확히 일치, 손상 스킵 0개, 767초 갭은 1:19:59→1:32:46 실제 AFK, 커버리지 부족은 잔잔한 종료 6.7분 — 전사는 옳고 검증이 오타견). 사용자 선택 A안 (2026-11-29).

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- 각 태스크 TDD, 게이트: `pytest tests/ -q --basetemp=".tmp/pytest-tmp"` (%TEMP% ACL 잠금 우회 — 11-23 룰링)
- 커밋 전 전체 게이트 확인, 종료 시 exe 재빌드 + 스모크 (빌드 전 실행 중 프로세스 확인 — 11-23 룰링)

## Review Focus

- **오디오 무손실 + 긴 무음 구간(AFK 12.8분·잔잔 종료)은 FAIL이 아니어야 한다** → Task 1이 767초 갭·커버리지 부족 케이스로 핀
- **오디오 유실(손상 스킵 있음)은 여전히 FAIL**이어야 한다(정적 결함 은폐 금지) → Task 1의 대조 단정이 핀
- **extract의 무결성 판정이 정확**해야 한다(스킵 0건=True, 스킵 있음=False) → Task 2의 페이크 두 시나리오가 핀
- 구조 검사(part 잔존·헤더·푸터·역순·세그먼트 0개)는 게이팅과 무관하게 **항상 실행** → Task 1에서 기존 테스트 통과 유지가 핀

---

### Task 1: verify_transcript 게이팅 (타임스탬프 파생 검사 조건부 실행)

**Files:**
- Modify: `transcriber_core.py` (`verify_transcript` 시그니처 + `_stamp_issues` 호출 조건, `_stamp_issues` 시작·커버리지·갭 검사 묶음 이동은 불요 — 호출 조건으로만 게이팅)
- Test: `tests/test_core_verify.py` (추가)

**Interfaces:**
- Produces: `verify_transcript(txt, video_stem, duration_sec, audio_complete=False) -> VerifyResult` — **확인된 무손실(audio_complete=True)일 때만** 시작·커버리지·갭 검사 생략. False(유실·미확인 — 기존 파일 등)는 엄격 유지. 역순 등 구조 검사는 항상 실행

- [ ] **Step 1: 실패 테스트** — tests/test_core_verify.py에 추가

```python
def test_silence_class_checks_gated_by_audio_integrity(tmp_path):
    """사용자 버그 A안 — 확인된 무손실이면 긴 무음(갭·짧은 꼬리)은 FAIL이 아니다. 유실·미확인은 엄격."""
    # 767초 갭(1:19:59→1:32:46) + 커버리지 부족 재현 — 11-29 실측 사례의 축소판
    txt = make_txt(tmp_path, [4799.0, 5566.0, 13653.0], duration=14054.0)
    ok = verify_transcript(txt, "clip", 14054.0, audio_complete=True)
    assert ok.ok  # 무손실 확인 → 갭·커버리지·시작 검사 생략
    strict = verify_transcript(txt, "clip", 14054.0)  # 기본 False = 미확인(기존 파일 등)
    assert not strict.ok  # 엄격 유지 → 자가 치유(재변환) 경로 보존
```

(기존 테스트: test_start_check_uses_gap_limit_not_fixed_60s·test_start_boundary_at_gap_limit·test_coverage_shortfall_fails·test_silence_gap_exceeds_limit은 기본 False(엄격) 경로 — 전부 통과 유지)

- [ ] **Step 2: RED 확인** — `pytest tests/test_core_verify.py::test_silence_class_checks_gated_by_audio_integrity -v` → FAIL(TypeError 또는 strict 판정)

- [ ] **Step 3: 구현** — ①`verify_transcript`에 `audio_complete: bool = False` 추가 ②`_stamp_issues`에 `silence_class: bool = True` 추가 — 역순 검사는 항상, 시작·커버리지·갭은 `silence_class`일 때만 ③호출부 `issues.extend(_stamp_issues(stamps, duration_sec, silence_class=not audio_complete))`. 단, `stamps` 비었을 때의 "세그먼트 없음" 검사는 게이팅 밖(항상 실행)

- [ ] **Step 4: GREEN 확인** — `pytest tests/test_core_verify.py -q` 전부 PASS(신규 + 기존 엄격 경로)

- [ ] **Step 5: 커밋** — `git commit -m "fix: gate silence-class checks on audio integrity"`

### Task 2: extract 무결성 반환 + 상류 배선

**Files:**
- Modify: `whisper_cpp_engine.py`(extract 튜플 반환 + 스킵 카운트, 호출부), `transcriber_core.py`(TranscribeOutcome 필드), `gui_app.py`(`_finish_row` 전달)
- Test: `tests/test_gpu_wav.py`(추가+갱신), `tests/test_gpu_transcribe.py`(목 갱신)

**Interfaces:**
- Produces: `extract_audio_to_wav(video, out_wav) -> tuple[float, bool]`(duration, 손상 스킵 0건 여부), `TranscribeOutcome.audio_complete: bool = True`
- Consumes: Task 1의 verify 시그니처

- [ ] **Step 1: 실패 테스트** — tests/test_gpu_wav.py에 추가 + 기존 언팩 갱신

```python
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

    duration, complete = extract_audio_to_wav(tmp_path / "in.wav", tmp_path / "out.wav")
    assert complete is False  # 손상 스킵 1건 → 유실 있음
```

(기존 테스트 갱신: `test_extracts_16k_mono_with_duration`·`test_skips_corrupt_packets`는 튜플 언팩으로 — 전자 `complete is True` 단정 추가, 후자 `complete is False` 유지)

- [ ] **Step 2: RED 확인** — `pytest tests/test_gpu_wav.py -v` → FAIL(언팩 오류)

- [ ] **Step 3: 구현** — ①extract: `skipped = 0`, InvalidDataError 분기에서 `skipped += 1`, 반환 `(total_samples / _WAV_TARGET_RATE, skipped == 0)` ②호출부 `duration_sec, audio_complete = extract_audio_to_wav(video, wav_path)` ③`TranscribeOutcome`에 `audio_complete: bool = True` 추가(CPU 경로 주석: 디코더 오류 시 예외로 실패하므로 완료=무손실) ④GPU outcome 인자 추가 ⑤`_finish_row` verify 호출에 `audio_complete=outcome.audio_complete` 전달

- [ ] **Step 4: GREEN 확인** — `pytest tests/ -q --basetemp=".tmp/pytest-tmp"` 전부 PASS(test_gpu_transcribe 목 3곳은 `(10.0, True)`로 갱신)

- [ ] **Step 5: 커밋** — `git commit -m "feat: gate silence-class verification on decode integrity"`

### Task 3: 게이트 + 재빌드 + 스모크 + 로그

- [ ] **Step 1:** 전체 게이트 PASS(플레이크 재실행 기준)
- [ ] **Step 2:** 실행 중 프로세스 확인 후 `.\build.ps1` BUILD OK
- [ ] **Step 3:** 스모크(10초 생존)
- [ ] **Step 4:** `logs\work.log` 7필드 기록, 최종 리뷰(신규 서브에이전트) 후 보고

## 향후 과제 (이번 범위 밖)

- 기존 완성본 재스캔 경로는 audio_complete을 알 수 없어 기본 False(엄격) — FAIL된 기존 파일은 재드롭 시 자동 재변환으로 자가 치유
- CPU(faster-whisper) 경로 무결성은 완료=무손실 전제(디코더 오류 시 예외) — VAD 기반 재설계는 10분+ 유실 재발 시 별도 과제
