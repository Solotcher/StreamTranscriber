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


def test_start_check_uses_gap_limit_not_fixed_60s(tmp_path):
    """사용자 버그 B안 — 시작 기준은 묵음 갭 한도(600초): 3~10분 인트로는 OK, 그 이상은 검출."""
    txt = make_txt(tmp_path, [150.0, 590.0], duration=600.0)
    ok = verify_transcript(txt, "clip", 600.0)
    assert ok.ok  # 첫 발화 150초(2.5분 인트로) — 600초 한도 내
    late = make_txt(tmp_path, [700.0, 900.0], duration=900.0)
    result = verify_transcript(late, "clip", 900.0)
    assert not result.ok and any("시작" in i for i in result.issues)  # 11.6분 인트로 → 여전 검출


def test_start_boundary_at_gap_limit(tmp_path):
    """리뷰 Important — 경계 연산자는 갭 검사(>)와 정렬: 첫 발화 정각 600초는 허용, 601초부터 검출."""
    at = make_txt(tmp_path, [600.0, 900.0], duration=900.0)
    assert verify_transcript(at, "clip", 900.0).ok  # 정각 10분 인트로도 OK
    beyond = make_txt(tmp_path, [601.0, 900.0], duration=900.0)
    r = verify_transcript(beyond, "clip", 900.0)
    assert not r.ok and any("시작" in i for i in r.issues)


def test_silence_class_checks_gated_by_audio_integrity(tmp_path):
    """사용자 버그 A안 — 확인된 무손실이면 긴 무음(갭·짧은 꼬리)은 FAIL이 아니다. 유실·미확인은 엄격."""
    # 767초 갭(1:19:59→1:32:46) + 커버리지 부족 재현 — 11-29 실측 사례의 축소판
    txt = make_txt(tmp_path, [4799.0, 5566.0, 13653.0], duration=14054.0)
    ok = verify_transcript(txt, "clip", 14054.0, audio_complete=True)
    assert ok.ok  # 무손실 확인 → 갭·커버리지·시작 검사 생략
    strict = verify_transcript(txt, "clip", 14054.0)  # 기본 False = 미확인(기존 파일 등)
    assert not strict.ok  # 엄격 유지 → 자가 치유(재변환) 경로 보존


def test_lenient_mode_still_enforces_ordering(tmp_path):
    """리뷰 Minor 4 — 구조 검사(역순)는 게이팅과 무관: audio_complete=True여도 역순은 FAIL."""
    txt = make_txt(tmp_path, [100.0, 50.0, 200.0], duration=1000.0)
    r = verify_transcript(txt, "clip", 1000.0, audio_complete=True)
    assert not r.ok and any("역순" in i for i in r.issues)
