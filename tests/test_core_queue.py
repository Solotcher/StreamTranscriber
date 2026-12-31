"""transcriber_core 큐 판정·경로 함수 테스트 — 스킵/재변환/유니코드 경로를 핀다."""

import pytest

from transcriber_core import (
    collect_videos,
    is_complete,
    partial_path_for,
    plan_drop,
    plan_for,
    transcript_path_for,
)


def test_collect_videos_sorted_and_nonrecursive(tmp_path):
    (tmp_path / "b.mp4").write_bytes(b"x")
    (tmp_path / "a.mp4").write_bytes(b"x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "c.mp4").write_bytes(b"x")
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")
    assert collect_videos(tmp_path) == [tmp_path / "a.mp4", tmp_path / "b.mp4"]


def test_collect_videos_missing_folder_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        collect_videos(tmp_path / "없는폴더")


def test_mixed_media_inputs(tmp_path, media_files):
    sub = tmp_path / "하위 폴더"
    sub.mkdir()
    (sub / "녹음.mp3").touch()
    for name in ("원고.txt", "자막.srt", "자막.smi", "그림.jpg", "미완성.mp4.part"):
        (tmp_path / name).touch()
    files = list(reversed(media_files))
    assert collect_videos(tmp_path) == sorted(files)
    assert plan_drop([tmp_path]).videos == sorted(files)
    assert plan_drop(files).videos == files


def test_mix_17_ts_one_mp4(tmp_path):
    """직계 18개(ts 17 + mp4 1)만 이름순 수집 — 하위 폴더 영상·TXT는 제외. 폴더 드롭도 동일 결과."""
    names = ["20261231_120000_방송 녹화.ts", "STREAM.TS", "방송.TS", "z clip.ts"]
    names += [f"rec{i:02d}.ts" for i in range(13)]  # 총 ts 17개 — 한글·공백·.TS 포함
    names.append("유일한 mp4.mp4")
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    sub = tmp_path / "하위 폴더"
    sub.mkdir()
    (sub / "inner.ts").write_bytes(b"x")  # 하위 폴더 영상은 수집 대상 아님
    (tmp_path / "무관한 메모.txt").write_text("x", encoding="utf-8")
    expected = sorted(tmp_path / name for name in names)
    assert len(expected) == 18
    assert collect_videos(tmp_path) == expected
    assert plan_drop([tmp_path]).videos == expected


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


def test_failed_video_is_path_scoped(tmp_path):
    failed = tmp_path / "clip.ts"
    other = tmp_path / "other" / "clip.mp4"
    other.parent.mkdir()
    for video in (failed, other):
        video.touch()
        transcript_path_for(video).write_text("# 대화 스크립트", encoding="utf-8")
    assert plan_for(failed, frozenset({failed})) == "retranscribe"
    assert plan_for(other, frozenset({failed})) == "skip"


@pytest.mark.parametrize("ext", [".txt", ".txt.part"])
def test_existing_output_requires_exact_source(tmp_path, ext):
    import transcriber_core as core

    video = tmp_path / "방송.ts"
    video.touch()
    output = video.with_suffix(ext)
    output.write_text("# 대화 스크립트\n# 원본: 방송.mp4\n", encoding="utf-8")
    assert core.output_conflict(video)
    output.write_text("직접 작성한 내용", encoding="utf-8")
    assert core.output_conflict(video)
    output.write_text("# 대화 스크립트\n# 원본: 방송.ts\n", encoding="utf-8")
    assert not core.output_conflict(video)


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
