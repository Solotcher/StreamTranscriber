"""tests 공유 픽스처 — av로 1초짜리 mp4를 생성해 프로브 테스트에 쓴다 (외부 ffmpeg 불요)."""

import tkinter as tk

import pytest


def make_tk_root(root_factory=tk.Tk):
    """실루트 생성 헬퍼 — Tk 라이브러리 파일이 백신·인덱서에 의해 일시적으로 읽히지 않아
    tk.Tk()가 TclError를 내는 환경 결함(2026-11-19 실증, 변경 전 커밋에서도 재현)을
    1회 재시도로 흡수한다. 정적 회귀는 재시도에도 실패해 그대로 보고된다."""
    try:
        return root_factory()
    except tk.TclError:
        return root_factory()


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
