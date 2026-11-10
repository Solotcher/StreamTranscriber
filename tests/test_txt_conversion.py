"""TXT 단독 자막 변환 GUI 테스트 — 변환 루프·종료 처리·이중 실행 가드를 fake로 핀다."""

import types
from pathlib import Path

import gui_app


def make_txt_file(directory, name):
    p = directory / name
    p.write_text("# 대화 스크립트\n[00:00:00] 안녕\n", encoding="utf-8")
    return p


def test_run_txt_conversion_logs_and_finishes(tmp_path):
    """TXT 변환 루프 — 저장/건너뜀/실패를 집계해 txt_done 이벤트로 마친다."""
    t1 = make_txt_file(tmp_path, "a.txt")
    make_txt_file(tmp_path, "b.txt")
    (tmp_path / "c.txt").write_text("# 대화 스크립트\n# 완료: 세그먼트 0개\n", encoding="utf-8")  # 0세그먼트 → 건너뜀
    (tmp_path / "d.txt").mkdir()  # 디렉터 충돌 → 실패
    events: list = []

    class FakeApp:
        _run_txt_conversion = gui_app.TranscriberApp._run_txt_conversion
        _emit = staticmethod(lambda event: events.append(event))

    app = FakeApp()
    app._run_txt_conversion([t1, tmp_path / "b.txt", tmp_path / "c.txt", tmp_path / "d.txt"], ("srt",))
    assert ("txt_done", 2, 1, 1) in events  # 저장 2 / 건너뜀 1 / 실패 1
    assert any(e[0] == "log" and "자막 변환: a.txt" in e[1] for e in events)


def test_run_txt_conversion_survives_non_utf8_txt(tmp_path):
    """리뷰 파인딩 1 — 레거시(CP949 등) TXT도 워커를 죽이지 않고 실패 집계 후 정상 종료한다."""
    bad = tmp_path / "legacy.txt"
    bad.write_bytes(b"\xc7\xd1\xb1\xdb")  # CP949 '한글' — UTF-8 디코딩 실패
    events: list = []

    class FakeApp:
        _run_txt_conversion = gui_app.TranscriberApp._run_txt_conversion
        _emit = staticmethod(lambda event: events.append(event))

    app = FakeApp()
    app._run_txt_conversion([bad], ("srt", "smi"))
    assert ("txt_done", 0, 0, 1) in events  # 실패 집계 후 정상 종료 — UI 잠금 없음
    assert any(e[0] == "log" and "자막 변환 실패" in e[1] for e in events)


def test_finish_txt_conversion_unlocks_and_summarizes():
    events: list = []
    locks: list = []
    button_states: list = []

    class FakeApp:
        _finish_txt_conversion = gui_app.TranscriberApp._finish_txt_conversion
        _set_editing_enabled = staticmethod(lambda enabled: locks.append(enabled))
        _log = staticmethod(lambda msg: events.append(("log", msg)))
        start_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))
        txt_file_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))
        txt_folder_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))

    app = FakeApp()
    app.worker = object()  # 변환 실행 중 시뮬레이션
    app._finish_txt_conversion(2, 1, 1)
    assert app.worker is None
    assert locks == [True]
    assert button_states == ["normal"] * 3
    assert any("TXT 자막 변환 완료 — 저장 2 / 건너뜀 1 / 실패 1" in e[1] for e in events if e[0] == "log")


def test_start_txt_conversion_guard_logs_and_does_not_spawn(monkeypatch):
    """이미 실행 중이면 로그 1줄을 남기고 스레드를 기동하지 않는다."""
    events: list = []
    locks: list = []
    created: list = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None):
            created.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(gui_app.threading, "Thread", FakeThread)

    class FakeApp:
        worker = object()  # 이미 실행 중
        _start_txt_conversion = gui_app.TranscriberApp._start_txt_conversion
        _log = staticmethod(lambda msg: events.append(("log", msg)))
        _set_editing_enabled = staticmethod(lambda enabled: locks.append(enabled))
        start_btn = types.SimpleNamespace(configure=lambda **kw: None)
        txt_file_btn = types.SimpleNamespace(configure=lambda **kw: None)
        txt_folder_btn = types.SimpleNamespace(configure=lambda **kw: None)

    app = FakeApp()
    app._start_txt_conversion([Path("a.txt")], ("srt",))
    assert any(e[0] == "log" and "다른 작업 진행 중" in e[1] for e in events)
    assert created == []  # 스레드 미기동
    assert locks == []  # 잠금도 걸지 않는다


def test_start_txt_conversion_spawns_worker_and_locks(monkeypatch):
    """정상 기동 — 잠금(편집+시작+TXT 버튼) 후 워커 스레드에 (txts, formats)를 전달한다."""
    events: list = []
    locks: list = []
    created: list = []
    button_states: list = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None):
            created.append((target, args, daemon))

        def start(self):
            pass

    monkeypatch.setattr(gui_app.threading, "Thread", FakeThread)

    class FakeApp:
        worker = None
        _start_txt_conversion = gui_app.TranscriberApp._start_txt_conversion
        _run_txt_conversion = staticmethod(lambda *args: None)  # 스레드 target 조회만 검증
        _log = staticmethod(lambda msg: events.append(("log", msg)))
        _set_editing_enabled = staticmethod(lambda enabled: locks.append(enabled))
        start_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))
        txt_file_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))
        txt_folder_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))

    txts = [Path("a.txt"), Path("b.txt")]
    app = FakeApp()
    app._start_txt_conversion(txts, ("srt", "smi"))
    assert locks == [False]  # 편집 잠금
    assert button_states == ["disabled"] * 3  # 시작 + TXT 버튼 2개
    assert created and created[0][1] == (txts, ("srt", "smi"))  # 워커 인자 전달
    assert app.worker is not None
