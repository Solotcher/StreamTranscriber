# 드래그 앤 드랍 드롭 무반응 수정 구현 계획 (dnd_bind 전환)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** exe에서 드롭이 무반응이던 결함을 고쳐, 창으로 mp4/폴더를 드롭하면 실제로 추가되게 한다.

**Architecture:** tkdnd는 `<<Drop>>`를 `event generate` 하지 않고 바인딩 스크립트를 `%` 치환 후 평가한다. 따라서 표준 tkinter `bind` 대신 tkinterdnd2 전용 `dnd_bind`를 쓰고, 등록 직후 바인딩 스크립트 형태를 자가검증해 조용한 실패를 음성 실패로 바꾼다. 추가로 Tkinter 콜백 예외를 app.log에 기록해 windowed exe의 stderr 부재를 우회한다.

**Tech Stack:** Python 3.12 / tkinter / tkinterdnd2 0.7.0 (핀 유지) / pytest / PyInstaller 6.x

**Spec:** `docs/superpowers/specs/2026-11-08-dnd-drop-bind-fix-design.md`

## Global Constraints

- tkinterdnd2 **0.7.0 핀 유지** (requirements.txt · requirements-lock.txt 변경 없음)
- 드롭 등록 범위는 **창 전체(root 등록) 유지** — `generic::FindWindowWithCommonTypes`가 자식 위젯에서 root를 찾아준다
- 기존 계약 **무손대**: `plan_drop` 분류 · `_add_files` 추가 경로 · "변환 중 드롭 거부" worker 가드
- GUI 문구·로그는 **한국어**, 로그 파일은 `~/.cache/stream-transcriber/app.log` (`append_app_log` 경유)
- 기존 테스트 **94개 전부 유지 통과**
- 표준 `bind`로 **폴백 금지** — 그 동작이 이번 결함의 원인이다(스펙 §빌더에게 남긴 것)

## Review Focus

1. **공백·한글·이모지 경로** — tkdnd는 `{...}` 브레이스 Tcl 리스트로 넘긴다 → `tk.splitlist`만 해석해야 1개 경로로 분리된다 → Task 3 테스트
2. **windowed exe의 콜백 예외 무음** — stderr가 없어 "Exception in Tkinter callback"이 보이지 않는다 → app.log 기록 필수 → Task 2 테스트
3. **dnd_bind 부재/변형 환경** — 표준 bind로 폴백하면 동일 결함 재발 → 등록 실패 로그 후 드래그만 비활성 → Task 1 테스트
4. **변환 실행 중 드롭** — 버튼 비활성 계약과 동일하게 거부 (기존 `test_on_drop_ignored_while_batch_running` 유지)
5. **비mp4 혼합 드롭** — mp4만 추가, 나머지는 제외 로그 (기존 `test_on_drop_reports_excluded_count` 유지)

---

### Task 1: `dnd_bind` 전환 + action 반환 + 등록 자가검증

**Files:**
- Modify: `gui_app.py:68-75` (`register_drop_target`)
- Modify: `tests/test_drop_root.py` (FakeTk 확장 + 테스트 갱신/추가)

**Interfaces:**
- Consumes: `append_app_log(message: str)` (gui_app 모듈 레벨 import), `tkinterdnd2.DND_FILES`
- Produces: `register_drop_target(root, handler) -> bool` — **True=등록 성공**, False=등록 실패(로그 남김·드래그 비활성). `handler(drop_data: str) -> None` 계약은 기존 그대로.

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_drop_root.py`의 FakeTk를 아래처럼 확장하고(표준 bind와 dnd_bind를 구분해 기록), 테스트 4종을 추가/갱신:

```python
class FakeTk:
    def __init__(self, bind_script=None):
        self.registered = []
        self.unregistered = []
        self.plain_bound = []
        self.dnd_bound = []
        self._dnd_enabled = True
        self._w = ".fake"
        self._bind_script = bind_script if bind_script is not None else (
            "cb %A %a %b %C %c {%CST} {%CTT} %D %e {%L} {%m} {%ST} %T {%t} {%TT} %W %X %Y"
        )
        self.tk = types.SimpleNamespace(call=self._tk_call)

    def _tk_call(self, *args):
        return self._bind_script

    def drop_target_register(self, *what):
        self.registered.append(what)

    def drop_target_unregister(self):
        self.unregistered.append(True)

    def bind(self, sequence, func):
        self.plain_bound.append((sequence, func))

    def dnd_bind(self, sequence, func):
        self.dnd_bound.append((sequence, func))
```

  - `test_register_drop_target_binds_drop_event`(갱신): `register_drop_target(...) is True` · `root.registered == [(DND_FILES,)]` · `len(root.dnd_bound) == 1` · `root.dnd_bound[0][0] == "<<Drop>>"` · **`root.plain_bound == []`**
  - `test_register_skipped_when_dnd_disabled`(갱신): 반환값 `False` · `root.dnd_bound == []` · `root.registered == []`
  - `test_dnd_callback_passes_data_and_returns_copy`: fake의 `dnd_bind`에 등록된 함수를 `event.data="{C:\\a b.mp4}"` 인 더미 이벤트 객체로 호출 → `("copy" 반환, handler에 원본 문자열 전달)`
  - `test_dnd_unavailable_message_distinguishes_failure`: `gui_app._dnd_unavailable_message(root)` — `_dnd_enabled=True`면 "실패" 포함, `False`면 "버튼" 포함 문구 반환
  - `test_register_fails_when_bind_script_is_plain_tkinter_form`: `bind_script='if {"[cb %# %b %f %h %k %s %t %w %x %y %A %E %K %N %W %T %X %Y %D]" == "break"} break'` → 반환 `False` · `root.unregistered` 비어있지 않음 · 로그에 "드래그 등록 실패" 포함
  - `test_register_fails_when_dnd_bind_missing`: fake에서 `dnd_bind` 속성 삭제 → 반환 `False` · 로그에 "드래그 등록 실패" 포함

  로그 캡처는 `monkeypatch.setattr(gui_app, "append_app_log", lambda m: logs.append(m))` 사용.

- [ ] **Step 2: 테스트 실행 → FAIL** — `.\.venv\Scripts\python.exe -m pytest tests/test_drop_root.py -q` → 기존 구현은 `bind` 사용 + 반환값 None → 전부 실패

- [ ] **Step 3: 구현** — `gui_app.py`의 `register_drop_target`을 아래 계약으로 교체:

```python
def register_drop_target(root, handler) -> bool:
    """창 전체에 파일 드롭을 등록한다 — 성공 여부를 반환(자가검증 실패 시 False).

    tkdnd는 <<Drop>> 를 event generate 하지 않고 bind 스크립트를 치환·평가한다.
    따라서 표준 tkinter bind 가 아니라 tkinterdnd2 의 dnd_bind 를 써야
    event.data 로 실제 드롭 데이터가 전달된다(표준 bind 는 콜백이 실행조차
    되지 않고 조용히 실패한다 — 스펙 §원인).
    """
    if not getattr(root, "_dnd_enabled", False):
        return False
    from tkinterdnd2 import DND_FILES

    dnd_bind = getattr(root, "dnd_bind", None)
    if dnd_bind is None:
        append_app_log("드래그 등록 실패 — tkinterdnd2 dnd_bind 없음 (표준 bind는 tkdnd와 호환되지 않음)")
        return False

    root.drop_target_register(DND_FILES)

    def _on_drop_event(event) -> str:
        handler(event.data)
        return "copy"  # tkdnd는 drop action 반환을 요구한다

    dnd_bind("<<Drop>>", _on_drop_event)

    script = root.tk.call("bind", root._w, "<<Drop>>")
    if "%e" not in script:
        root.drop_target_unregister()
        append_app_log("드래그 등록 실패 — 바인딩 스크립트에 tkdnd 치환 코드(%e)가 없음")
        return False
    return True
```

  판정 근거(코드 주석용): 표준 tkinter bind 스크립트는 Tk 전용 코드(`%# %f %h %k %s %w %E %K %N`)를 담고 tkdnd 치환 코드 `%e` 는 없다. `dnd_bind` 스크립트는 `%e` 를 포함한다.

  추가로 GUI 로그 배선 — `gui_app.py`에 순수 함수와 `TranscriberApp.__init__` 배선 추가:

```python
def _dnd_unavailable_message(root) -> str:
    """드롭 등록 실패 사유를 사용자 문구로 반환 — GUI 로그 표시용."""
    if getattr(root, "_dnd_enabled", False):
        return "드래그 추가 등록에 실패했습니다 — 로그(app.log)를 확인하세요"
    return "드래그 추가를 사용할 수 없습니다 — 📁 파일 추가 버튼을 사용하세요"
```

  ```python
  # TranscriberApp.__init__ (line 130 부근)
  if not register_drop_target(self.root, self._on_drop):
      self._log(_dnd_unavailable_message(self.root))
  ```
  (`self._build_widgets()` 가 먼저 실행되어 `self.log_text` 가 존재하므로 `_log` 호출 가능)

- [ ] **Step 4: 테스트 통과** — `pytest tests/test_drop_root.py -q` → PASS, `pytest tests/ -q` → 전부 통과

- [ ] **Step 5: 커밋** — `git add gui_app.py tests/test_drop_root.py` → `git commit -m "fix(dnd): use tkinterdnd2 dnd_bind so drop events reach the handler"`

---

### Task 2: Tkinter 콜백 예외를 app.log에 기록

**Files:**
- Modify: `gui_app.py` (`create_root` 근처에 함수 추가 + `create_root` 안에서 호출)
- Modify: `tests/test_drop_root.py`

**Interfaces:**
- Consumes: `append_app_log(message: str)`
- Produces: `install_callback_exception_logging(root) -> None` — root의 `report_callback_exception`을 app.log 기록형으로 교체

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_drop_root.py`에 추가:

```python
def test_callback_exception_is_written_to_app_log(monkeypatch):
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda m: logs.append(m))
    root = FakeTk()
    gui_app.install_callback_exception_logging(root)
    try:
        raise ValueError("boom")
    except ValueError as exc:
        root.report_callback_exception(type(exc), exc, exc.__traceback__)
    assert logs and "Tkinter 콜백 예외" in logs[0]
    assert "boom" in logs[0]
```

- [ ] **Step 2: 테스트 실행 → FAIL** — 함수 부재 → AttributeError

- [ ] **Step 3: 구현** — `gui_app.py`에 아래 함수를 추가하고, `create_root()`에서 **두 루트(tkinterdnd2 / tk.Tk 폴백) 모두** 생성 직후 호출:

```python
def install_callback_exception_logging(root) -> None:
    """Tkinter 콜백 예외를 app.log에 기록 — windowed exe는 stderr가 없어 조용히 사라진다."""

    def _report_callback_exception(exc, val, tb) -> None:
        import traceback

        detail = "".join(traceback.format_exception(exc, val, tb)).strip()
        append_app_log(f"Tkinter 콜백 예외: {type(val).__name__}: {val}\n{detail}")

    root.report_callback_exception = _report_callback_exception
```

  (CPython 3.12 tkinter는 콜백 예외를 `root.report_callback_exception(exc, val, tb)` 3인자로 호출한다 — 소스 확인 완료.)

- [ ] **Step 4: 테스트 통과** — `pytest tests/test_drop_root.py -q` → PASS, `pytest tests/ -q` → 전부 통과

- [ ] **Step 5: 커밋** — `git add gui_app.py tests/test_drop_root.py` → `git commit -m "fix(dnd): persist Tkinter callback exceptions to app.log"`

---

### Task 3: tkdnd 드롭 디스패치 회귀 테스트 (실제 Tk)

**Files:**
- Create: `tests/test_dnd_dispatch.py`

**Interfaces:**
- Consumes: `tkinterdnd2.TkinterDnD.Tk()`, `root.dnd_bind`, `root.tk.splitlist`
- Produces: 회귀 가드 — tkdnd 실제 디스패치 경로(string map + eval)로 드롭 데이터가 콜백에 도달함을 검증

- [ ] **Step 1: 실패 테스트 작성** — 신규 `tests/test_dnd_dispatch.py`:

```python
"""tkdnd 드롭 디스패치 회귀 테스트 — 실제 Tk 루트에서 tkdnd 호출 경로를 재현한다.

tkdnd_generic.tcl:402-420 의 실제 경로(string map → uplevel #0 → eval)를 그대로 재현해,
dnd_bind 등록 시 드롭 데이터가 콜백에 도달하는지(그리고 표준 bind로는 도달하지 않는지)를 핀다.
"""

import types

import pytest


def _make_root():
    try:
        from tkinterdnd2 import TkinterDnD

        return TkinterDnD.Tk()
    except Exception as exc:  # noqa: BLE001 — 헤드리스 환경은 skip
        pytest.skip(f"Tk 루트 생성 불가: {exc}")


def _dispatch(root, data: str) -> None:
    """tkdnd 의 drop 스크립트 치환·평가 경로를 재현."""
    cmd = root.tk.call("bind", root._w, "<<Drop>>")
    pairs = [
        "%W", root._w,
        "%X", "100", "%Y", "200", "%x", "10", "%y", "20",
        "%CST", "{DND_Files}", "%CTT", "{DND_Files}", "%CPT", "{DND_Files}",
        "%ST", "{DND_Files}", "%TT", "{DND_Files}",
        "%A", "copy", "%a", "{copy}",
        "%b", "0", "%m", "{}",
        "%D", root.tk.call("list", data),
        "%e", "<<Drop>>",
        "%L", "{DND_Files}",
        "%%", "%",
        "%t", "{DND_Files}", "%T", "DND_Files",
        "%c", "{}", "%C", "{}",
    ]
    root.tk.call("eval", root.tk.call("string", "map", pairs, cmd))


def test_dnd_bind_receives_drop_data_with_spaces():
    root = _make_root()
    try:
        received = []
        root.dnd_bind("<<Drop>>", lambda event: received.append(event.data) or "copy")
        path = r"{C:\temp\공백 포함 clip.mp4}"
        _dispatch(root, path)
        assert len(received) == 1
        assert root.tk.splitlist(received[0]) == (r"C:\temp\공백 포함 clip.mp4",)
    finally:
        root.destroy()
```

- [ ] **Step 2: 테스트 실행 → PASS 예상 + 회귀 검증** — `.\.venv\Scripts\python.exe -m pytest tests/test_dnd_dispatch.py -q` → PASS.
  그다음 **회귀 Proof**: Task 1의 `dnd_bind` 호출을 표준 `bind`로 임시로 바꾸고(테스트 파일은 건드리지 말고 `gui_app.py`만 임시 수정) 같은 테스트가 **FAIL** 하는지 확인한 뒤 원복한다 → 표준 bind로는 데이터가 도달하지 않음을 확인. 원복 후 다시 PASS.

- [ ] **Step 3: 전체 스위트** — `pytest tests/ -q` → 전부 통과

- [ ] **Step 4: 커밋** — `git add tests/test_dnd_dispatch.py` → `git commit -m "test(dnd): pin tkdnd drop dispatch path with real Tk root"`

---

### Task 4: exe 재빌드 + 최종 검증 + 수용 테스트

**Files:**
- Modify: `requirements-lock.txt` (변경 없음 — 확인만)
- Verify: `dist/StreamTranscriber.exe`

**Interfaces:**
- Consumes: Task 1~3 전부
- Produces: 드롭 수정본 exe

- [ ] **Step 1: exe 재빌드** — `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` → `BUILD OK`
- [ ] **Step 2: 아카이브 검증** — `CArchiveReader`로 `tkdnd` + `win-x64` 항목 수 확인(기대: tkdnd 113 / win-x64 20)
- [ ] **Step 3: 최종 스위트 + 상태 확인** — `pytest tests/ -q` → 전부 통과, `git status --short` → 클린
- [ ] **Step 4: 로그 기록** — `C:\Users\User\.gemini\rules_mcp_logging.md`에 Work Summary / Files Modified / Root Cause / Resolution / Verification / Follow-ups 형식으로 한글 기록
- [ ] **Step 5: 사용자 수용 테스트 안내** — exe 실행 후 실제 드래그: ① mp4 파일 ② 폴더 ③ 공백/이모지 경로 ④ 비mp4 혼합 ⑤ exe 기동 직후 app.log에 "드래그 등록 실패"가 없는지 확인
