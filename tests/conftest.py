"""tests 공유 픽스처 — av로 1초짜리 mp4를 생성해 프로브 테스트에 쓴다 (외부 ffmpeg 불요)."""

import tkinter as tk

import gui_app
import pytest


def make_studio_root(prefer_dnd: bool = True, require_dnd: bool = False):
    """create_root 헬퍼 — 일시 TclError를 1회 재생성으로 흡수한다(리뷰 Important).

    require_dnd=True면 DnD 폴백(_dnd_enabled=False, 제품이 예외를 삼키는 경로)도 일시
    실패로 보고 1회 재생성한다. 폴백 자체가 정답인 테스트(DnD 차단 시나리오)는
    require_dnd=False로 두어 폴백 결과를 그대로 받는다. 2회 모두 실패하면 TclError 전파.
    """
    root = None
    for _ in range(2):
        try:
            root = gui_app.create_root(prefer_dnd=prefer_dnd)
        except tk.TclError:
            continue
        if not require_dnd or getattr(root, "_dnd_enabled", False):
            return root
        root.destroy()
    raise tk.TclError("tk 일시 실패가 재시도 후에도 지속")


def make_tk_root(root_factory=tk.Tk):
    """실루트 생성 헬퍼 — Tk 라이브러리 파일이 백신·인덱서에 의해 일시적으로 읽히지 않아
    tk.Tk()가 TclError를 내는 환경 결함(2026-11-19 실증, 변경 전 커밋에서도 재현)을
    1회 재시도로 흡수한다. 정적 회귀는 재시도에도 실패해 그대로 보고된다."""
    try:
        return root_factory()
    except tk.TclError:
        return root_factory()


@pytest.fixture
def media_files(tmp_path):
    """등록 계약의 21종. 실제 디코딩은 오디오 추출 테스트에서 검증한다."""
    extensions = "mp4 TS MKV mov avi WebM flv m4v mts m2ts mpg mpeg WMV mp3 WAV m4a aac flac ogg Opus wma"
    paths = [tmp_path / f"방송 {i:02d}.{ext}" for i, ext in enumerate(extensions.split())]
    for path in paths:
        path.touch()
    return paths


@pytest.fixture(scope="session")
def tiny_mp4(tmp_path_factory):
    """64x64 검정 프레임 10개(1초, 비디오 전용) mp4 — 프로브 메타데이터 검증용."""
    import av

    path = tmp_path_factory.mktemp("media") / "tiny.mp4"
    with av.open(str(path), "w") as container:
        stream = container.add_stream("libx264", rate=10)
        stream.width = 64
        stream.height = 64
        stream.pix_fmt = "yuv420p"
        for _ in range(10):
            for packet in stream.encode(av.VideoFrame(64, 64, "yuv420p")):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return path
