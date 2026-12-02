"""whisper_cpp_engine CLI 어댑터 테스트 — stub Popen으로 진행·취소·정지·실패를 핀다.

정지 감시 테스트는 "프로세스가 살아 있지만 파이프 출력이 없는" 상황을 재현해야 하므로
blocking stderr 스텁을 사용한다(빈 iterable은 즉시 EOF라 stall과 다른 상황).
"""

import threading

import pytest

from whisper_cpp_engine import (
    VulkanCancelledError,
    VulkanTranscribeError,
    build_cli_args,
    run_whisper_cli,
)


def _blocked_stderr():
    """끝없이 열려 있고 아무 라인도 내지 않는 stderr — 실제 행(hang) 재현."""
    event = threading.Event()
    event.wait()  # 영구 대기
    yield b""  # 도달 불가 — 타입 일치용


class StubProc:
    def __init__(self, stderr_lines=None, returncode=0, blocking=False):
        self.stderr = _blocked_stderr() if blocking else iter(stderr_lines or [])
        self.stdout = iter(())
        self.returncode = None
        self._rc = returncode
        self.killed = False

    def kill(self):
        self.killed = True
        self.returncode = self._rc if self._rc else 1

    def wait(self, timeout=None):
        return self.returncode if self.returncode is not None else self._rc


def make_factory(stderr_lines=None, returncode=0, writes_json=False, json_path=None, blocking=False):
    def factory(*pos_args, **kwargs):
        if writes_json and json_path is not None:
            json_path.parent.mkdir(parents=True, exist_ok=True)
            json_path.write_text("{}", encoding="utf-8")
        return StubProc(stderr_lines, returncode, blocking)

    return factory


def test_build_cli_args_exact_flags():
    """2026-12-02 — silero VAD가 노래·캐릭터 비트 구간을 게이트해 대화를 유실(실측) → VAD 제거."""
    args = build_cli_args(
        model=r"C:\m\ggml-large-v3-q5_0.bin", wav=r"C:\t\audio.wav",
        out_prefix=r"C:\t\out",
    )
    assert args[:2] == ["-m", r"C:\m\ggml-large-v3-q5_0.bin"]
    assert args[2:4] == ["-f", r"C:\t\audio.wav"]
    assert args[4:10] == ["-l", "ko", "-bs", "5", "-mc", "0"]
    assert "--vad" not in args and "-vm" not in args and "--vad-model" not in args  # 유실 원인 제거
    assert args[args.index("-of") + 1] == r"C:\t\out"
    assert "-pp" in args and "-oj" in args


def test_progress_lines_call_on_progress(tmp_path):
    calls = []
    json_path = tmp_path / "out.json"
    f = make_factory(
        ["x: progress =  10%\n", "y: progress =  50%\n"],
        returncode=0, writes_json=True, json_path=json_path,
    )
    result = run_whisper_cli(
        "cli", ["-of", str(tmp_path / "out")], on_progress=calls.append,
        popen_factory=f, stall_timeout_sec=5,
    )
    assert calls == [10, 50]
    assert result == json_path


def test_cancel_kills_and_raises_cancelled(tmp_path):
    cancel = threading.Event()
    cancel.set()
    f = make_factory(blocking=True)  # 살아 있지만 무출력 — 취소는 루프에서 즉시 감지
    with pytest.raises(VulkanCancelledError):
        run_whisper_cli(
            "cli", ["-of", str(tmp_path / "out")], cancel_event=cancel,
            popen_factory=f, stall_timeout_sec=5,
        )


def test_stall_kills_and_raises_transcribe_error(tmp_path):
    f = make_factory(blocking=True)
    with pytest.raises(VulkanTranscribeError, match="정지 감시"):
        run_whisper_cli(
            "cli", ["-of", str(tmp_path / "out")], popen_factory=f, stall_timeout_sec=1,
        )


def test_nonzero_return_without_json_raises_with_stderr_tail(tmp_path):
    f = make_factory(["error: model file not found\n"], returncode=3)
    with pytest.raises(VulkanTranscribeError, match="model file not found"):
        run_whisper_cli(
            "cli", ["-of", str(tmp_path / "out")], popen_factory=f, stall_timeout_sec=5,
        )


def test_zero_return_without_json_still_raises(tmp_path):
    # whisper.cpp 함정: 알 수 없는 인자가 exit(0) — JSON 부재로 실패 판정해야 한다
    f = make_factory([], returncode=0)
    with pytest.raises(VulkanTranscribeError):
        run_whisper_cli(
            "cli", ["-of", str(tmp_path / "out")], popen_factory=f, stall_timeout_sec=5,
        )


def test_success_returns_json_path(tmp_path):
    json_path = tmp_path / "out.json"
    f = make_factory([], returncode=0, writes_json=True, json_path=json_path)
    result = run_whisper_cli(
        "cli", ["-of", str(tmp_path / "out")], popen_factory=f, stall_timeout_sec=5,
    )
    assert result == json_path
