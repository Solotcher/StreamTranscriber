"""안3 스튜디오 레이아웃 계약 — 도크 버튼·힌트 문구·상태 카드·접이식 로그."""

import types
import tkinter as tk
from unittest.mock import MagicMock

import pytest

import gui_app
import ui_theme
from conftest import make_studio_root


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
        failed_videos = {mp4}
        _log = staticmethod(lambda m: None)
        _refresh_tree = staticmethod(lambda: None)

    app = FakeApp()
    gui_app.TranscriberApp._on_clear_all(app)
    assert app.rows == [] and app.failed_videos == set()
    assert asked and "삭제되지 않습니다" in asked[0][1]
    assert txt.read_text(encoding="utf-8") == "결과"  # 산출 파일 무손대


@pytest.fixture
def queue_app():
    """Tk 창 대신 표시부만 대체하고 실제 큐·이벤트 처리 경로를 실행한다."""
    class QueueApp(gui_app.TranscriberApp):
        def _build_widgets(self):
            self.tree = MagicMock()
            self.start_btn = MagicMock()
            self.dock_label = MagicMock()
            self.overall_bar = {"value": 0}
            self._update_status_cards = MagicMock()
            self._set_editing_enabled = MagicMock()

        def _log(self, message):
            self._last_log_line = message

    return QueueApp(MagicMock(_dnd_enabled=False))


@pytest.mark.parametrize("ext,other_ext", [("ts", "mp4"), ("mkv", "mp3"), ("flac", "wav")])
def test_conflicting_sources_preserve_outputs(tmp_path, queue_app, ext, other_ext):
    source = tmp_path / f"방송.{ext}"
    other = tmp_path / f"방송.{other_ext}"
    source.touch()
    other.touch()
    queue_app._add_files([source, other])
    assert queue_app.rows == []
    assert "충돌" in queue_app._last_log_line

    sub = tmp_path / "별도"
    sub.mkdir()
    moved = other.rename(sub / other.name)
    queue_app._add_files([source, moved])
    assert [row.video for row in queue_app.rows] == [source, moved]
    outputs = [source.with_suffix(suffix) for suffix in (".txt", ".txt.part", ".srt", ".smi")]
    for path in outputs:
        path.write_text(f"# 대화 스크립트\n# 원본: {other.name}\n", encoding="utf-8")
    before = [p.read_bytes() for p in outputs]
    queue_app._process_row(0, queue_app.rows[0], gui_app.TranscribeConfig(), "cpu", "cpu", ("srt", "smi"))
    queue_app._poll_ui_queue()
    assert "충돌" in queue_app.rows[0].status
    assert [p.read_bytes() for p in outputs] == before


def test_ts_batch_continues(tmp_path, queue_app, monkeypatch):
    videos = [tmp_path / name for name in ("정상.ts", "오디오 없음.ts", "이후.mp4")]
    for video in videos:
        video.touch()
    calls = []

    def transcribe(path, **options):
        calls.append(path)
        if path == str(videos[1]):
            raise ValueError("오디오 트랙이 없습니다.")
        return [types.SimpleNamespace(start=0, end=1, text="테스트")], types.SimpleNamespace(duration=2)

    monkeypatch.setattr(gui_app, "load_model", lambda cfg: types.SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(gui_app, "probe_duration", lambda video: None)
    manual = videos[0].with_suffix(".srt")
    manual.write_bytes(b"edited")
    queue_app._add_files(videos)
    queue_app._run_batch("large-v3-q5_0", "cpu", ("srt", "smi"))
    queue_app._poll_ui_queue()
    assert calls == list(map(str, videos))
    assert [row.status[:2] for row in queue_app.rows] == ["완료", "실패", "완료"]
    assert not videos[1].with_suffix(".txt").exists()
    assert "실패 1" in queue_app._last_log_line
    assert manual.read_bytes() == b"edited"
    assert videos[0].with_suffix(".smi").is_file()
    calls.clear()
    queue_app._run_batch("large-v3-q5_0", "cpu", ())
    assert calls == [str(videos[1])]


def test_failed_verification_does_not_freeze_bad_subtitles(tmp_path, queue_app, monkeypatch):
    """시각 역순으로 검증에 실패한 자막이 다음 정상 전사의 자리를 차지해선 안 된다."""
    video = tmp_path / "재시도.ts"
    video.touch()
    first = types.SimpleNamespace(start=1, end=2, text="오류")
    second = types.SimpleNamespace(start=0, end=1, text="정상")
    attempts = iter([[first, second], [second]])

    def transcribe(path, **options):
        return next(attempts), types.SimpleNamespace(duration=2)

    monkeypatch.setattr(gui_app, "load_model", lambda cfg: types.SimpleNamespace(transcribe=transcribe))
    queue_app._add_files([video])
    subtitles = [video.with_suffix(ext) for ext in (".srt", ".smi")]
    queue_app._run_batch("large-v3-q5_0", "cpu", ("srt", "smi"))
    queue_app._poll_ui_queue()
    assert queue_app.rows[0].status.startswith("검증 FAIL")
    assert not any(path.exists() for path in subtitles)
    queue_app._run_batch("large-v3-q5_0", "cpu", ("srt", "smi"))
    queue_app._poll_ui_queue()
    assert queue_app.rows[0].status == gui_app.STATUS_DONE_OK
    for path in subtitles:
        text = path.read_text(encoding="utf-8-sig")
        assert "정상" in text and "오류" not in text


def test_app_layout_matches_studio_spec():
    """실루트 기동 — 안3 골격(3열 큐·도크 버튼·테마 버튼·힌트 문구)을 핀다."""
    root = make_studio_root(prefer_dnd=False)
    root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        assert app.tree["columns"] == ("name", "status", "progress")
        assert app.clear_btn and app.theme_btn and app.remove_btn
        assert app.hint_label.cget("text") == "드래그 앤 드롭 지원 · 모델 캐시: large-v3 (빠름/고품질) · small"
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
    root = make_studio_root(prefer_dnd=False)
    root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        before = {tag: app.tree.tag_configure(tag, "foreground") for tag in ("running", "done")}
        app._on_toggle_theme()
        after = {tag: app.tree.tag_configure(tag, "foreground") for tag in ("running", "done")}
        assert before["running"] != after["running"]  # 테마 스왑 → 색 변경
    finally:
        root.destroy()


def test_set_row_updates_row_tag():
    """리뷰 C1 — 상태 변경 시 행 태그(색)도 갱신되어야 한다(배치 중 유일한 갱신 경로)."""
    root = make_studio_root(prefer_dnd=False)
    root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        app.rows = [gui_app.FileRow(video=__import__("pathlib").Path("x.mp4"), duration=None)]
        app._refresh_tree()
        assert app.tree.item("0", "tags") == ("pending",)
        app._set_row(0, "status", gui_app.STATUS_RUNNING)
        assert app.tree.item("0", "tags") == ("running",)
        app._set_row(0, "status", gui_app.STATUS_DONE_OK)
        assert app.tree.item("0", "tags") == ("done",)
    finally:
        root.destroy()


def test_light_theme_resolves_latte_family():
    """리뷰 I1 — 라이트는 latte 패밀리(latte 앵커)여야 한다. studio-light는 모카 앵커+라테 표면."""
    assert ui_theme.THEME_LIGHT == "latte-light"


def test_log_text_uses_theme_tokens():
    """리뷰 I2 — 로그 tk.Text는 토큰색을 쓴다(기본 SystemWindow=흰색 박스 방지)."""
    root = make_studio_root(prefer_dnd=False)
    root.withdraw()
    try:
        app = gui_app.TranscriberApp(root)
        dark = ui_theme.STUDIO_TOKENS["dark"]
        assert app.log_text.cget("background") == dark["surface"]
        assert app.log_text.cget("foreground") == dark["fg"]
        app._on_toggle_theme()
        light = ui_theme.STUDIO_TOKENS["light"]
        assert app.log_text.cget("background") == light["surface"]
    finally:
        root.destroy()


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

        @staticmethod
        def _handle_event(event):
            raise RuntimeError("붕괴")

    app = FakeApp()
    app.ui_queue.put(("status", 0, "t"))
    app._poll_ui_queue = gui_app.TranscriberApp._poll_ui_queue.__get__(app)
    raised = False
    try:
        app._poll_ui_queue()
    except RuntimeError:
        raised = True
    assert raised  # 예외는 전파되되(기존 계약)
    assert app.root.after_calls and app.root.after_calls[0][0] == gui_app.POLL_MS  # 재스케줄 보장


def test_no_emoji_in_labels_and_logs():
    """unslop — 위젯 라벨·로그 문자열에서 이모지 장식을 금지한다."""
    from pathlib import Path

    src = Path(gui_app.__file__).read_text(encoding="utf-8")
    for ch in ("📁", "📂", "📝", "🗂", "▶"):
        assert ch not in src


def test_dock_label_deduplicates_matching_percents():
    """unslop — 현재 진행률이 전체와 같으면 '전체 N%' 하나만 표시한다."""
    import types

    def make_app(statuses, cur_index):
        seen = {}
        app = types.SimpleNamespace(
            overall_bar={"value": 0.0},
            dock_label=types.SimpleNamespace(configure=lambda **kw: seen.update(kw)),
            rows=[types.SimpleNamespace(status=s) for s in statuses],
            tree=types.SimpleNamespace(set=lambda *a: None),
        )
        app._overall_percent = gui_app.TranscriberApp._overall_percent.__get__(app)
        return app, seen, cur_index

    # 1행 — 현재 진행률 == 전체 진행률 → 중복 제거
    app, seen, idx = make_app(["대기"], 0)
    gui_app.TranscriberApp._set_progress(app, idx, 62.0, 100.0, 10.0)
    assert seen["text"] == "전체 62%"
    # 2행 — 현재 62% vs 전체 81%(1행 완료 가중) → 둘 다 표시
    app, seen, idx = make_app(["완료", "대기"], 1)
    gui_app.TranscriberApp._set_progress(app, idx, 62.0, 100.0, 10.0)
    assert seen["text"].startswith("전체 81%") and "현재" in seen["text"]


def test_make_studio_root_retries_transient_failures(monkeypatch):
    """리뷰 Important — create_root 경로의 일시 TclError·DnD 폴백을 1회 재생성으로 흡수한다."""
    from conftest import make_studio_root

    calls = {"n": 0}

    def tcl_error_first(prefer_dnd):
        calls["n"] += 1
        if calls["n"] == 1:
            raise tk.TclError('couldn\'t read file ".../init.tcl": no such file or directory')
        return types.SimpleNamespace(_dnd_enabled=prefer_dnd, destroy=lambda: None)

    monkeypatch.setattr(gui_app, "create_root", tcl_error_first)
    root = make_studio_root(prefer_dnd=False)
    assert calls["n"] == 2 and root._dnd_enabled is False  # 예외 전파형: 재시도 성공

    calls["n"] = 0

    def dnd_fallback_first(prefer_dnd):
        calls["n"] += 1
        return types.SimpleNamespace(_dnd_enabled=(calls["n"] > 1), destroy=lambda: None)  # 1회째 폴백 흉내

    monkeypatch.setattr(gui_app, "create_root", dnd_fallback_first)
    root = make_studio_root(require_dnd=True)
    assert calls["n"] == 2 and root._dnd_enabled is True  # 폴백 삼킴형: 재생성으로 회복


def test_make_studio_root_returns_fallback_without_requirement(monkeypatch):
    """폴백이 정답인 시나리오(DnD 차단) — require_dnd=False면 폴백 결과를 그대로 받는다."""
    import types

    from conftest import make_studio_root

    calls = {"n": 0}

    def always_fallback(prefer_dnd):
        calls["n"] += 1
        return types.SimpleNamespace(_dnd_enabled=False, destroy=lambda: None)

    monkeypatch.setattr(gui_app, "create_root", always_fallback)
    root = make_studio_root()
    assert calls["n"] == 1 and root._dnd_enabled is False  # 재생성 없이 폴백 반환
