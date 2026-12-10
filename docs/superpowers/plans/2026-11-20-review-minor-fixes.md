# 리뷰 Minor 3건 + Tk 플레이크 수습 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 2026-11-19 최종 리뷰가 남긴 Minor 3건을 수정하고, 간헐 _tkinter 실패의 근원(외부 소프트웨어의 Tk 라이브러리 파일 일시 미판돈)을 우리 코드로 흡수 가능한 범위(테마 레이어 1회 재시도)까지 수습한다.

**Architecture:** 기존 구조 무변경 — whisper_cpp_engine(측정 1줄), transcriber_core(문구 1줄), ui_theme(재시도 3줄), 테스트 2파일. 플레이크의 근본 제거는 사용자 측 백신 제외가 정답이므로 코드는 흡수만 담당한다.

**Tech Stack:** Python 3.12 (.venv), tkinter/ttkbootstrap 2.2.7, PyAV, pytest 150 기반

**Spec:** 2026-11-19 최종 리뷰 보고서(서브에이전트) Minor 3건 + 룰링(_tkinter 환경 결함, 변경 전 커밋 재현 실증). 사용자 승인: "추천으로 진행" (2026-11-20).

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- 각 태스크 TDD RED→GREEN (주석 전용 변경 제외), 게이트: `.venv\Scripts\python.exe -m pytest tests/ -q`
- 신규 의존성 금지, 25줄 함수 룰 유지
- 종료 시 exe 재빌드(lead-in·문구가 dist에 반영) + 스모크

## Review Focus

- **-32768 풀스케일 음의 피크가 무음으로 오판**되지 않아야 한다(int16 abs 오버플로우) → Task 1이 핀
- **시작 FAIL 문구가 실제 판정 기준(60+lead_in)을 표시**해야 한다 → Task 2가 핀
- **일시적 TclError 후 테마 레이어가 스스로 회복**해야 한다(재시도 1회) → Task 4가 핀
- 플레이크 근원은 코드 밖(백신·인덱서의 Tk 라이브러리 파일 일시 미판돈) — 사용자 측 제외 권고로 종결, 코드에서 재시도 이상의 착수 금지

---

### Task 1: lead-in 측정 int16 abs 오버플로우 수정

**Files:**
- Modify: `whisper_cpp_engine.py` (검출 로직을 `_signal_index(arr, offset)` 헬퍼로 추출 + astype(np.int32) 수정, 루프는 헬퍼 호출로 교체)
- Test: `tests/test_gpu_wav.py` (추가)

**Interfaces:**
- Produces: `_signal_index(arr: np.ndarray, offset: int) -> int` — 청크 내 첫 신호 샘플의 절대 인덱스, 없으면 -1
- 반환 계약 무변경 — `(duration_sec, lead_in_sec)`

- [ ] **Step 1: 실패 테스트** — tests/test_gpu_wav.py에 추가

```python
def test_signal_index_detects_fullscale_negative():
    """리뷰 Minor — int16 abs 오버플로우(-32768 → -32768)도 신호로 검출해야 한다."""
    import numpy as np

    from whisper_cpp_engine import _signal_index

    arr = np.array([0, -32768, 1000], dtype=np.int16)
    assert _signal_index(arr, 22050) == 22051
    assert _signal_index(np.zeros(5, dtype=np.int16), 0) == -1
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_gpu_wav.py::test_signal_index_detects_fullscale_negative -v` → FAIL (ImportError — 헬퍼 부재)

- [ ] **Step 3: 구현** — whisper_cpp_engine.py에 `_signal_index` 추가(내부에서 `import numpy as np` 지연, `np.abs(arr.astype(np.int32)) > _SILENCE_AMPLITUDE`) + extract 루프의 인라인 검출을 `lead_in_samples = _signal_index(arr, total_samples)` 호출로 교체(extract 내 numpy 임포트 제거)

- [ ] **Step 4: GREEN 확인** — 동일 명령 + `pytest tests/test_gpu_wav.py -q` 전부 PASS(기존 wav 통합 테스트는 리샘플러 링잉으로 -32768을 우회 검출하므로 본 단위 핀이 유일한 정확 핀 — Ruling)

- [ ] **Step 5: 커밋** — `git commit -m "fix: detect fullscale negative samples in lead-in measurement"`

### Task 2: 시작 FAIL 문구가 실제 기준을 표시하도록 갱신

**Files:**
- Modify: `transcriber_core.py` (`_stamp_issues` 시작 이슈 문구 1줄)
- Test: `tests/test_core_verify.py` (기존 테스트에 단정 추가)

**Interfaces:** 이슈 접두 "시작" 유지(기존 핀 호환) — 판정 기준 시각(60+lead_in)을 문구에 포함

- [ ] **Step 1: 실패 테스트** — test_start_check_relative_to_leading_silence의 지연 케이스에 단정 추가: `assert "00:02:20" in [i for i in late.issues if "시작" in i][0]` (lead_in=80 → 기준 140초)

- [ ] **Step 2: RED 확인** — `pytest tests/test_core_verify.py -v` → FAIL (문구에 기준 시각 없음)

- [ ] **Step 3: 구현** — 문구를 `f"시작 시각 기준 초과 (기준 {format_timestamp(60 + lead_in_sec)} / 첫 줄 {format_timestamp(_stamp_seconds(stamps[0]))})"` 로 교체

- [ ] **Step 4: GREEN 확인** — `pytest tests/test_core_verify.py -q` PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: report actual start threshold in verification issue"`

### Task 3: numpy 지역 임포트 의도 주석

**Files:**
- Modify: `whisper_cpp_engine.py` (`_signal_index` 내부의 `import numpy as np` 행에 주석 1줄 — Task 1에서 헬퍼로 이동된 임포트)

**Interfaces:** 없음 — 동작 변경 없음(테스트 불요, trivial)

- [ ] **Step 1: 주석 추가** — `# av와 동일한 지연 임포트 — numpy 로딩 비용을 엔진 미사용 경로가 부담하지 않는다`

- [ ] **Step 2: 검증** — `pytest tests/ -q` 전부 PASS (동작 무변경 확인)

- [ ] **Step 3: 커밋** — `git commit -m "docs: note lazy numpy import intent"`

### Task 4: 테마 레이어 일시 TclError 1회 재시도 (플레이크 흡수)

**Files:**
- Modify: `ui_theme.py` (`_style_for`의 `ttkb.Style()` 생성을 try/except로 1회 재시도)
- Test: `tests/test_ui_theme.py` (추가)

**Interfaces:** `_style_for(root)` 시그니처·반환 무변경. 재시도 대상은 Style 생성 시 TclError뿐(등록·theme_use는 제외 — 정적 결함은 재시도로 안 낫는다)

- [ ] **Step 1: 실패 테스트** — tests/test_ui_theme.py에 추가

```python
def test_style_creation_retries_transient_tk_error(monkeypatch):
    """환경 결함 수습 — Style 생성이 일시 TclError(백신 등의 파일 미판돈)면 1회 재시도한다."""
    import tkinter as tk

    import ttkbootstrap as ttkb

    calls = {"n": 0}

    class FlakyStyle:
        @classmethod
        def get_instance(cls):
            return None

        def __init__(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise tk.TclError('couldn\'t read file ".../ttk/menubutton.tcl": no such file or directory')

        def theme_names(self):
            return {ui_theme.THEME_DARK, ui_theme.THEME_LIGHT}  # 등록 생략 경로

    monkeypatch.setattr(ttkb, "Style", FlakyStyle)
    root = tk.Tk()
    root.withdraw()
    try:
        style = ui_theme._style_for(root)
        assert isinstance(style, FlakyStyle) and calls["n"] == 2  # 1회 실패 후 재시도 성공
    finally:
        root.destroy()
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_ui_theme.py::test_style_creation_retries_transient_tk_error -v` → FAIL (TclError 전파 — 재시도 없음)

- [ ] **Step 3: 구현** — `_style_for`에서 `style = ttkb.Style()`를 try/except tk.TclError로 감싸 1회 재시도(주석: 2026-11-19 실증 환경 결함 — Tk 라이브러리 파일 일시 미판돈)

- [ ] **Step 4: GREEN 확인** — 동일 명령 + `pytest tests/test_ui_theme.py -q` PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: retry transient tcl error once when creating ttk style"`

### Task 5: 게이트 + 재빌드 + 스모크 + 사용자 안내

- [ ] **Step 1:** `pytest tests/ -q` 전부 PASS(플레이크 시 재실행 기준)
- [ ] **Step 2:** `.\build.ps1` BUILD OK
- [ ] **Step 3:** 기동 스모크(10초 생존 후 종료)
- [ ] **Step 4:** `logs\work.log` 7필드 기록 + 최종 보고에 사용자 측 근본 제거 명령 안내:
  `Add-MpPreference -ExclusionPath 'C:\Users\User\AppData\Roaming\uv\python'` (관리자 권한 — 백신 실시간 검사 제외)
