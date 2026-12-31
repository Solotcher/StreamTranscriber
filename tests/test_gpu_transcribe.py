"""transcribe_video_gpu 통합 테스트 — 하위 단계는 monkeypatch stub, 파일 시스템 계약을 핀다."""

import json
import threading
from pathlib import Path

import pytest

from transcriber_core import (
    TranscribeOutcome,
    partial_path_for,
    transcript_path_for,
    verify_transcript,
)
from whisper_cpp_engine import transcribe_video_gpu


def make_video(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    return video


def patch_happy_engine(monkeypatch, tmp_path, segments):
    import whisper_cpp_engine as eng

    def fake_extract(video, out_wav, cancel_event=None):
        out_wav.write_bytes(b"RIFF")
        return 10.0, True

    def fake_download(url, dest, expected_size, on_progress=None, cancel_event=None, fetcher=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"m")

    def fake_run(cli, args, on_progress=None, cancel_event=None, popen_factory=None, stall_timeout_sec=600):
        prefix = args[args.index("-of") + 1]
        payload = {"transcription": [
            {"offsets": {"from": int(s * 1000), "to": int((s + 1) * 1000)}, "text": f" {t} "}
            for s, t in segments
        ]}
        with open(prefix + ".json", "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        return prefix + ".json"

    monkeypatch.setattr(eng, "models_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(eng, "extract_audio_to_wav", fake_extract)
    monkeypatch.setattr(eng, "download_model", fake_download)
    monkeypatch.setattr(eng, "run_whisper_cli", fake_run)


def test_happy_path_writes_same_format_txt(tmp_path, monkeypatch):
    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕"), (1.0, "반가워")])
    video = make_video(tmp_path)
    outcome = transcribe_video_gpu(video, "large-v3-q5_0", "ko", "cli")
    assert isinstance(outcome, TranscribeOutcome) and not outcome.cancelled
    assert outcome.segment_count == 2
    txt = transcript_path_for(video)
    lines = txt.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# 대화 스크립트"
    assert "[00:00:00] 안녕" in lines
    assert "[00:00:01] 반가워" in lines
    assert lines[-1].startswith("# 완료: 세그먼트 2개")
    assert not partial_path_for(video).exists()
    assert outcome.subtitle_rows == ((0.0, 1.0, "안녕"), (1.0, 2.0, "반가워"))


def test_cancel_leaves_part_and_no_txt(tmp_path, monkeypatch):
    import whisper_cpp_engine as eng

    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])

    def fake_run_cancel(*args, **kwargs):
        raise eng.VulkanCancelledError("취소")

    monkeypatch.setattr(eng, "run_whisper_cli", fake_run_cancel)
    video = make_video(tmp_path)
    outcome = transcribe_video_gpu(video, "large-v3-q5_0", "ko", "cli")
    assert outcome.cancelled
    assert partial_path_for(video).exists()
    assert not transcript_path_for(video).exists()


@pytest.mark.parametrize("stage", ["extract", "cli"])
def test_ts_cancel_cleanup(tmp_path, monkeypatch, stage):
    import whisper_cpp_engine as eng

    video = tmp_path / "긴 방송.ts"
    video.touch()
    stop = threading.Event()
    created = []

    def extract(src, wav, cancel_event=None):
        created.append(wav)
        wav.write_bytes(b"RIFF")
        if stage == "extract":
            stop.set()
            if cancel_event is not None and cancel_event.is_set():
                raise KeyboardInterrupt("오디오 추출 취소")
        return 2.0, True

    def run(cli, args, **kwargs):
        assert stage == "cli", "추출 취소 뒤에는 CLI를 실행하면 안 됨"
        assert Path(args[args.index("-f") + 1]).is_file()
        stop.set()
        raise eng.VulkanCancelledError("취소")

    monkeypatch.setattr(eng, "extract_audio_to_wav", extract)
    monkeypatch.setattr(eng, "_ensure_model", lambda *args: None)
    monkeypatch.setattr(eng, "run_whisper_cli", run)
    outcome = transcribe_video_gpu(video, "large-v3-q5_0", "ko", "cli", cancel_event=stop)
    assert outcome.cancelled and partial_path_for(video).is_file()
    assert not transcript_path_for(video).exists()
    assert len(created) == 1 and not created[0].parent.exists()


def test_engine_error_propagates(tmp_path, monkeypatch):
    import whisper_cpp_engine as eng

    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])

    def fake_run_fail(*args, **kwargs):
        raise eng.VulkanTranscribeError("정지 감시")

    monkeypatch.setattr(eng, "run_whisper_cli", fake_run_fail)
    with pytest.raises(eng.VulkanTranscribeError):
        transcribe_video_gpu(make_video(tmp_path), "large-v3-q5_0", "ko", "cli")


def test_download_failure_becomes_vulkan_error_for_auto_fallback(tmp_path, monkeypatch):
    """리뷰 파인딩 1 — ModelDownloadError도 VulkanTranscribeError로 분류돼야 자동 폴백이 작동한다."""
    import whisper_cpp_engine as eng

    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])

    def fake_download_fail(url, dest, expected_size, on_progress=None, cancel_event=None, fetcher=None):
        raise eng.ModelDownloadError("다운로드 크기 불일치")

    monkeypatch.setattr(eng, "download_model", fake_download_fail)
    with pytest.raises(eng.VulkanTranscribeError, match="다운로드 크기 불일치"):
        transcribe_video_gpu(make_video(tmp_path), "large-v3-q5_0", "ko", "cli")


def test_corrupt_json_becomes_vulkan_error(tmp_path, monkeypatch):
    """리뷰 파인딩 1 — CLI JSON 손상도 VulkanTranscribeError로 분류된다."""
    import whisper_cpp_engine as eng

    def fake_run_corrupt(cli, args, **kwargs):
        prefix = args[args.index("-of") + 1]
        with open(prefix + ".json", "w", encoding="utf-8") as fh:
            fh.write("{not json")
        return prefix + ".json"

    monkeypatch.setattr(eng, "extract_audio_to_wav", lambda v, w, **kwargs: (10.0, True))
    monkeypatch.setattr(eng, "download_model", lambda *a, **k: None)
    monkeypatch.setattr(eng, "run_whisper_cli", fake_run_corrupt)
    with pytest.raises(eng.VulkanTranscribeError):
        transcribe_video_gpu(make_video(tmp_path), "large-v3-q5_0", "ko", "cli")


def test_popen_oserror_becomes_vulkan_error(tmp_path):
    """리뷰 파인딩 1 — exe 손상 등 기동 OSError도 VulkanTranscribeError로 분류된다."""
    import whisper_cpp_engine as eng

    def broken_factory(*args, **kwargs):
        raise OSError("손상된 실행 파일")

    with pytest.raises(eng.VulkanTranscribeError, match="기동 실패"):
        eng.run_whisper_cli("cli", ["-of", "x"], popen_factory=broken_factory, stall_timeout_sec=5)


def test_cancel_during_download_reports_cancelled(tmp_path, monkeypatch):
    """리뷰 파인딩 2 — 다운로드 중 취소는 '실패'가 아니라 취소 계약(.part 보존)으로 처리된다."""
    import whisper_cpp_engine as eng

    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])
    cancel = threading.Event()
    cancel.set()

    def fake_download_cancel(url, dest, expected_size, on_progress=None, cancel_event=None, fetcher=None):
        raise eng.ModelDownloadError("다운로드 실패: KeyboardInterrupt: 다운로드 취소 요청")

    monkeypatch.setattr(eng, "download_model", fake_download_cancel)
    video = make_video(tmp_path)
    outcome = transcribe_video_gpu(video, "large-v3-q5_0", "ko", "cli", cancel_event=cancel)
    assert outcome.cancelled
    assert partial_path_for(video).exists()
    assert not transcript_path_for(video).exists()


def test_invalid_utf8_json_completes_with_replacement(tmp_path, monkeypatch):
    """whisper-cli가 CJK 코드포인트를 세그먼트 경계에서 쪼개면 JSON에 무효 UTF-8 바이트가 남는다
    (whisper.cpp #1798류 — v1.9.5 수정은 full-JSON tokens 배열에만 적용).

    엔진 출력은 신뢰할 수 없는 바이트다: strict 읽기의 UnicodeDecodeError로 작업 전체가
    실패하는 대신, replace 디코딩으로 TXT를 완성해야 한다(손실은 해당 세그먼트 글자 일부뿐).
    """
    import whisper_cpp_engine as eng

    def fake_run_invalid_utf8(cli, args, **kwargs):
        prefix = args[args.index("-of") + 1]
        # \xec\x95\x88\xeb\x85\x95 = "안녕" / \xff\xec: 유효 UTF-8이 아닌 바이트 (실패 형태 재현)
        payload = (
            b'{"transcription": ['
            b'{"offsets": {"from": 0, "to": 1000}, "text": "\xec\x95\x88\xeb\x85\x95"},'
            b'{"offsets": {"from": 1000, "to": 2000}, "text": " \xff\xec\xb4\xa9"}'
            b"]}"
        )
        with open(prefix + ".json", "wb") as fh:
            fh.write(payload)
        return prefix + ".json"

    monkeypatch.setattr(eng, "extract_audio_to_wav", lambda v, w, **kwargs: (10.0, True))
    monkeypatch.setattr(eng, "download_model", lambda *a, **k: None)
    monkeypatch.setattr(eng, "run_whisper_cli", fake_run_invalid_utf8)
    video = make_video(tmp_path)
    outcome = transcribe_video_gpu(video, "large-v3-q5_0", "ko", "cli")
    assert not outcome.cancelled
    assert outcome.segment_count == 2
    txt = transcript_path_for(video)
    lines = txt.read_text(encoding="utf-8").splitlines()
    assert "[00:00:00] 안녕" in lines
    # 무효 바이트는 치환 문자로 남지만 파일은 유효 UTF-8로 완성된다
    assert any("\ufffd" in line for line in lines)
    verify = verify_transcript(txt, video.stem, outcome.duration_sec)
    assert verify.ok


def test_app_log_appends_messages(tmp_path, monkeypatch):
    """GUI 로그가 파일로 남지 않아 오류 원문을 확인할 수 없었다 — 앱 로그 파일 계약."""
    import whisper_cpp_engine as eng

    monkeypatch.setattr(eng, "models_cache_dir", lambda: tmp_path)
    eng.append_app_log("첫째 줄")
    eng.append_app_log("둘째 줄 — UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff")
    log_file = tmp_path / "app.log"
    content = log_file.read_text(encoding="utf-8")
    assert "첫째 줄" in content
    assert "UnicodeDecodeError" in content
    assert content.count("\n") >= 2


def test_crash_hook_writes_uncaught_exception(tmp_path, monkeypatch):
    """미처리 예외(워커 밖 크래시)도 app.log에 남아야 한다 — 실패/에러 로깅 기능의 마지막 구멍."""
    import whisper_cpp_engine as eng

    monkeypatch.setattr(eng, "models_cache_dir", lambda: tmp_path)
    try:
        raise ValueError("크래시 원문")
    except ValueError as exc:
        eng._crash_hook(type(exc), exc, exc.__traceback__)
    content = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "ValueError" in content
    assert "크래시 원문" in content


def test_install_wires_system_and_threading_hooks(monkeypatch):
    """install_crash_logging이 시스템·스레드 훅을 모두 설치하고 원복 가능해야 한다."""
    import sys
    import tempfile
    import threading
    from pathlib import Path

    import whisper_cpp_engine as eng

    monkeypatch.setattr(eng, "models_cache_dir", lambda: Path(tempfile.mkdtemp(prefix="st-crash-")))
    saved_sys, saved_thread = sys.excepthook, threading.excepthook
    try:
        eng.install_crash_logging()
        assert sys.excepthook is eng._crash_hook
        assert threading.excepthook is not saved_thread
    finally:
        sys.excepthook, threading.excepthook = saved_sys, saved_thread


def test_threading_crash_hook_unpacks_args(tmp_path, monkeypatch):
    """threading.excepthook은 args 네임스페이스를 받는다 — 풀어서 동일하게 기록한다."""
    import threading
    import types

    import whisper_cpp_engine as eng

    monkeypatch.setattr(eng, "models_cache_dir", lambda: tmp_path)
    try:
        raise RuntimeError("스레드 크래시")
    except RuntimeError as exc:
        args = types.SimpleNamespace(
            exc_type=type(exc), exc_value=exc, exc_traceback=exc.__traceback__, thread=threading.current_thread()
        )
        eng._threading_crash_hook(args)
    content = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "스레드 크래시" in content


def test_temp_wav_is_cleaned_up(tmp_path, monkeypatch):
    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])
    import whisper_cpp_engine as eng
    created: list = []
    real_extract = eng.extract_audio_to_wav

    def spy_extract(video, out_wav, **kwargs):
        created.append(out_wav.parent)
        return real_extract(video, out_wav, **kwargs)

    monkeypatch.setattr(eng, "extract_audio_to_wav", spy_extract)
    transcribe_video_gpu(make_video(tmp_path), "large-v3-q5_0", "ko", "cli")
    assert len(created) == 1 and not created[0].exists()
