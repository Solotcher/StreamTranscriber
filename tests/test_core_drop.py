"""plan_drop 분류 테스트 — MP4·TS/폴더/기타 파일/대소문자/빈 입력."""

from transcriber_core import plan_drop


def make_mp4(tmp_path, name="clip.mp4"):
    p = tmp_path / name
    p.write_bytes(b"x")
    return p


def test_mp4_files_go_to_videos(tmp_path):
    plan = plan_drop([make_mp4(tmp_path, "a.mp4")])
    assert [p.name for p in plan.videos] == ["a.mp4"]
    assert plan.excluded == []


def test_uppercase_mp4_included(tmp_path):
    plan = plan_drop([make_mp4(tmp_path, "B.MP4")])
    assert [p.name for p in plan.videos] == ["B.MP4"]


def test_ts_files_go_to_videos(tmp_path):
    plan = plan_drop([make_mp4(tmp_path, "c.ts"), make_mp4(tmp_path, "D.TS")])
    assert [p.name for p in plan.videos] == ["c.ts", "D.TS"]  # 입력 순서 유지, 대소문자 무관


def test_folder_expands_to_inner_mp4s(tmp_path):
    folder = tmp_path / "show"
    folder.mkdir()
    make_mp4(folder, "e1.mp4")
    make_mp4(folder, "e2.mp4")
    (folder / "note.txt").write_text("x")
    plan = plan_drop([folder])
    assert sorted(p.name for p in plan.videos) == ["e1.mp4", "e2.mp4"]
    assert plan.excluded == []


def test_non_mp4_files_excluded_with_names(tmp_path):
    txt = tmp_path / "n.txt"
    txt.write_text("x")
    plan = plan_drop([txt])
    assert plan.videos == []
    assert plan.excluded == ["n.txt"]


def test_mixed_drop_keeps_order_and_reports_excluded(tmp_path):
    folder = tmp_path / "d"
    folder.mkdir()
    (folder / "inner.mp4").write_bytes(b"x")
    mp4 = make_mp4(tmp_path, "top.mp4")
    png = tmp_path / "img.png"
    png.write_bytes(b"x")
    plan = plan_drop([mp4, folder, png])
    assert [p.name for p in plan.videos] == ["top.mp4", "inner.mp4"]
    assert plan.excluded == ["img.png"]


def test_empty_folder_is_reported_excluded(tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    plan = plan_drop([folder])
    assert plan.videos == []
    assert plan.excluded == ["empty"]


def test_empty_drop_is_empty_plan():
    plan = plan_drop([])
    assert plan.videos == [] and plan.excluded == []
