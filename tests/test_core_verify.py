"""transcriber_core 검증기 테스트 — 설계 §7의 무결성 항목 전부를 핀다."""

from pathlib import Path

from transcriber_core import (
    build_footer,
    build_header,
    format_segment,
    verify_transcript,
)


def make_txt(
    tmp_path: Path,
    segments: list[float],
    duration: float | None = 400.0,
    footer_count: int | None = None,
    part: bool = False,
    video_name: str = "clip.mp4",
    raw_bytes: bytes | None = None,
) -> Path:
    """검증 대상 txt를 만든다. segments는 세그먼트 시작 초 목록."""
    txt = tmp_path / "clip.txt"
    if raw_bytes is not None:
        txt.write_bytes(raw_bytes)
    else:
        lines = [build_header(video_name, "large-v3", "ko", "int8"), ""]
        lines += [format_segment(start, f"대화 {i}") for i, start in enumerate(segments, 1)]
        count = footer_count if footer_count is not None else len(segments)
        lines += ["", build_footer(count, 60.0)]
        txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if part:
        txt.with_suffix(".txt.part").write_text("", encoding="utf-8")
    return txt


def test_valid_transcript_passes_all_checks(tmp_path):
    result = verify_transcript(make_txt(tmp_path, [1.0, 30.0, 100.0]), "clip", 400.0)
    assert result.ok is True
    assert result.issues == []


def test_footer_count_mismatch_fails(tmp_path):
    txt = make_txt(tmp_path, [1.0, 30.0, 100.0], footer_count=5)
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any("푸터" in issue for issue in result.issues)


def test_descending_timestamps_fail(tmp_path):
    txt = make_txt(tmp_path, [50.0, 30.0, 100.0])
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any("역순" in issue for issue in result.issues)


def test_start_beyond_one_minute_fails(tmp_path):
    txt = make_txt(tmp_path, [65.0, 100.0])
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any("시작" in issue for issue in result.issues)


def test_coverage_shortfall_fails(tmp_path):
    txt = make_txt(tmp_path, [1.0, 100.0])
    result = verify_transcript(txt, "clip", 1000.0)
    assert result.ok is False
    assert any("커버리지" in issue for issue in result.issues)


def test_silence_gap_over_ten_minutes_fails(tmp_path):
    txt = make_txt(tmp_path, [1.0, 602.0, 700.0])
    result = verify_transcript(txt, "clip", 800.0)
    assert result.ok is False
    assert any("갭" in issue for issue in result.issues)


def test_part_file_left_behind_fails(tmp_path):
    txt = make_txt(tmp_path, [1.0, 30.0, 100.0], part=True)
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any(".part" in issue for issue in result.issues)


def test_none_duration_skips_coverage_and_gap_checks(tmp_path):
    txt = make_txt(tmp_path, [1.0, 700.0, 701.0])
    result = verify_transcript(txt, "clip", None)
    assert result.ok is True


def test_short_duration_skips_coverage_check(tmp_path):
    txt = make_txt(tmp_path, [1.0, 5.0])
    result = verify_transcript(txt, "clip", 17.0)
    assert result.ok is True


def test_broken_utf8_bytes_fail(tmp_path):
    txt = make_txt(tmp_path, [], raw_bytes=b"\xff\xfe\x00")
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any("읽기 실패" in issue for issue in result.issues)


def test_header_wrong_source_name_fails(tmp_path):
    txt = make_txt(tmp_path, [1.0, 30.0, 100.0], video_name="other.mp4")
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any("헤더" in issue for issue in result.issues)


def test_zero_segments_with_real_duration_fails(tmp_path):
    """무음/오디오 유실 영상 — 세그먼트 0개짜리 txt가 '검증 OK'를 받으면 거짓 양성이다."""
    txt = make_txt(tmp_path, [])
    result = verify_transcript(txt, "clip", 400.0)
    assert result.ok is False
    assert any("세그먼트 없음" in issue for issue in result.issues)


def test_start_check_relative_to_leading_silence(tmp_path):
    """사용자 버그 — 초반 무음이 길면 시작 기준도 그만큼 뒤로 밀린다."""
    txt = make_txt(tmp_path, [150.0, 590.0], duration=600.0)
    ok = verify_transcript(txt, "clip", 600.0, lead_in_sec=150.0)
    assert ok.ok  # 첫 발화 150초는 무음 기준 여유 60초 안
    late = verify_transcript(txt, "clip", 600.0, lead_in_sec=80.0)
    assert not late.ok and any("시작" in issue for issue in late.issues)  # 150 ≥ 80+60 → 실제 지연은 여전 검출
    start_issue = [i for i in late.issues if "시작" in i][0]
    assert "00:02:20" in start_issue  # 리뷰 Minor — 문구가 실제 판정 기준(60+lead_in=140초)을 표시
