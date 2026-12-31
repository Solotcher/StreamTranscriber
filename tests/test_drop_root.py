"""create_root·register_drop_target 계약과 드롭 라우팅 — 실제 Tk 창 없이 fake로 핀다."""

import sys
import types

import tkinter as tk

import gui_app
from tkinterdnd2 import DND_FILES


class FakeTk:
    """tkinter 루트를 흉내내는 테스트 더블 — 표준 bind 와 dnd_bind 를 구분해 기록한다."""

    def __init__(self, bind_script=None, has_dnd_bind=True):
        self.registered = []
        self.unregistered = []
        self.plain_bound = []
        self.dnd_bound = []
        self._dnd_enabled = True
        self._w = ".fake"
        self._bind_script = (
            bind_script
            if bind_script is not None
            else "cb %A %a %b %C %c {%CST} {%CTT} %D %e {%L} {%m} {%ST} %T {%t} {%TT} %W %X %Y"
        )
        self.tk = types.SimpleNamespace(call=self._tk_call)
        if not has_dnd_bind:
            self.dnd_bind = None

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


def test_register_drop_target_binds_drop_event():
    root = FakeTk()
    seen = []
    assert gui_app.register_drop_target(root, seen.append) is True
    assert root.registered == [(DND_FILES,)]
    assert len(root.dnd_bound) == 1
    assert root.dnd_bound[0][0] == "<<Drop>>"
    assert root.plain_bound == []


def test_register_skipped_when_dnd_disabled():
    root = FakeTk()
    root._dnd_enabled = False
    assert gui_app.register_drop_target(root, lambda data: None) is False
    assert root.dnd_bound == []
    assert root.registered == []


def test_dnd_callback_passes_data_and_returns_copy():
    root = FakeTk()
    seen = []
    gui_app.register_drop_target(root, seen.append)
    _, func = root.dnd_bound[0]
    event = types.SimpleNamespace(data="{C:\\a b.mp4}")
    assert func(event) == "copy"
    assert seen == ["{C:\\a b.mp4}"]


def test_register_fails_when_bind_script_is_plain_tkinter_form(monkeypatch):
    """표준 tkinter bind 스크립트(tkdnd 치환 코드 %e 없음)는 등록 실패로 판정한다."""
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda message: logs.append(message))
    root = FakeTk(
        bind_script='if {"[cb %# %b %f %h %k %s %t %w %x %y %A %E %K %N %W %T %X %Y %D]" == "break"} break'
    )
    assert gui_app.register_drop_target(root, lambda data: None) is False
    assert root.unregistered
    assert any("드래그 등록 실패" in message for message in logs)


def test_register_fails_when_dnd_bind_missing(monkeypatch):
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda message: logs.append(message))
    root = FakeTk(has_dnd_bind=False)
    assert gui_app.register_drop_target(root, lambda data: None) is False
    assert any("드래그 등록 실패" in message for message in logs)


def test_dnd_unavailable_message_distinguishes_failure():
    root = FakeTk()
    message = gui_app._dnd_unavailable_message(root)
    assert "실패" in message
    assert "버튼" in message  # 실패해도 버튼 경로는 살아 있다 — 안내해야 한다
    root._dnd_enabled = False
    assert "버튼" in gui_app._dnd_unavailable_message(root)


def test_register_fails_when_tkdnd_call_raises(monkeypatch):
    """tkdnd Tcl 명령이 깨져 있어도 앱은 죽지 않고 드래그만 비활성화된다."""
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda message: logs.append(message))

    class BrokenTk(FakeTk):
        def drop_target_register(self, *what):
            raise tk.TclError("tkdnd broken")

    root = BrokenTk()
    assert gui_app.register_drop_target(root, lambda data: None) is False
    assert any("드래그 등록 실패" in message for message in logs)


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
        worker = None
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
        worker = None
        _add_files = staticmethod(lambda videos: added.extend(videos))
        _log = staticmethod(lambda msg: logs.append(msg))

    FakeApp.root.tk = types.SimpleNamespace(splitlist=lambda data: (str(txt),))
    gui_app.TranscriberApp._on_drop(FakeApp(), str(txt))
    assert added == []
    assert len(logs) == 1 and "제외" in logs[0] and "1개" in logs[0] and "MP4/TS" not in logs[0]


def test_mixed_drop_and_picker(tmp_path, monkeypatch, media_files):
    """혼합 선택 순서와 재추가 방지. 모든 파일 필터로 선택한 문서도 제외한다."""
    picked = [media_files[-1], media_files[2], media_files[1]]
    document = tmp_path / "메모.pdf"
    document.touch()

    def pick(**options):
        assert set(options["filetypes"][0][1].split()) == {f"*{p.suffix.lower()}" for p in media_files}
        assert options["filetypes"][-1][1] == "*.*"
        return tuple(map(str, [document, *picked]))

    monkeypatch.setattr(gui_app.filedialog, "askopenfilenames", pick)
    monkeypatch.setattr(gui_app.filedialog, "askdirectory", lambda **kwargs: str(tmp_path))
    monkeypatch.setattr(gui_app, "probe_duration", lambda video: 60)

    class FakeApp:
        root = FakeTk()
        worker = None
        rows: list = []
        _add_files = gui_app.TranscriberApp._add_files
        _refresh_tree = staticmethod(lambda: None)
        _log = staticmethod(lambda msg: None)

    app = FakeApp()
    app.root.tk = types.SimpleNamespace(splitlist=lambda data: (str(tmp_path),))
    gui_app.TranscriberApp._on_add_files(app)
    assert [row.video for row in app.rows] == picked
    expected = picked + sorted(set(media_files) - set(picked))
    gui_app.TranscriberApp._on_add_folder(app)
    assert [row.video for row in app.rows] == expected
    gui_app.TranscriberApp._on_drop(app, str(tmp_path))
    assert [row.video for row in app.rows] == expected


def test_on_drop_survives_parse_error(tmp_path):
    logs: list = []
    added: list = []

    class FakeApp:
        root = FakeTk()
        worker = None
        _add_files = staticmethod(lambda videos: added.extend(videos))
        _log = staticmethod(lambda msg: logs.append(msg))

    def broken_splitlist(data):
        raise ValueError("tk 파싱 실패")

    FakeApp.root.tk = types.SimpleNamespace(splitlist=broken_splitlist)
    gui_app.TranscriberApp._on_drop(FakeApp(), "garbage")
    assert added == []
    assert any("드롭 처리 오류" in msg for msg in logs)


def test_on_drop_ignored_while_batch_running(tmp_path):
    """리뷰 파인딩 1 — 변환 실행 중 드롭은 버튼 비활성 계약과 동일하게 거부된다."""
    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"x")

    added: list = []
    logs: list = []
    split_inputs: list = []

    class FakeApp:
        root = FakeTk()
        worker = object()  # 배치 실행 중 시뮬레이션
        _add_files = staticmethod(lambda videos: added.extend(videos))
        _log = staticmethod(lambda msg: logs.append(msg))

    FakeApp.root.tk = types.SimpleNamespace(
        splitlist=lambda data: (split_inputs.append(data), (str(mp4),))[1]
    )
    gui_app.TranscriberApp._on_drop(FakeApp(), str(mp4))
    assert added == []
    assert split_inputs == []  # 파싱 자체도 수행하지 않는다
    assert logs == ["변환 중에는 드래그 추가가 불가합니다 — 현재 배치 종료 후 다시 시도하세요"]


def test_callback_exception_is_written_to_app_log(monkeypatch):
    """windowed exe는 stderr가 없어 Tkinter 콜백 예외가 조용히 사라진다 — app.log로 기록한다."""
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda message: logs.append(message))
    root = FakeTk()
    gui_app.install_callback_exception_logging(root)
    try:
        raise ValueError("boom")
    except ValueError as exc:
        root.report_callback_exception(type(exc), exc, exc.__traceback__)
    assert logs and "Tkinter 콜백 예외" in logs[0]
    assert "boom" in logs[0]


def test_subtitle_formats_reads_checkboxes():
    class FakeApp:
        srt_var = types.SimpleNamespace(get=lambda: True)
        smi_var = types.SimpleNamespace(get=lambda: False)

    assert gui_app.TranscriberApp._subtitle_formats(FakeApp()) == ("srt",)

    class Both(FakeApp):
        smi_var = types.SimpleNamespace(get=lambda: True)

    assert gui_app.TranscriberApp._subtitle_formats(Both()) == ("srt", "smi")

    class NoneSelected(FakeApp):
        srt_var = types.SimpleNamespace(get=lambda: False)

    assert gui_app.TranscriberApp._subtitle_formats(NoneSelected()) == ()


def test_finish_skip_subtitles_logs_written(tmp_path):
    """스킵 행 자막 생성 — 존재하는 srt는 건너뛰고 smi만 새로 기록, '자막 저장' 로그."""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    txt = tmp_path / "v.txt"
    txt.write_text("# 대화 스크립트\n[00:00:00] 안녕\n", encoding="utf-8")
    (tmp_path / "v.srt").write_text("수동 편집본", encoding="utf-8")  # srt 존재
    events: list = []

    class FakeApp:
        _finish_skip_subtitles = gui_app.TranscriberApp._finish_skip_subtitles
        _emit = staticmethod(lambda event: events.append(event))

    FakeApp._finish_skip_subtitles(FakeApp(), types.SimpleNamespace(video=video), ("srt", "smi"))
    written = [e for e in events if e[0] == "log" and "자막 저장" in e[1]]
    assert written and ".smi" in written[0][1]
    assert (tmp_path / "v.srt").read_text(encoding="utf-8") == "수동 편집본"  # 기존 파일 보존


def test_finish_skip_subtitles_all_exist_logs_skip(tmp_path):
    video = tmp_path / "v.mp4"
    txt = tmp_path / "v.txt"
    txt.write_text("# 대화 스크립트\n[00:00:00] 안녕\n", encoding="utf-8")
    (tmp_path / "v.srt").write_text("x", encoding="utf-8")
    (tmp_path / "v.smi").write_text("x", encoding="utf-8")
    events: list = []

    class FakeApp:
        _finish_skip_subtitles = gui_app.TranscriberApp._finish_skip_subtitles
        _emit = staticmethod(lambda event: events.append(event))

    FakeApp._finish_skip_subtitles(FakeApp(), types.SimpleNamespace(video=video), ("srt", "smi"))
    assert any(e[0] == "log" and "건너뜀" in e[1] for e in events)


def test_finish_skip_subtitles_oserror_logged(tmp_path):
    video = tmp_path / "v.mp4"
    txt = tmp_path / "v.txt"
    txt.write_text("# 대화 스크립트\n[00:00:00] 안녕\n", encoding="utf-8")
    (tmp_path / "v.srt").mkdir()  # 같은 이름 디렉터 → 기록 실패
    events: list = []

    class FakeApp:
        _finish_skip_subtitles = gui_app.TranscriberApp._finish_skip_subtitles
        _emit = staticmethod(lambda event: events.append(event))

    FakeApp._finish_skip_subtitles(FakeApp(), types.SimpleNamespace(video=video), ("srt",))
    assert any(e[0] == "log" and "자막 저장 실패" in e[1] for e in events)


def test_callback_exception_logging_keeps_tkinter_last_exception(monkeypatch):
    """표준 tkinter 의 sys.last_* 편의 기능과 콘솔 출력을 유지한다."""
    logs = []
    monkeypatch.setattr(gui_app, "append_app_log", lambda message: logs.append(message))
    root = FakeTk()
    gui_app.install_callback_exception_logging(root)
    try:
        raise ValueError("boom")
    except ValueError as exc:
        root.report_callback_exception(type(exc), exc, exc.__traceback__)
        assert sys.last_exc is exc
        assert sys.last_type is ValueError
    finally:
        for attr in ("last_exc", "last_type", "last_value", "last_traceback"):
            if hasattr(sys, attr):
                delattr(sys, attr)
