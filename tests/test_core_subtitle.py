"""SRT/SMI 포매터·TXT 파서·종료 추정·파일 기록 테스트."""

from pathlib import Path

import pytest

from transcriber_core import (
    format_smi,
    format_srt,
    format_srt_timestamp,
    generate_subtitles_from_txt,
    infer_ends,
    parse_txt_segments,
    write_subtitles,
)


def make_txt(tmp_path, lines):
    txt = tmp_path / "v.txt"
    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return txt


def test_srt_timestamp_uses_comma_millis():
    assert format_srt_timestamp(0) == "00:00:00,000"
    assert format_srt_timestamp(3661.5) == "01:01:01,500"


def test_format_srt_numbered_blocks():
    srt = format_srt([(0.0, 2.0, "안녕"), (2.5, 4.0, "반가워")])
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,000\n안녕\n\n2\n")
    assert "00:00:02,500 --> 00:00:04,000\n반가워" in srt


def test_format_smi_sync_millis_and_blank_close():
    smi = format_smi([(1.0, 3.0, "안녕")], title="v.mp4")
    assert smi.startswith("<SAMI>")
    assert "KRCC" in smi
    assert '<SYNC Start=1000><P Class=KRCC>안녕</P></SYNC>' in smi
    assert '<SYNC Start=3000><P Class=KRCC>&nbsp;</P></SYNC>' in smi  # 종료 표시
    assert smi.rstrip().endswith("</SAMI>")


def test_parse_txt_segments_skips_hash_lines(tmp_path):
    txt = make_txt(tmp_path, ["# 대화 스크립트", "# 원본: v.mp4", "",
                              "[00:01:01] 안녕", "비매칭 줄", "# 완료: 세그먼트 1개, 소요 8초"])
    assert parse_txt_segments(txt) == [(61.0, "안녕")]


def test_infer_ends_next_start_with_min_1s():
    rows = [(0.0, "a"), (0.5, "b")]  # 같은 초 바닥 — 최소 1초 보장
    assert infer_ends(rows, None) == [(0.0, 1.0, "a"), (0.5, 3.5, "b")]


def test_infer_ends_last_uses_duration_when_valid():
    rows = [(0.0, "a"), (10.0, "b")]
    assert infer_ends(rows, 100.0)[-1] == (10.0, 100.0, "b")
    assert infer_ends(rows, 5.0)[-1] == (10.0, 13.0, "b")  # duration이 시작보다 짧으면 +3초


def test_write_subtitles_srt_utf8_and_smi_bom(tmp_path):
    video = tmp_path / "v.mp4"
    rows = [(0.0, 2.0, "안녕")]
    paths = write_subtitles(video, rows, ("srt", "smi"))
    assert [p.suffix for p in paths] == [".srt", ".smi"]
    srt_bytes = (tmp_path / "v.srt").read_bytes()
    assert not srt_bytes.startswith(b"\xef\xbb\xbf")  # SRT는 BOM 없음
    assert (tmp_path / "v.smi").read_bytes().startswith(b"\xef\xbb\xbf")  # SMI는 BOM


def test_write_subtitles_oserror_propagates(tmp_path):
    (tmp_path / "v.srt").mkdir()  # 같은 이름 디렉터 → 기록 실패
    with pytest.raises(OSError):
        write_subtitles(tmp_path / "v.mp4", [(0.0, 2.0, "x")], ("srt",))


def test_generate_subtitles_from_txt_skips_existing(tmp_path):
    video = tmp_path / "v.mp4"
    make_txt(tmp_path, ["# 대화 스크립트", "[00:00:00] 안녕"])
    (tmp_path / "v.srt").write_text("수동 편집본", encoding="utf-8")
    paths = generate_subtitles_from_txt(tmp_path / "v.txt", video, ("srt", "smi"), 100.0)
    assert [p.suffix for p in paths] == [".smi"]  # 기존 srt는 건너뜀(수동 편집 보호)
    assert (tmp_path / "v.srt").read_text(encoding="utf-8") == "수동 편집본"


def test_generate_subtitles_from_txt_all_exist_returns_empty(tmp_path):
    video = tmp_path / "v.mp4"
    make_txt(tmp_path, ["# 대화 스크립트", "[00:00:00] 안녕"])
    (tmp_path / "v.srt").write_text("x", encoding="utf-8")
    (tmp_path / "v.smi").write_text("x", encoding="utf-8")
    assert generate_subtitles_from_txt(tmp_path / "v.txt", video, ("srt", "smi"), None) == []


def test_generate_subtitles_from_txt_zero_segments_writes_nothing(tmp_path):
    """리뷰 파인딩 1 — 세그먼트 0개(무음/음악) TXT는 빈 자막 파일을 만들지 않는다."""
    video = tmp_path / "v.mp4"
    make_txt(tmp_path, ["# 대화 스크립트", "# 원본: v.mp4", "", "# 완료: 세그먼트 0개, 소요 8초"])
    assert generate_subtitles_from_txt(tmp_path / "v.txt", video, ("srt", "smi"), 100.0) == []
    assert not (tmp_path / "v.srt").exists()
    assert not (tmp_path / "v.smi").exists()


def test_collect_txts_sorted_nonrecursive_and_filters(tmp_path):
    from transcriber_core import collect_txts

    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_text("x", encoding="utf-8")
    (tmp_path / "b.txt").write_text("x", encoding="utf-8")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / "v.txt.part").write_text("x", encoding="utf-8")
    (tmp_path / "v.srt").write_text("x", encoding="utf-8")
    (tmp_path / "v.smi").write_text("x", encoding="utf-8")
    (tmp_path / "dir.txt").mkdir()  # 같은 이름 디렉터는 제외
    assert [p.name for p in collect_txts(tmp_path)] == ["a.txt", "b.txt"]
    with pytest.raises(FileNotFoundError):
        collect_txts(tmp_path / "없는폴더")


def test_format_smi_escapes_html_in_text():
    """리뷰 파인딩 2 — 자막 텍스트의 <, & 는 SAMI 파서가 깨지지 않게 이스케이프한다."""
    smi = format_smi([(0.0, 2.0, "A&B <테스트>")])
    body = smi.split("<BODY>", 1)[1]
    amp_entity = "&" + "amp;"  # 개체를 소스에 직접 쓰지 않는다(전송 채널 디코딩 회피)
    lt_entity = "&" + "lt;"
    assert amp_entity in body and lt_entity in body
    assert "A&B <테스트>" not in body  # 원문 직삽입은 SAMI를 깨뜨린다
