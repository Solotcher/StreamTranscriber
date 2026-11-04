"""transcriber_core 유틸 테스트 — 영상 길이 프로브(av)의 성공/실패 경로를 핀다."""

from transcriber_core import probe_duration


def test_probe_duration_reads_tiny_mp4_metadata(tiny_mp4):
    duration = probe_duration(tiny_mp4)
    assert duration is not None
    assert 0.9 <= duration <= 1.5


def test_probe_duration_returns_none_for_non_media_file(tmp_path):
    fake = tmp_path / "fake.mp4"
    fake.write_text("그냥 텍스트", encoding="utf-8")
    assert probe_duration(fake) is None


def test_probe_duration_returns_none_for_missing_file(tmp_path):
    assert probe_duration(tmp_path / "없음.mp4") is None
