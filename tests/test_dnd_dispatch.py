"""tkdnd 드롭 디스패치 회귀 테스트 — 실제 Tk 루트에서 tkdnd 호출 경로를 재현한다.

tkdnd_generic.tcl:402-420 의 실제 경로(bind 스크립트 조회 → % 치환 → uplevel #0 평가)를
그대로 재현해, dnd_bind 등록 시 드롭 데이터가 콜백에 도달하는지 핀다.
표준 tkinter bind 로 되돌리면 이 테스트가 실패한다(드롭 무반응 결함의 회귀 가드).
"""

import pytest

import gui_app


def _make_root():
    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()
        root._dnd_enabled = True
        return root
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


def test_plain_bind_does_not_receive_drop_data():
    """표준 tkinter bind 는 tkdnd 치환 코드가 없어 데이터가 도달하지 않는다(원인 재현)."""
    root = _make_root()
    try:
        received = []
        root.bind("<<Drop>>", lambda event: received.append(event.data))
        _dispatch(root, r"{C:\temp\clip.mp4}")
        assert received == []
    finally:
        root.destroy()


def test_production_registration_delivers_multi_file_drop():
    """프로덕션 register_drop_target 경로로 다중 파일·이모지 경로가 그대로 전달된다."""
    root = _make_root()
    try:
        received = []
        assert gui_app.register_drop_target(root, received.append) is True
        paths = r"{C:\Videos\공백 포함 🎬 clip.mp4} {C:\Videos\b.mp4}"
        _dispatch(root, paths)
        assert len(received) == 1
        assert root.tk.splitlist(received[0]) == (
            r"C:\Videos\공백 포함 🎬 clip.mp4",
            r"C:\Videos\b.mp4",
        )
    finally:
        root.destroy()


def test_app_installs_callback_exception_logging():
    """어떤 루트로 앱을 만들어도 콜백 예외 기록기가 설치된다."""
    root = _make_root()
    try:
        gui_app.TranscriberApp(root)
        assert getattr(root.report_callback_exception, "__name__", "") == "_report_callback_exception"
    finally:
        root.destroy()
