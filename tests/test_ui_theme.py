"""ui_theme 계약 — 스펙 §7 토큰, 상태 분류, 카드 카운트(기존 포함)."""

from conftest import make_studio_root, make_tk_root

import ui_theme
import gui_app
from gui_app import (
    STATUS_CANCELLED,
    STATUS_DONE_EXISTING,
    STATUS_DONE_EXISTING_FAIL,
    STATUS_DONE_OK,
    STATUS_PENDING,
    STATUS_RUNNING,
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
    statuses = [
        STATUS_PENDING,
        STATUS_RUNNING,
        STATUS_DONE_EXISTING,
        STATUS_DONE_OK,
        "검증 FAIL — x",
    ]
    assert ui_theme.card_counts(statuses) == (1, 1, 2)


def test_ensure_and_toggle_studio_theme():
    import tkinter as tk

    root = make_tk_root()
    root.withdraw()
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

    root = make_tk_root()
    root.withdraw()
    try:
        first = ui_theme.ensure_studio_style(root)
        assert ui_theme.ensure_studio_style(root) == first
    finally:
        root.destroy()


def test_create_root_uses_studio_theme_and_dnd(monkeypatch):
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda m: logs.append(m))
    root = make_studio_root(require_dnd=True)
    root.withdraw()
    try:
        assert getattr(root, "_dnd_enabled") is True
        assert callable(getattr(root, "dnd_bind", None))
        current = root.tk.call("ttk::style", "theme", "use")
        assert current in (ui_theme.THEME_DARK, ui_theme.THEME_LIGHT)
    finally:
        root.destroy()


def test_create_root_fallback_without_dnd(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "tkinterdnd2":
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda m: logs.append(m))
    root = make_studio_root()
    root.withdraw()
    try:
        assert getattr(root, "_dnd_enabled") is False
        current = root.tk.call("ttk::style", "theme", "use")
        assert current in (ui_theme.THEME_DARK, ui_theme.THEME_LIGHT)
    finally:
        root.destroy()


def test_widget_styles_follow_current_theme():
    """감사 결함급 — 다크에서 Treeview 본문이 흰색·Progressbar 기본 스타일인 것을 핀다."""
    root = make_studio_root(prefer_dnd=False)
    root.withdraw()
    try:
        dark = ui_theme.STUDIO_TOKENS["dark"]
        light = ui_theme.STUDIO_TOKENS["light"]
        fb = root.tk.call("ttk::style", "configure", "Treeview", "-fieldbackground")
        assert fb == dark["surface"]
        bar = root.tk.call(
            "ttk::style", "configure", "Horizontal.TProgressbar", "-background"
        )
        assert bar == dark["primary"]
        app = gui_app.TranscriberApp(root)
        app._on_toggle_theme()
        fb2 = root.tk.call("ttk::style", "configure", "Treeview", "-fieldbackground")
        assert fb2 == light["surface"]  # 토글 후에도 토큰 추종
    finally:
        root.destroy()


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
                raise tk.TclError(
                    'couldn\'t read file ".../ttk/menubutton.tcl": no such file or directory'
                )

        def theme_names(self):
            return {ui_theme.THEME_DARK, ui_theme.THEME_LIGHT}  # 등록 생략 경로

    monkeypatch.setattr(ttkb, "Style", FlakyStyle)
    root = make_tk_root()
    root.withdraw()
    try:
        style = ui_theme._style_for(root)
        assert isinstance(style, FlakyStyle) and calls["n"] == 2  # 1회 실패 후 재시도 성공
    finally:
        root.destroy()


def test_style_retry_resets_poisoned_singleton(monkeypatch):
    """리뷰 — 부분 초기화된 싱글턴(engine.py:145 할당 후 실패)은 재시도 시 조기 반환된다.
    except 경로에서 싱글턴을 리셋해야 재시도가 실제 초기화를 다시 실행한다."""
    import tkinter as tk

    import ttkbootstrap as ttkb

    root = make_tk_root()
    root.withdraw()
    calls = {"n": 0}

    class PoisonStyle:
        instance = None  # engine.py의 클래스 속성 계약

        @classmethod
        def get_instance(cls):
            return ttkb.Style.instance

        def __init__(self):
            if ttkb.Style.instance is not None:
                return  # engine.py:101-104 조기 반환 — 기존(독이 된) 인스턴스 재사용
            ttkb.Style.instance = self
            self.master = root  # 같은 루트에 바인딩 — 사전 리셋이 걸리지 않는 상황
            calls["n"] += 1
            if calls["n"] == 1:
                raise tk.TclError('couldn\'t read file ".../menubutton.tcl": no such file or directory')

        def theme_names(self):
            return {ui_theme.THEME_DARK, ui_theme.THEME_LIGHT}

    monkeypatch.setattr(ttkb, "Style", PoisonStyle)
    try:
        style = ui_theme._style_for(root)
        assert calls["n"] == 2  # 리셋이 있어야 두 번째 생성이 실제 초기화를 다시 실행
        assert style is ttkb.Style.instance
    finally:
        root.destroy()
