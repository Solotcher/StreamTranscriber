"""create_root·register_drop_target 계약과 드롭 라우팅 — 실제 Tk 창 없이 fake로 핀다."""

import types

import gui_app
from tkinterdnd2 import DND_FILES


class FakeTk:
    def __init__(self):
        self.registered = []
        self.bound = []
        self._dnd_enabled = True

    def drop_target_register(self, *what):
        self.registered.append(what)

    def bind(self, sequence, func):
        self.bound.append((sequence, func))


def test_register_drop_target_binds_drop_event():
    root = FakeTk()
    seen = []
    gui_app.register_drop_target(root, seen.append)
    assert root.registered == [(DND_FILES,)]
    assert root.bound and root.bound[0][0] == "<<Drop>>"


def test_register_skipped_when_dnd_disabled():
    root = FakeTk()
    root._dnd_enabled = False
    gui_app.register_drop_target(root, lambda data: None)
    assert root.bound == []
    assert root.registered == []


def test_on_drop_routes_braced_paths(tmp_path):
    """드롭 데이터 원본을 splitlist에 그대로 넘기고, 분류 결과를 _add_files로 위임한다.

    추가 알림은 기존 _add_files 로그에 일임하므로 별도 로그가 없다(이중 기록 방지 — 장부 Ruling).
    """
    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"x")

    added: list = []
    logs: list = []
    split_inputs: list = []

    class FakeApp:
        root = FakeTk()
        _add_files = staticmethod(lambda videos: added.extend(videos))
        _log = staticmethod(lambda msg: logs.append(msg))

    FakeApp.root.tk = types.SimpleNamespace(
        splitlist=lambda data: (split_inputs.append(data), (str(mp4),))[1]
    )
    raw = "{%s}" % mp4
    gui_app.TranscriberApp._on_drop(FakeApp(), raw)
    assert split_inputs == [raw]
    assert [p.name for p in added] == ["clip.mp4"]
    assert logs == []


def test_on_drop_reports_excluded_count(tmp_path):
    txt = tmp_path / "n.txt"
    txt.write_text("x")

    added: list = []
    logs: list = []

    class FakeApp:
        root = FakeTk()
        _add_files = staticmethod(lambda videos: added.extend(videos))
        _log = staticmethod(lambda msg: logs.append(msg))

    FakeApp.root.tk = types.SimpleNamespace(splitlist=lambda data: (str(txt),))
    gui_app.TranscriberApp._on_drop(FakeApp(), str(txt))
    assert added == []
    assert logs == ["드래그 제외: mp4 아님 1개"]


def test_on_drop_survives_parse_error(tmp_path):
    logs: list = []
    added: list = []

    class FakeApp:
        root = FakeTk()
        _add_files = staticmethod(lambda videos: added.extend(videos))
        _log = staticmethod(lambda msg: logs.append(msg))

    def broken_splitlist(data):
        raise ValueError("tk 파싱 실패")

    FakeApp.root.tk = types.SimpleNamespace(splitlist=broken_splitlist)
    gui_app.TranscriberApp._on_drop(FakeApp(), "garbage")
    assert added == []
    assert any("드롭 처리 오류" in msg for msg in logs)
