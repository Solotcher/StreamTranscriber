"""transcriber_core 엔진 래퍼 테스트 — fake 모델로 엔진 계약·취소·진행·원자적 완성을 핀다."""

import threading
import typing
from types import SimpleNamespace

from transcriber_core import (
    TranscribeConfig,
    partial_path_for,
    transcript_path_for,
    transcribe_video,
)

CONFIG = TranscribeConfig()


def seg(start: float, end: float, text: str) -> SimpleNamespace:
    """faster-whisper 세그먼트 흉내를 내는 최소 객체."""
    return SimpleNamespace(start=start, end=end, text=text)


def make_fake_model(segments, duration: float = 10.0, calls: list | None = None):
    """model.transcribe(path, **kwargs) -> (세그먼트 이터레이터, info) duck-typed fake."""

    def transcribe(path, **kwargs):
        if calls is not None:
            calls.append(kwargs)
        return iter(segments), SimpleNamespace(duration=duration)

    return SimpleNamespace(transcribe=transcribe)


def make_video(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    return video


def test_engine_receives_fixed_contract_kwargs(tmp_path):
    calls: list = []
    model = make_fake_model([seg(0.0, 1.0, "안녕")], calls=calls)
    transcribe_video(model, make_video(tmp_path), CONFIG)
    assert calls == [
        {"language": "ko", "beam_size": 5, "vad_filter": True, "condition_on_previous_text": False}
    ]


def test_happy_path_writes_txt_and_renames(tmp_path):
    video = make_video(tmp_path)
    model = make_fake_model(
        [seg(0.0, 1.0, " 안녕 "), seg(1.0, 2.0, " 반가워 "), seg(2.0, 3.0, " 또 만나 ")]
    )
    outcome = transcribe_video(model, video, CONFIG)
    txt = transcript_path_for(video)
    assert txt.is_file()
    assert not partial_path_for(video).exists()
    lines = txt.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# 대화 스크립트"
    assert "[00:00:00] 안녕" in lines
    assert "[00:00:02] 또 만나" in lines
    assert lines[-1].startswith("# 완료: 세그먼트 3개")
    assert outcome.segment_count == 3
    assert outcome.cancelled is False
    assert outcome.duration_sec == 10.0
    assert outcome.elapsed_sec >= 0
    assert outcome.subtitle_rows == ((0.0, 1.0, "안녕"), (1.0, 2.0, "반가워"), (2.0, 3.0, "또 만나"))


def test_blank_segments_are_skipped(tmp_path):
    video = make_video(tmp_path)
    model = make_fake_model([seg(0.0, 1.0, "   "), seg(1.0, 2.0, "실제 대사")])
    outcome = transcribe_video(model, video, CONFIG)
    assert outcome.segment_count == 1
    assert outcome.subtitle_rows == ((1.0, 2.0, "실제 대사"),)  # 빈 세그먼트는 수집 제외
    assert "실제 대사" in transcript_path_for(video).read_text(encoding="utf-8")


def test_progress_callback_receives_end_total_count(tmp_path):
    seen: list = []
    video = make_video(tmp_path)
    model = make_fake_model([seg(0.0, 1.0, "a"), seg(1.0, 2.0, "b"), seg(2.0, 3.0, "c")])
    transcribe_video(model, video, CONFIG, on_progress=lambda cur, total, n: seen.append((cur, total, n)))
    assert seen == [(1.0, 10.0, 1), (2.0, 10.0, 2), (3.0, 10.0, 3)]


def test_cancel_mid_stream_keeps_part_and_stops(tmp_path):
    video = make_video(tmp_path)
    cancel = threading.Event()
    seen: list = []

    def on_progress(cur, total, n):
        seen.append(n)
        if n == 1:
            cancel.set()

    model = make_fake_model([seg(0.0, 1.0, "하나"), seg(1.0, 2.0, "둘"), seg(2.0, 3.0, "셋")])
    outcome = transcribe_video(model, video, CONFIG, on_progress=on_progress, cancel_event=cancel)
    assert outcome.cancelled is True
    assert outcome.segment_count == 1
    assert outcome.subtitle_rows == ()  # 취소 시 txt·자막 모두 미생성
    assert seen == [1]
    assert not transcript_path_for(video).exists()
    assert partial_path_for(video).exists()


def test_type_hints_resolve_without_nameerror():
    """감사 Must — future annotations로 잠복한 threading 미임포트를 핀다."""
    import transcriber_core

    typing.get_type_hints(transcriber_core._write_segments)
    typing.get_type_hints(transcriber_core.transcribe_video)
