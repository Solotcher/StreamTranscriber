"""안3 스튜디오 레이아웃 계약 — 도크 버튼·힌트 문구·상태 카드·접이식 로그."""

import types

import gui_app


def test_clear_all_refused_while_running():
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
    mp4 = tmp_path / "v.mp4"
    mp4.write_bytes(b"x")
    txt = tmp_path / "v.txt"
    txt.write_text("결과", encoding="utf-8")
    asked = []
    monkeypatch.setattr(
        gui_app.messagebox, "askyesno", lambda *a, **k: asked.append(a) or True
    )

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
    root = gui_app.create_root(prefer_dnd=False)
    root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        assert app.tree["columns"] == ("name", "status", "progress")
        assert app.clear_btn and app.theme_btn and app.remove_btn
        assert app.hint_label.cget("text") == "드래그 앤 드롭 지원 · 모델 캐시: large-v3 · small"
        assert set(app.card_count_labels) == {"pending", "running", "done"}
        assert app.log_summary_label.cget("text").startswith("로그:")
    finally:
        root.destroy()


def _make_app_with_rows():
    from gui_app import STATUS_DONE_EXISTING, STATUS_PENDING, STATUS_RUNNING

    class FakeApp:
        rows = [
            types.SimpleNamespace(status=STATUS_PENDING),
            types.SimpleNamespace(status=STATUS_RUNNING),
            types.SimpleNamespace(status=STATUS_DONE_EXISTING),
        ]
        card_count_labels = {
            key: types.SimpleNamespace(configure=lambda **kw: None, cget=lambda k: "")
            for key in ("pending", "running", "done")
        }
        _update_status_cards = gui_app.TranscriberApp._update_status_cards

    return FakeApp()


def test_update_status_cards_sets_counts(monkeypatch):
    import ui_theme

    app = _make_app_with_rows()
    seen = {}

    def fake_counts(statuses):
        seen["called"] = True
        return (1, 1, 1)

    monkeypatch.setattr(ui_theme, "card_counts", fake_counts)
    app._update_status_cards()
    assert seen.get("called") is True


def test_toggle_theme_reapplies_status_colors():
    root = gui_app.create_root(prefer_dnd=False)
    root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        before = {tag: app.tree.tag_configure(tag, "foreground") for tag in ("running", "done")}
        app._on_toggle_theme()
        after = {tag: app.tree.tag_configure(tag, "foreground") for tag in ("running", "done")}
        assert before["running"] != after["running"]  # 테마 스왑 → 색 변경
    finally:
        root.destroy()
