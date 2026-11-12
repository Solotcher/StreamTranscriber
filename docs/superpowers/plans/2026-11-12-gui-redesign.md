# GUI 리디자인(안3 · 스튜디오) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stream Transcriber GUI를 안3 "스튜디오" 레이아웃(상태 카드 3개·2행 툴바·큐·도크·접이식 로그)으로 재구성하고, ttkbootstrap 커스텀 테마로 라이트(latte)/다크(mocha) 전환을 제공한다.

**Architecture:** 순수 토큰·판정 모듈(`ui_theme.py`)과 UI 배선(`gui_app.py`)을 분리한다. 루트는 ttk.App 기반으로 교체하되 tkinterdnd2 DnD 믹스인을 유지하고, `TranscriberApp`은 임의 루트 클래스와 호환된다(테스트가 실제 `TkinterDnD.Tk()`로 앱을 기동함). 워커 스레드→큐→after 폴링 규칙은 무손대다.

**Tech Stack:** Python 3.12 · tkinter + ttkbootstrap 2.2.7 · tkinterdnd2 0.7.0 · PyInstaller

**Spec:** `docs/superpowers/specs/2026-11-12-gui-redesign-design.md` (이 계획은 스펙 §2·§5·§7·§8을 논거로 사용한다 — 스펙도 함께 읽을 것)

## Global Constraints

- ttkbootstrap==2.2.7 (신규), tkinterdnd2==0.7.0, faster-whisper==1.2.1, av==15.1.0 — 핀 유지
- 색상 hex 하드코딩 금지 — 반드시 `ui_theme.STUDIO_TOKENS` 경유 (스펙 §7 표의 값 그대로)
- 기존 테스트 전부 통과 유지(현재 127개) — 커버리지 축소 금지
- 워커 스레드→위젯 직접 접근 금지 (queue→after 폴링 유지)
- DnD 계약 유지: `dnd_bind`·자가검증(%e 표식)·`report_callback_exception` 로깅·실행 중 드롭 거부
- PyInstaller onefile+windowed, tkdnd 번들(`--collect-all tkinterdnd2`) 유지
- 마이크로 카피 verbatim: 힌트 `드래그 앤 드롭 지원 · 모델 캐시: large-v3 · small` / 로그 접힘 `로그: <마지막 줄> (펼치기 ▾)` / 카드 라벨 `대기`·`변환중`·`완료 · OK` / 테마 버튼 `테마 ▾`
- 창 크기: `geometry("900x640")`, `minsize(800, 560)` — 기존 840x580 대체
- 큐 Treeview 컬럼 3개: `("name", "status", "progress")` — 길이 컬럼 제거(스펙 §2 확정)
- [전체 삭제]는 큐 목록만 제거(산출 파일 무손대) + askyesno 확인

## Review Focus

1. 테마 전환 후 큐 행 색·카드 액센트가 이전 테마 색으로 남음 → 전환 즉시 재적용되어야 함 → Task 5 `test_toggle_theme_reapplies_status_colors`
2. 배치 실행 중 [전체 삭제]/[선택 제거]/드롭/옵션 변경이 큐를 오염 → worker 존재 시 거부 + 로그 → Task 4 `test_clear_all_refused_while_running`, 기존 드롭 가드 테스트 재확인
3. 과거 완료 폴더 로드 시 완료 카드가 0 표시 → `완료(기존)` 포함 카운트 → Task 1 `test_card_counts_includes_existing_done`
4. [전체 삭제]가 산출 TXT/SRT/SMI 파일까지 건드림 → 파일 시스템 무접촉 → Task 4 `test_clear_all_never_touches_output_files`
5. windowed exe에서 ttkbootstrap 수집 누락으로 기동 크래시 → `--collect-all ttkbootstrap` + exe 스모크 → Task 6

---

### Task 1: `ui_theme.py` — 토큰·상태 분류·카드 카운트 (순수 로직)

**Files:**
- Create: `ui_theme.py`
- Test: `tests/test_ui_theme.py`

**Interfaces:**
- Consumes: 없음 (표준 라이브러리만 — ttkbootstrap 임포트는 함수 내부로)
- Produces: `STUDIO_TOKENS: dict[str, dict[str, str]]` (키 "dark"/"light", 12색상 키: bg·surface·surface2·border·fg·muted·dim·primary·primaryFg·success·warning·danger), `THEME_DARK = "studio-dark"`, `THEME_LIGHT = "studio-light"`, `classify_status(status: str) -> str` ("running"/"pending"/"done"/"fail"/"cancelled"), `card_counts(statuses: list[str]) -> tuple[int, int, int]` (대기·변환중·완료OK 순)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
import ui_theme
from gui_app import (
    STATUS_CANCELLED, STATUS_DONE_EXISTING, STATUS_DONE_EXISTING_FAIL,
    STATUS_DONE_OK, STATUS_PENDING, STATUS_RUNNING,
)

def test_studio_tokens_match_spec():
    assert ui_theme.STUDIO_TOKENS["dark"]["primary"] == "#89B4FA"
    assert ui_theme.STUDIO_TOKENS["dark"]["bg"] == "#1E1E2E"
    assert ui_theme.STUDIO_TOKENS["light"]["bg"] == "#EFF1F5"
    assert ui_theme.STUDIO_TOKENS["light"]["primaryFg"] == "#FFFFFF"
    assert set(ui_theme.STUDIO_TOKENS["dark"]) == set(ui_theme.STUDIO_TOKENS["light"])

def test_classify_status_maps_all_row_states():
    assert ui_theme.classify_status(STATUS_RUNNING) == "running"
    assert ui_theme.classify_status(STATUS_PENDING) == "pending"
    assert ui_theme.classify_status(STATUS_DONE_EXISTING) == "done"
    assert ui_theme.classify_status(STATUS_DONE_OK) == "done"
    assert ui_theme.classify_status("검증 FAIL — 세그먼트 수 불일치") == "fail"
    assert ui_theme.classify_status(STATUS_DONE_EXISTING_FAIL) == "fail"
    assert ui_theme.classify_status("실패(GPU 오류: x)") == "fail"
    assert ui_theme.classify_status(STATUS_CANCELLED) == "cancelled"

def test_card_counts_includes_existing_done():
    statuses = [STATUS_PENDING, STATUS_RUNNING, STATUS_DONE_EXISTING, STATUS_DONE_OK, "검증 FAIL — x"]
    assert ui_theme.card_counts(statuses) == (1, 1, 2)
```

- [ ] **Step 2: 실패 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_theme.py -v` → Expected: FAIL (ModuleNotFoundError: ui_theme)

- [ ] **Step 3: 구현** — `ui_theme.py`에 위 Interfaces의 5개 심볼 구현. `classify_status` 규칙(순서 중요): `완료(기존·검증FAIL)` 접두를 `완료(기존)`보다 먼저 검사한다. 토큰 값은 스펙 §7 표를 그대로 옮긴다. card_counts 공식: done_ok = `완료(기존)` + `완료 + 검증 OK` (스펙 §5 사용자 결정).

- [ ] **Step 4: 통과 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_theme.py -v` → Expected: PASS

- [ ] **Step 5: 커밋** — `git add ui_theme.py tests/test_ui_theme.py && git commit -m "feat(ui): studio theme tokens, status classification, card counts"`

---

### Task 2: ttkbootstrap 도입 + 테마 등록/전환 함수

**Files:**
- Modify: `requirements.txt` (ttkbootstrap==2.2.7 추가)
- Modify: `ui_theme.py` (등록·전환 함수 추가)
- Test: `tests/test_ui_theme.py` (추가)

**Interfaces:**
- Consumes: Task 1의 `STUDIO_TOKENS`, `THEME_DARK`, `THEME_LIGHT`
- Produces: `register_studio_themes(style) -> None` (ttkbootstrap Style에 studio-dark/light 정의 — 멱등), `ensure_studio_style(root) -> str` (루트에 Style 연결·미등록 테마 등록·현재 테마가 studio가 아니면 studio-dark 적용, 현재 테마명 반환), `toggle_studio_theme(root) -> str` (studio-dark↔studio-light 전환, 새 테마명 반환 — 루트가 `toggle_theme`을 갖면 사용, 아니면 `Style.theme_use`)

- [ ] **Step 1: requirements.txt에 `ttkbootstrap==2.2.7` 추가 후 설치** — Run: `.venv\Scripts\python.exe -m pip install -r requirements.txt` → Expected: Successfully installed ttkbootstrap-2.2.7

- [ ] **Step 2: 실패하는 테스트 작성** — 실제 Tk 루트 사용(기존 test_dnd_dispatch 선례):

```python
def test_ensure_and_toggle_studio_theme():
    import tkinter as tk
    root = tk.Tk(); root.withdraw()
    try:
        current = ui_theme.ensure_studio_style(root)
        assert current == ui_theme.THEME_DARK
        after = ui_theme.toggle_studio_theme(root)
        assert after == ui_theme.THEME_LIGHT
        assert ui_theme.toggle_studio_theme(root) == ui_theme.THEME_DARK
    finally:
        root.destroy()

def test_ensure_studio_style_is_idempotent():
    import tkinter as tk
    root = tk.Tk(); root.withdraw()
    try:
        first = ui_theme.ensure_studio_style(root)
        assert ui_theme.ensure_studio_style(root) == first
    finally:
        root.destroy()
```

- [ ] **Step 3: 실패 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_theme.py -v -k "studio_theme or idempotent"` → Expected: FAIL (AttributeError: register_studio_themes 등 부재)

- [ ] **Step 4: 구현** — `register_studio_themes`는 ttkbootstrap 2.x 공식 문서의 커스텀 테마 API(semantic-anchor Theme) 원문을 확인한 뒤 그대로 사용한다 — anchor: primary=토큰 primary, secondary=dim, success/warning/danger=동일 토큰, surfaces/bg/fg/border=각 토큰. 문서 API가 §7 토큰을 수용하지 못하면 **Style.layout 주입 방식으로 전환**하고 그 사실을 커밋 메시지에 남긴다(스펙 §8 유일 대안). `ensure_studio_style`/`toggle_studio_theme`은 ttkbootstrap `Style`을 루트에 붙여 동작 — 임의 루트 클래스(TkinterDnD.Tk 포함)에서도 작동해야 한다.

- [ ] **Step 5: 통과 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_theme.py -v` → Expected: PASS (전체)

- [ ] **Step 6: 커밋** — `git add requirements.txt ui_theme.py tests/test_ui_theme.py && git commit -m "feat(ui): ttkbootstrap dependency and studio theme registration"`

---

### Task 3: `create_root` 전환 — ttk.App 루트 + DnD 믹스인

**Files:**
- Modify: `gui_app.py:75-90` (`create_root`)
- Test: `tests/test_ui_theme.py` (추가 — 실루트 스모크)

**Interfaces:**
- Consumes: Task 2의 `ensure_studio_style`
- Produces: `create_root(prefer_dnd: bool = True)` — 시그니처·반환 계약 불변: (a) tkinterdnd2 사용 가능 시 DnD 메서드(`dnd_bind`, `drop_target_register`)를 갖는 루트 + `_dnd_enabled=True`, (b) 불가 시 `_dnd_enabled=False` 폴백, (c) 양쪽 모두 `install_callback_exception_logging` 적용, (d) 테마 = studio-dark. 기존 `register_drop_target`/`_dnd_bind_is_tkdnd_aware`는 무변경(FakeTk 계약 테스트 8건이 그대로 통과해야 함).

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_create_root_uses_studio_theme_and_dnd(monkeypatch):
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda m: logs.append(m))
    root = gui_app.create_root()
    root.withdraw()
    try:
        assert getattr(root, "_dnd_enabled") is True
        assert callable(getattr(root, "dnd_bind", None))
        import ttkbootstrap as ttkb
        assert root.tk.call("ttk::style", "theme", "use") in (ui_theme.THEME_DARK, ui_theme.THEME_LIGHT)
    finally:
        root.destroy()

def test_create_root_fallback_without_dnd(monkeypatch):
    import builtins
    real_import = builtins.__import__
    def blocked(name, *a, **k):
        if name == "tkinterdnd2":
            raise ImportError("blocked for test")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", blocked)
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda m: logs.append(m))
    root = gui_app.create_root()
    root.withdraw()
    try:
        assert getattr(root, "_dnd_enabled") is False
    finally:
        root.destroy()
```

- [ ] **Step 2: 실패 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_theme.py -v -k create_root` → Expected: FAIL (기존 create_root는 studio 테마 미적용)

- [ ] **Step 3: 구현** — `create_root`: tkinterdnd2 경로는 `class StudioRoot(TkinterDnD.DnDWrapper, ttkbootstrap.App)` 루트를 만들고 `ensure_studio_style(root)` 적용, 폴백은 `ttkbootstrap.App` + 동일 함수. 기존 `_dnd_enabled` 플래그·`install_callback_exception_logging` 호출 유지. (App 생성자에 theme 지정 대신 ensure 함수가 적용 — 임의 루트 경로와 한 곳에서 관리)

- [ ] **Step 4: 통과 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_theme.py tests/test_drop_root.py tests/test_dnd_dispatch.py -v` → Expected: PASS (create_root 신규 2건 + 기존 DnD 계약 전부)

- [ ] **Step 5: 커밋** — `git add gui_app.py tests/test_ui_theme.py && git commit -m "feat(ui): ttkbootstrap studio root with tkinterdnd2 mixin"`

---

### Task 4: 레이아웃 재구성 — 안3 골격 + 전체 삭제

**Files:**
- Modify: `gui_app.py` (`_build_widgets` 및 하위 빌더, `__init__` geometry, `_on_clear_all` 신규, `_set_editing_enabled`에 clear_btn 합류)
- Test: `tests/test_ui_layout.py` (신규)

**Interfaces:**
- Consumes: Task 1 `classify_status`(태그명), 기존 핸들러(`_on_add_files`·`_on_add_folder`·`_on_remove_selected`·`_on_start`·`_on_convert_txt_files`·`_on_convert_txt_folder`)
- Produces: 위젯 속성 — 기존 전부 유지(`add_files_btn`, `add_folder_btn`, `remove_btn`, `model_combo`, `device_combo`, `srt_var/srt_check`, `smi_var/smi_check`, `txt_file_btn`, `txt_folder_btn`, `start_btn`, `overall_bar`, `log_text`, `tree`) + 신규 `theme_btn`, `clear_btn`, `dock_label`(도크 좌측 상태 라벨 — 갱신은 Task 5), `card_count_labels: dict[str, tk.Label]`(키 "pending"/"running"/"done"), `log_summary_label`, `hint_label`. `_on_clear_all()` — worker 존재 시 로그+중단, askyesno 확인, `self.rows`/`failed_stems` 비우고 `_refresh_tree()`. `_on_toggle_theme()` — `toggle_studio_theme(self.root)` 호출만(색 재적용은 Task 5에서 추가).

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_clear_all_refused_while_running():
    import types
    logs, refreshed = [], []
    class FakeApp:
        worker = object()
        rows = [1, 2]
        _log = staticmethod(lambda m: logs.append(m))
        _refresh_tree = staticmethod(lambda: refreshed.append(True))
    gui_app.TranscriberApp._on_clear_all(FakeApp())
    assert logs and "다른 작업" in logs[0]
    assert refreshed == []

def test_clear_all_never_touches_output_files(tmp_path, monkeypatch):
    import types
    mp4 = tmp_path / "v.mp4"; mp4.write_bytes(b"x")
    txt = tmp_path / "v.txt"; txt.write_text("결과", encoding="utf-8")
    asked = []
    monkeypatch.setattr(gui_app.messagebox, "askyesno", lambda *a, **k: asked.append(a) or True)
    class FakeApp:
        worker = None
        rows = [types.SimpleNamespace(video=mp4)]
        failed_stems = {"v"}
        _log = staticmethod(lambda m: None)
        _refresh_tree = staticmethod(lambda: None)
    app = FakeApp()
    gui_app.TranscriberApp._on_clear_all(app)
    assert app.rows == [] and app.failed_stems == set()
    assert asked and "삭제되지 않습니다" in asked[0][1]
    assert txt.read_text(encoding="utf-8") == "결과"  # 산출 파일 무손대

def test_app_layout_matches_studio_spec():
    """실루트 기동 — 안3 골격(3열 큐·도크 버튼·테마 버튼·힌트 문구)을 핀다."""
    root = gui_app.create_root(prefer_dnd=False); root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        assert app.tree["columns"] == ("name", "status", "progress")
        assert app.clear_btn and app.theme_btn and app.remove_btn
        assert app.hint_label.cget("text") == "드래그 앤 드롭 지원 · 모델 캐시: large-v3 · small"
        assert set(app.card_count_labels) == {"pending", "running", "done"}
        assert app.log_summary_label.cget("text").startswith("로그:")
    finally:
        root.destroy()
```

- [ ] **Step 2: 실패 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_layout.py -v` → Expected: FAIL (clear_btn·hint_label 등 부재)

- [ ] **Step 3: 구현** — `_build_widgets`를 6개 빌더로 교체: `_build_header`(타이틀+`테마 ▾` 버튼, command=self._on_toggle_theme), `_build_status_cards`(3카드, 라벨+카운트 Label), `_build_toolbar`(1행: +파일·+폴더·TXT 파일·TXT 폴더·모델·장치 / 2행: SRT·SMI 체크+힌트 라벨 verbatim), `_build_queue`(Treeview 3컬럼), `_build_dock`(overall_bar+dock_label+[선택 제거][전체 삭제][변환 시작]), `_build_log`(접힘 라벨+토글 시 log_text 프레임 — `_log`는 log_text와 summary 라벨 동시 갱신). `_on_toggle_theme`은 Task 2의 `toggle_studio_theme(self.root)`를 호출하는 최소 구현(태그 색 재적용은 Task 5에서 추가). `__init__` geometry를 "900x640"/minsize(800,560)로. `_set_editing_enabled`에 clear_btn 합류. `_on_clear_all`은 위 테스트 계약 그대로. 기존 `_refresh_tree`는 3컬럼 값으로 조정.

- [ ] **Step 4: 통과 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_layout.py tests/test_txt_conversion.py tests/test_dnd_dispatch.py -v` → Expected: PASS (레이아웃 + 기존 기동 계약)

- [ ] **Step 5: 커밋** — `git add gui_app.py tests/test_ui_layout.py && git commit -m "feat(ui): studio layout skeleton with clear-all and collapsible log"`

---

### Task 5: 동적 배선 — 카드 카운트·행 태그 색·도크 라벨·테마 전환

**Files:**
- Modify: `gui_app.py` (`_update_status_cards`, `_apply_status_colors`, `_on_toggle_theme`, `_refresh_tree`/`_set_row`/`_set_progress`/`_finish_batch` 배선)
- Test: `tests/test_ui_layout.py` (추가)

**Interfaces:**
- Consumes: Task 1 `classify_status`·`card_counts`, Task 2 `toggle_studio_theme`, Task 3·4의 위젯 속성
- Produces: `_update_status_cards()` — `self.rows` 상태에서 `card_counts` 계산해 3개 라벨 text 갱신 (`_refresh_tree`·`_set_row` 말미 호출). `_apply_status_colors()` — Treeview 태그 5종(running/pending/done/fail/cancelled)의 foreground를 **현재 테마 토큰**으로 재설정 + 카드 액센트 재설정. `_on_toggle_theme()` — `toggle_studio_theme(self.root)` 후 `_apply_status_colors()`. 태그→색 규칙: running=primary, pending=muted, done=success, fail=danger, cancelled=dim (행 배경은 surface 유지 — 스펙 §8). 도크 라벨: `_set_progress`가 현재 행 progress_text를, `_finish_batch`가 배치 종료 요약을 표시.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def _fake_app_with_rows():
    import types
    from gui_app import STATUS_PENDING, STATUS_RUNNING, STATUS_DONE_EXISTING
    app = types.SimpleNamespace()
    app.rows = [
        types.SimpleNamespace(status=STATUS_PENDING),
        types.SimpleNamespace(status=STATUS_RUNNING),
        types.SimpleNamespace(status=STATUS_DONE_EXISTING),
    ]
    app.card_count_labels = {k: types.SimpleNamespace(configure=lambda **kw: None, cget=lambda k: "") for k in ("pending", "running", "done")}
    app._update_status_cards = gui_app.TranscriberApp._update_status_cards
    return app

def test_update_status_cards_sets_counts(monkeypatch):
    import ui_theme
    app = _fake_app_with_rows()
    seen = {}
    def fake_counts(statuses):
        seen["called"] = True
        return (1, 1, 1)
    monkeypatch.setattr(ui_theme, "card_counts", fake_counts)
    app._update_status_cards()
    assert seen.get("called") is True

def test_toggle_theme_reapplies_status_colors():
    root = gui_app.create_root(prefer_dnd=False); root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        before = {t: app.tree.tag_configure(t, "foreground") for t in ("running", "done")}
        app._on_toggle_theme()
        after = {t: app.tree.tag_configure(t, "foreground") for t in ("running", "done")}
        assert before["running"] != after["running"]  # 테마 스왑 → 색 변경
    finally:
        root.destroy()
```

- [ ] **Step 2: 실패 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/test_ui_layout.py -v -k "status_cards or toggle_theme"` → Expected: FAIL (메서드 부재)

- [ ] **Step 3: 구현** — 위 Interfaces 계약 그대로. `_set_progress`는 기존 overall_bar 갱신에 더해 `self.dock_label`에 현재 행 progress_text 표시. `_finish_batch`는 도크 라벨에 배치 종료 요약(기존 로그 문자열 재사용). 태그 등록은 `_apply_status_colors`에서 `tree.tag_configure`로 수행 — `_refresh_tree`의 insert 시 `tags=(classify_status(row.status),)` 부착.

- [ ] **Step 4: 통과 확인** — Run: `.venv\Scripts\python.exe -m pytest tests/ -v` → Expected: **전체 스위트 PASS** (기존 127 + 신규)

- [ ] **Step 5: 커밋** — `git add gui_app.py tests/test_ui_layout.py && git commit -m "feat(ui): live status cards, row tag colors, theme toggle wiring"`

---

### Task 6: 빌드·문서 — collect-all, README, exe 스모크

**Files:**
- Modify: `build.ps1` (ttkbootstrap 수집)
- Modify: `README.md` (UI 섹션: 스튜디오 테마·라이트/다크 전환·새 레이아웃)
- Verify: 전체 스위트 + exe

**Interfaces:**
- Consumes: Task 1~5 완결 상태
- Produces: `dist\StreamTranscriber.exe` (BUILD OK)

- [ ] **Step 1: build.ps1** — `--collect-all tkinterdnd2 \` 다음 행에 `--collect-all ttkbootstrap \` 추가

- [ ] **Step 2: README 갱신** — UI 설명 1단락(스튜디오 테마, 테마 전환 버튼, 레이아웃 안내) + ttkbootstrap 의존성 명시

- [ ] **Step 3: 전체 스위트** — Run: `.venv\Scripts\python.exe -m pytest tests/ -q` → Expected: 전부 PASS, 회귀 0

- [ ] **Step 4: exe 빌드** — Run: `powershell -File build.ps1` → Expected: `BUILD OK: ... MB`

- [ ] **Step 5: exe 기동 스모크(Review Focus 5)** — `dist\StreamTranscriber.exe` 기동 → 창 표시·테마 전환 1회 → 수동 종료 (자동화 불가 항목은 사용자 수용 테스트로 이관 명시)

- [ ] **Step 6: 커밋** — `git add build.ps1 README.md && git commit -m "build: collect ttkbootstrap and document studio ui"`

---

## 실행 후속 (계획 밖)

- 사용자 수용 테스트: 실제 방송 녹화 GPU 변환 + 실드래그 + 테마 전환 (스펙 §10.3)
- Penpot 미채택 보드(안1·안2) 정리 여부는 사용자 결정
- 이전 세션 관례: main 직접 커밋, worktree 미사용 (native/ 자산 위치)
