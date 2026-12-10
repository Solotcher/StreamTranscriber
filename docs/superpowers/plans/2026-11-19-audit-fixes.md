# 감사 후속 수정(코드 4건 + UI 5건) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 2026-11-19 ponytail-audit의 코드 개선 4건(threading 임포트·폴링 체인·WAV 스트리밍·죽은 임포트), 2026-11-16 unslop 감사의 UI 수정 5건(다크 위젯 토큰·이모지 제거·4px 그리드·도크 라벨·다크 타이틀바), 그리고 사용자 버그 보고 1건(초반 공백 긴 영상의 검증 오타견 FAIL — 선두 무음 실측으로 해소)을 TDD로 해소한다.

**Architecture:** 기존 구조 무변경 — transcriber_core(순수 로직), whisper_cpp_engine(GPU 엔진), gui_app(UI), ui_theme(토큰·스타일) 4파일 안에서 각 결함의 원인 지점만 최소 수정. UI 위젯 토큰 재적용은 ui_theme에 함수 1개 추가 후 기존 적용 경로(ensure_studio_style/toggle_studio_theme)에만 연결한다.

**Tech Stack:** Python 3.12 (.venv), tkinter/ttkbootstrap 2.2.7, PyAV, pytest 142 기반 스위트

**Spec:** `logs\work.log` — [2026-11-19] 감사 Follow-ups 4건 + [2026-11-16] unslop 감사 Follow-ups(사용자 승인 완료: 통합 범위 확정 2026-11-19). 사용자 승인 대기였던 UI 파트는 통합 계획 선택으로 승인됨.

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- 각 태스크 TDD: RED 실측 → 최소 구현 → GREEN 실측 → 커밋
- 게이트: `.venv\Scripts\python.exe -m pytest tests/ -q` 전부 통과 (현재 142 기준)
- 함수 25줄 이내 유지, 신규 의존성 추가 금지, 색상은 `ui_theme.STUDIO_TOKENS` 토큰만 사용
- 간격은 4px 그리드(4/8/12/16/20/24)만 사용
- UI 스타일 작업 후 최종 태스크에서 exe 재빌드 + 기동 스모크 (`.\build.ps1`)

## Review Focus

- **진행 중 이벤트 처리 예외 → UI 폴링 영구 사멸**: 폴링 체인은 어떤 `_handle_event` 예외 후에도 재스케줄되어야 한다 → Task 2가 핀
- **6시간 오디오 전체 RAM 축적(~660MB)**: WAV 기록은 디코딩과 동시에 스트리밍되어야 한다 → Task 3가 핀(기록 시작 순서)
- **디코드 실패 시 부분 WAV 잔존**: `transcribe_video_gpu`의 `finally: shutil.rmtree(work_dir)`가 정리한다 → Task 3 회귀 확인
- **테마 전환 후 위젯 토큰 미재적용(다크 Treeview 흰 본문·기본 Progressbar)**: 토글 양방향에서 Treeview/Heading/Progressbar가 토큰을 따라간다 → Task 5가 핀
- **버튼 라벨 변경이 상태 갱신 경로(gui_app.py:822 configure)와 어긋남**: 시작 버튼 텍스트는 두 지점이 동일하게 유지된다 → Task 6의 원문 이모지 스캔이 핀
- **초반 무음이 긴 영상의 검증 오타견(사용자 버그, 2026-11-19 실증)**: 첫 발화가 60초 뒤여도 완성본은 OK여야 한다 — 시작 기준은 "첫 발화+60초"이며 lead-in이 실측으로 보정된다 → Task 8이 핀

---

### Task 1: `transcriber_core.py` `import threading` 추가 (Must)

**Files:**
- Modify: `transcriber_core.py:9-17` (import 블록)
- Test: `tests/test_core_engine.py` (파일 말미에 추가)

**Interfaces:**
- Produces: `typing.get_type_hints()`가 `_write_segments`·`transcribe_video` 시그니처를 NameError 없이 해석

- [ ] **Step 1: 실패 테스트 작성**

```python
import typing
import transcriber_core


def test_type_hints_resolve_without_nameerror():
    """감사 Must — future annotations로 잠복한 threading 미임포트를 핀다."""
    typing.get_type_hints(transcriber_core._write_segments)
    typing.get_type_hints(transcriber_core.transcribe_video)
```

- [ ] **Step 2: RED 확인** — `.venv\Scripts\python.exe -m pytest tests/test_core_engine.py::test_type_hints_resolve_without_nameerror -v` → FAIL (NameError: name 'threading' is not defined)

- [ ] **Step 3: 구현** — `transcriber_core.py` import 블록(L9-17)에 `import threading` 추가(알파벳순 위치: os와 re 사이 아닌 표준 그룹에 맞춤)

- [ ] **Step 4: GREEN 확인** — 동일 명령 → PASS

- [ ] **Step 5: 커밋** — `git add transcriber_core.py tests/test_core_engine.py` → `git commit -m "fix: import threading for type-hint resolution"`

### Task 2: `_poll_ui_queue` 예외 후 재스케줄 보장 (Should)

**Files:**
- Modify: `gui_app.py:774-780`
- Test: `tests/test_ui_layout.py` (파일 말미에 추가)

**Interfaces:**
- Consumes: `gui_app.POLL_MS`, `TranscriberApp._poll_ui_queue`(미바운드 호출 — 기존 FakeApp 패턴)

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_poll_ui_queue_reschedules_after_handler_error():
    """감사 Should — _handle_event 예외 후에도 after 체인이 살아 있어야 한다."""
    import queue as q

    class FakeRoot:
        def __init__(self):
            self.after_calls = []
        def after(self, ms, fn):
            self.after_calls.append((ms, fn))

    class FakeApp:
        root = FakeRoot()
        ui_queue = q.Queue()
        _handle_event = staticmethod(lambda event: (_ for _ in ()).throw(RuntimeError("붕괴")))

    app = FakeApp()
    app.ui_queue.put(("status", 0, "t"))
    app._poll_ui_queue = gui_app.TranscriberApp._poll_ui_queue.__get__(app)
    try:
        app._poll_ui_queue()
        raised = False
    except RuntimeError:
        raised = True
    assert raised  # 예외는 전파되되(기존 계약)
    assert app.root.after_calls and app.root.after_calls[0][0] == gui_app.POLL_MS  # 재스케줄은 보장
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_ui_layout.py::test_poll_ui_queue_reschedules_after_handler_error -v` → FAIL (after_calls 비어 있음)

- [ ] **Step 3: 구현** — `gui_app.py:780`의 `self.root.after(POLL_MS, self._poll_ui_queue)`를 try 블록에 `finally:` 로 이동

- [ ] **Step 4: GREEN 확인** — 동일 명령 → PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: keep ui polling chain alive on handler errors"`

### Task 3: `extract_audio_to_wav` 스트리밍 기록 전환 (Should)

**Files:**
- Modify: `whisper_cpp_engine.py:438-470`
- Test: `tests/test_gpu_wav.py` (파일 말미에 추가. 기존 2개 계약 테스트는 그대로 GREEN 유지 = 출력 동일성 핀)

**Interfaces:**
- Produces: 시그니처·반환값(오디오 길이 초)·WAV 포맷(16kHz/모노/s16) 무변경 — 호출부 `whisper_cpp_engine.py:369` 무손대

- [ ] **Step 1: 실패 테스트 작성** — 기록(wave.open)이 디코딩 완료 전에 시작되는지 순서로 핀다

```python
def test_opens_wav_before_decode_finished(monkeypatch, tmp_path):
    """감사 Should — chunks 전체 축적(~660MB) 대신 스트리밍 기록을 핀다."""
    import types
    import wave as wave_mod
    import numpy as np
    import whisper_cpp_engine as wce

    events = []
    real_open = wave_mod.open

    def spy_open(*a, **k):
        events.append("wav-open")
        return real_open(*a, **k)

    monkeypatch.setattr(wce.wave, "open", spy_open)

    class FakeResampled:
        def to_ndarray(self):
            return np.zeros((1, 160), dtype=np.int16)

    fake_av = types.SimpleNamespace()
    fake_av.AudioResampler = lambda **k: types.SimpleNamespace(
        resample=lambda frame: (events.append("decode"), [FakeResampled()])[1]
    )

    class FakeStream:  # demux가 1회 프레임을 내고 종료
        pass

    fake_av.open = lambda path: types.SimpleNamespace(
        streams=types.SimpleNamespace(audio=[FakeStream()]),
        demux=lambda s: iter([types.SimpleNamespace(
            decode=lambda: iter([object()]))]),
        close=lambda: None,
    )
    monkeypatch.setattr(wce, "av", fake_av, raising=False)

    out = tmp_path / "out.wav"
    extract_audio_to_wav(tmp_path / "in.wav", out)
    assert events == ["wav-open", "decode"]  # 열기가 디코딩보다 먼저 = 스트리밍
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_gpu_wav.py::test_opens_wav_before_decode_finished -v` → FAIL (`["decode", "wav-open"]` — 현재는 전부 디코딩 후 기록)

- [ ] **Step 3: 구현** — `whisper_cpp_engine.py:438-470`: `wave.open(str(out_wav), "wb")` 블록을 demux 루프 바깥·먼저 열고, 각 resampled 청크를 루프 안에서 `wf.writeframes(data)` 즉시 기록. `chunks` 리스트 삭제, `total_samples` 누적은 유지, `duration_sec`는 with 블록 뒤 계산. 예외 시 부분 WAV는 호출부 `finally: shutil.rmtree(work_dir)`가 정리함(회귀 확인: `whisper_cpp_engine.py:417-418`)

- [ ] **Step 4: GREEN 확인** — 신규 테스트 + `pytest tests/test_gpu_wav.py tests/test_gpu_transcribe.py -v` 전부 PASS(출력 동일성)

- [ ] **Step 5: 커밋** — `git commit -m "perf: stream wav frames instead of accumulating in ram"`

### Task 4: `PLAN_TRANSCRIBE` 죽은 임포트 삭제 (Nice)

**Files:**
- Modify: `gui_app.py:24` (import 블록 내 1줄)

**Interfaces:** 없음 — transcriber_core의 `PLAN_TRANSCRIBE` 정의 자체는 유지(공용 계약 상수)

- [ ] **Step 1: 삭제** — `from transcriber_core import (...)`에서 `PLAN_TRANSCRIBE,` 1줄 제거

- [ ] **Step 2: 검증** — `Select-String -Path gui_app.py -Pattern "PLAN_TRANSCRIBE"` → 매치 0건. `.venv\Scripts\python.exe -m pytest tests/ -q` → 전부 PASS

- [ ] **Step 3: 커밋** — `git commit -m "chore: drop dead PLAN_TRANSCRIBE import"`

### Task 5: 다크 Treeview·Heading·Progressbar 토큰 적용 (unslop ①, 결함급)

**Files:**
- Modify: `ui_theme.py` (`ensure_studio_style`/`toggle_studio_theme` 인근), `gui_app.py` — 적용 경로 호출 1~2줄
- Test: `tests/test_ui_theme.py` (파일 말미에 추가)

**Interfaces:**
- Produces: `ui_theme.apply_widget_tokens(root) -> None` — 현재 테마 토큰으로 `ttk::style configure`에 Treeview(fieldbackground/foreground/background), Heading, Horizontal.TProgressbar(troughcolor/background/bordercolor)를 설정. `ensure_studio_style()`와 `toggle_studio_theme()` 말미에서 호출

- [ ] **Step 1: 실패 테스트 작성** — 기존 `test_log_text_uses_theme_tokens`(tests/test_ui_layout.py:130)의 실루트 패턴 재사용

```python
def test_widget_styles_follow_current_theme():
    """감사 결함급 — 다크에서 Treeview 본문이 흰색·Progressbar 기본 스타일인 것을 핀다."""
    import gui_app
    root = gui_app.create_root(prefer_dnd=False)
    root.withdraw()
    try:
        dark = ui_theme.STUDIO_TOKENS["dark"]
        light = ui_theme.STUDIO_TOKENS["light"]
        fb = root.tk.call("ttk::style", "configure", "Treeview", "-fieldbackground")
        assert fb == dark["surface"]
        bar = root.tk.call("ttk::style", "configure", "Horizontal.TProgressbar", "-background")
        assert bar == dark["primary"]
        gui_app.TranscriberApp(root)._on_toggle_theme()
        fb2 = root.tk.call("ttk::style", "configure", "Treeview", "-fieldbackground")
        assert fb2 == light["surface"]  # 토글 후에도 토큰 추종
    finally:
        root.destroy()
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_ui_theme.py::test_widget_styles_follow_current_theme -v` → FAIL (fieldbackground가 dark surface 아님)

- [ ] **Step 3: 구현** — `ui_theme.py`에 `apply_widget_tokens(root)` 추가: `current_tokens(root)`로 토큰 조회 후 `root.tk.call("ttk::style", "configure", ...)` 3위젯 설정(25줄 이내). `ensure_studio_style`와 `toggle_studio_theme` 말미에 호출 1줄씩

- [ ] **Step 4: GREEN 확인** — 동일 명령 + `pytest tests/test_ui_layout.py -q` PASS(기존 토글·태그 테스트 회귀 없음)

- [ ] **Step 5: 커밋** — `git commit -m "fix: derive treeview/heading/progressbar tokens from current theme"`

### Task 6: 이모지 제거 + 도크 라벨 중복 정리 (unslop ②④)

**Files:**
- Modify: `gui_app.py:153-154, 248, 250, 252, 254, 309, 822, 806`
- Test: `tests/test_ui_layout.py` (파일 말미에 추가)

**Interfaces:**
- Consumes: `TranscriberApp._set_progress`(gui_app.py:799) — 기존 시그니처 유지

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_no_emoji_in_labels_and_logs():
    """unslop — 위젯 라벨·로그 문자열에서 이모지 장식을 금지한다."""
    from pathlib import Path
    src = Path(gui_app.__file__).read_text(encoding="utf-8")
    for ch in ("📁", "📂", "📝", "🗂", "▶"):
        assert ch not in src


def test_dock_label_deduplicates_matching_percents():
    """unslop — 현재 진행률이 전체와 같으면 '전체 N%' 하나만 표시한다."""
    import types

    def make_app(overall):
        seen = {}
        app = types.SimpleNamespace(
            overall_bar={"value": overall},
            dock_label=types.SimpleNamespace(configure=lambda **kw: seen.update(kw)),
            rows=[types.SimpleNamespace()],
            tree=types.SimpleNamespace(set=lambda *a: None),
        )
        return app, seen

    app, seen = make_app(62.0)
    gui_app.TranscriberApp._set_progress(app, 0, 62.0, 100.0, 10.0)
    assert seen["text"] == "전체 62%"  # 중복 제거
    app, seen = make_app(40.0)
    gui_app.TranscriberApp._set_progress(app, 0, 62.0, 100.0, 10.0)
    assert seen["text"].startswith("전체 40%") and "현재" in seen["text"]  # 상이하면 둘 다
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_ui_layout.py -k "no_emoji or dock_label" -v` → 2건 FAIL

- [ ] **Step 3: 구현** — ① 버튼 라벨 6곳(L248·250·252·254·309·822): 기존 문자열에서 이모지와 뒤 공백만 제거(나머지 텍스트 보존 — L309/L822 두 지점 동일 유지) ② 로그 문자열 2곳(L153-154): 이모지+공백 제거 ③ `_set_progress`(L806): 현재 진행률 반올림값이 전체와 같으면 `f"전체 {overall:.0f}%"`, 다르면 기존 `f"전체 {overall:.0f}% · 현재 {text}"`

- [ ] **Step 4: GREEN 확인** — 동일 명령 + `pytest tests/ -q` 전부 PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: remove emoji labels and dedupe dock percent"`

### Task 7: 간격 4px 그리드 정리 (unslop ③)

**Files:**
- Modify: `gui_app.py` — padx/pady/padding 값 일괄 (감사 실측: 6·14·18·10 등)

**Interfaces:** 없음 — 위젯 배치 구조 무변경, 수치만 4px 그리드로

- [ ] **Step 1: 값 치환** — gui_app.py의 모든 `padx/pady/padding` 리터럴을 4px 그리드 값(4/8/12/16/20/24)으로 치환. 계층 유지: 기존 6→8, 10→8 또는 12, 14→16, 18→16 또는 20(시각 위계 보존 기준으로 각각 결정)

- [ ] **Step 2: 검증** — `Select-String -Path gui_app.py -Pattern "pad[xy]=\(?[^0]*(6|10|14|18)\b|padding=\(?[^0]*(6|10|14|18)\b"` → 잔존 0건(예외: 텍스트 1px 경계 등 비여백 수치는 대상外). `.venv\Scripts\python.exe -m pytest tests/ -q` 전부 PASS(레이아웃 핀 테스트는 좌표가 아닌 구조를 핀다)

- [ ] **Step 3: 커밋** — `git commit -m "fix: normalize ui spacing to 4px grid"`

### Task 8: 초반 무음(lead-in) 실측 → 시작 검증 오타견 해소 (사용자 버그)

**Files:**
- Modify: `transcriber_core.py:289·296-316`(`_stamp_issues`·`verify_transcript`), `transcriber_core.py` `TranscribeOutcome`(필드 1개), `whisper_cpp_engine.py:438-470`(추출 함수 — Task 3의 스트리밍 루프), `whisper_cpp_engine.py:369`(호출부), `gui_app.py` `_finish_row`(verify 호출 1줄)
- Test: `tests/test_core_verify.py`, `tests/test_gpu_wav.py`, `tests/test_ui_layout.py`

**Interfaces:**
- Consumes: Task 3의 스트리밍 WAV 루프(청크별 s16 numpy 배열 접점)
- Produces: `verify_transcript(txt, video_stem, duration_sec, lead_in_sec=0.0) -> VerifyResult`(기존 3인자 호출은 전부 호환), `extract_audio_to_wav(video, out_wav) -> tuple[float, float]`(duration_sec, lead_in_sec), `TranscribeOutcome.lead_in_sec: float = 0.0`. CPU 경로(faster-whisper)는 wav 단계가 없어 0.0 유지 — 시작 검증은 기존 동작(주석 명시)

- [ ] **Step 1: 실패 테스트 작성 (core)** — tests/test_core_verify.py 말미에 추가

```python
def test_start_check_relative_to_leading_silence(tmp_path):
    """사용자 버그 — 초반 무음이 길면 시작 기준도 그만큼 뒤로 밀린다."""
    lines = ["# 대화 스크립트", "# 원본: v.mp4 — large-v3 (고품질)", "",
             format_segment(150, "첫 대사"), format_segment(590, "끝 대사"), "",
             build_footer(2, 1.0)]
    txt = tmp_path / "v.txt"
    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok = verify_transcript(txt, "v", 600.0, lead_in_sec=150.0)
    assert ok.ok  # 첫 발화 150초 + 여유 60초 안
    late = verify_transcript(txt, "v", 600.0, lead_in_sec=100.0)
    assert not late.ok and any("시작" in i for i in late.issues)  # 150 ≥ 100+60 → 실제 지연은 여전 검출
```

(파일 상단에 `format_segment, build_footer` 임포트가 없으면 추가. 기존 "시작 60초" 테스트는 lead_in 기본 0.0으로 그대로 GREEN 유지 = 하위 호환 핀)

- [ ] **Step 2: RED 확인** — `.venv\Scripts\python.exe -m pytest tests/test_core_verify.py -v` → 신규 테스트 FAIL(TypeError: unexpected keyword argument)

- [ ] **Step 3: GREEN (core)** — `verify_transcript`에 `lead_in_sec: float = 0.0` 파라미터 추가 → `_stamp_issues(stamps, duration_sec, lead_in_sec)` 전달 → 시작 검사를 `if _stamp_seconds(stamps[0]) >= 60 + lead_in_sec:` 로 변경

- [ ] **Step 4: 실패 테스트 작성 (gpu wav)** — tests/test_gpu_wav.py 말미에 추가 + 기존 2개 테스트는 튜플 언팩으로 갱신

```python
def test_measures_leading_silence(tmp_path):
    """사용자 버그 — 2초 무음 뒤 신호가 오면 lead_in ≈ 2.0초."""
    src = tmp_path / "src.wav"
    with wave.open(str(src), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * (44100 * 2))  # 2초 디지털 무음
        wf.writeframes(b"\x00\x40" * 44100)        # 1초 신호 (진폭 16384 > 임계값 300)
    duration, lead_in = extract_audio_to_wav(src, tmp_path / "out.wav")
    assert abs(duration - 3.0) < 0.05
    assert abs(lead_in - 2.0) < 0.2
```

기존 2개 테스트: `duration = extract_audio_to_wav(...)` → `duration, _lead = extract_audio_to_wav(...)`

- [ ] **Step 5: RED 확인** — `pytest tests/test_gpu_wav.py -v` → 신규 FAIL(언팩 오류)

- [ ] **Step 6: GREEN (gpu)** — ① `whisper_cpp_engine.py` 상단에 상수 `_SILENCE_AMPLITUDE = 300` (s16 ≈ -40.8dBFS — 룸 노이즈 이하 무음 판정) ② Task 3의 스트리밍 루프에서 청크별로 미발견 시 `np.flatnonzero(np.abs(arr.reshape(-1)) > _SILENCE_AMPLITUDE)` 첫 인덱스로 lead_in 샘플 확정(발견 후 스킵, 전체 무음이면 lead_in=duration) ③ 반환을 `(total_samples / _WAV_TARGET_RATE, lead_in_sec)` 튜플로 ④ 호출부 L369 언팩 ⑤ `TranscribeOutcome`에 `lead_in_sec: float = 0.0` 필드 추가(CPU 경로는 기본값 — 주석에 사유) ⑥ GPU outcome 생성에 lead_in 전달 ⑦ `gui_app._finish_row`의 `verify_transcript(...)` 호출에 `outcome.lead_in_sec` 전달

- [ ] **Step 7: GREEN 확인** — `pytest tests/test_gpu_wav.py tests/test_core_verify.py tests/test_ui_layout.py -v` 전부 PASS. 참고(계약): 기존 완성본 재스캔 경로(gui_app.py:438-444)는 lead_in을 알 수 없어 0.0으로 검사 — 공백 긴 기존 파일은 재스캔 FAIL → 자동 재전사 1회 후 OK로 자가 치유된다(의도된 회복 경로)

- [ ] **Step 8: 커밋** — `git commit -m "fix: verify transcript start relative to measured leading silence"`

### Task 9: exe 재빌드 + 기동 스모크 (최종 게이트)

**Files:**
- 검증 전용 — 파일 변경 없음

- [ ] **Step 1: 전체 게이트** — `.venv\Scripts\python.exe -m pytest tests/ -q` → 전부 PASS(142+신규)
- [ ] **Step 2: 재빌드** — `.\build.ps1` → BUILD OK 확인
- [ ] **Step 3: 스모크** — dist exe 기동 → 다크 스튜디오 UI에서 Treeview 본문·Progressbar·버튼 라벨 육안 확인 후 종료
- [ ] **Step 4: 로그 기록** — `logs\work.log` 최상단에 7필드 항목 추가

### Task 10 (선택 — 별도 승인): 다크 타이틀바 DWM 적용 (unslop ⑤)

11-16 감사에서 (선택)로 분류된 항목. **기본 보류** — Task 8 완료 후 사용자가 원할 때만 수행.

**Files:**
- Modify: `gui_app.py` `create_root`(테마 적용 직후 5줄 이내), `ui_theme.py`에 헬퍼 1개
- 접근: `ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, byref(c_int(1)), 4)` — hwnd는 `GetParent(root.winfo_id())`, 전부 try/except로 가드(비 Windows·실패 무시)
- 검증: 단위 테스트 불가(시각 요소) — exe 스모크에서 육안 확인. 실패 시 조용히 건너뜀이 계약
