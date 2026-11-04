"""transcriber_core 큐 판정·경로 함수 테스트 — 스킵/재변환/유니코드 경로를 핀다."""

import pytest

from transcriber_core import (
    collect_mp4s,
    is_complete,
    partial_path_for,
    plan_for,
    transcript_path_for,
)


def test_collect_mp4s_sorted_and_nonrecursive(tmp_path):
    (tmp_path / "b.mp4").write_bytes(b"x")
    (tmp_path / "a.mp4").write_bytes(b"x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "c.mp4").write_bytes(b"x")
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")
    assert collect_mp4s(tmp_path) == [tmp_path / "a.mp4", tmp_path / "b.mp4"]


def test_collect_mp4s_missing_folder_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        collect_mp4s(tmp_path / "없는폴더")


def test_transcript_and_partial_paths(tmp_path):
    video = tmp_path / "방송.mp4"
    assert transcript_path_for(video) == tmp_path / "방송.txt"
    assert partial_path_for(video) == tmp_path / "방송.txt.part"


def test_is_complete_tracks_txt_existence(tmp_path):
    video = tmp_path / "방송.mp4"
    video.write_bytes(b"x")
    assert is_complete(video) is False
    transcript_path_for(video).write_text("# 대화 스크립트", encoding="utf-8")
    assert is_complete(video) is True


def test_plan_for_transcribes_when_no_txt(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    assert plan_for(video) == "transcribe"


def test_plan_for_skips_existing_complete(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    transcript_path_for(video).write_text("# 대화 스크립트", encoding="utf-8")
    assert plan_for(video) == "skip"


def test_plan_for_retranscribes_failed_stem(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    transcript_path_for(video).write_text("# 대화 스크립트", encoding="utf-8")
    assert plan_for(video, frozenset({"clip"})) == "retranscribe"


def test_korean_and_katakana_filenames_survive(tmp_path):
    # 리터럴은 이스케이프로 고정한다 — 소스 작성 채널에서 한글/가타카나가 오염될 수 있고,
    # 실제 폴더명(제티ジェ티) 오염 사건이 있었으므로 코드포인트를 명시해 판정을 신뢰 가능하게 만든다.
    korean = "\uc81c\ud2f0\uc81c\ud2f0"  # 제티제티 (한글 4자)
    mixed = "\uc81c\ud2f0\u30b8\u30a7\u30c6\u30a3"  # 제티ジェ티 (한글+가타카나 혼용 — 실존 폴더명)
    video = tmp_path / f"{korean}.mp4"
    video.write_bytes(b"x")
    assert partial_path_for(video).name == f"{korean}.txt.part"
    video2 = tmp_path / f"{mixed}.mp4"
    video2.write_bytes(b"x")
    assert transcript_path_for(video2).name == f"{mixed}.txt"
    assert plan_for(video2) == "transcribe"
