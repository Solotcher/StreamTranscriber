"""create_root·register_drop_target 계약 — 실제 Tk 창 없이 fake로 핀다."""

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
