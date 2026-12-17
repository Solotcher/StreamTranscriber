import json
import logging
import subprocess
import threading
from pathlib import Path

import pytest

import cohere_cpp_engine as engine
from cohere_cpp_engine import CohereEngineError, parse_cohere_output


VULKAN_LOG = "[info] cohere_v2: using vulkan backend: Vulkan0\n"


def response(wav, **changes):
    row = {
        "file": str(wav),
        "text": "한국어",
        "segments": [{"t0_ms": 120, "t1_ms": 1340, "text": "한국어"}],
    }
    row.update(changes)
    return '{"type":"batch_header","load_ms":1.0}\r\n' + json.dumps(row, ensure_ascii=False) + "\r\n"


def test_jsonl_converts_milliseconds_for_unicode_path(tmp_path):
    wav = tmp_path / "한글 경로.wav"
    assert parse_cohere_output(response(wav), VULKAN_LOG, wav, 2) == (
        "한국어", ((0.12, 1.34, "한국어"),)
    )


def test_silence_row_without_segments_is_success(tmp_path):
    """무음 파일은 segments 필드 자체가 없고 text가 빈 문자열로 성공한다(실제 CLI 계약)."""
    wav = tmp_path / "in.wav"
    stdout = '{"type":"batch_header","load_ms":1.0}\n' + json.dumps(
        {"file": str(wav), "text": "", "mel_ms": 1.3, "encode_ms": 68.5, "decode_ms": 25.2}) + "\n"
    text, segments = parse_cohere_output(stdout, VULKAN_LOG, wav, 1.0)
    assert text == "" and segments == ()


def test_nonempty_text_with_missing_segments_rejected(tmp_path):
    """텍스트가 있는데 세그먼트 배열이 없으면 시각 근거가 없으므로 거부한다."""
    wav = tmp_path / "in.wav"
    stdout = '{"type":"batch_header","load_ms":1.0}\n' + json.dumps(
        {"file": str(wav), "text": "한국어"}) + "\n"
    with pytest.raises(CohereEngineError, match="세그먼트"):
        parse_cohere_output(stdout, VULKAN_LOG, wav, 2)


def test_text_segment_content_mismatch_rejected(tmp_path):
    """전체 텍스트가 세그먼트 내용과 불일치하면 누락으로 거부한다."""
    wav = tmp_path / "in.wav"
    stdout = response(wav, segments=[{"t0_ms": 120, "t1_ms": 1340, "text": "다른 말"}])
    with pytest.raises(CohereEngineError, match="누락"):
        parse_cohere_output(stdout, VULKAN_LOG, wav, 2)


@pytest.mark.parametrize("t1_ms", [2009, 2011])
def test_tiny_rounding_tolerance(tmp_path, t1_ms):
    """엔진 ms 반올림 오차 1ms는 허용하고 그 이상은 거부한다(실측 2.010s 경계 기준)."""
    wav = tmp_path / "in.wav"
    stdout = response(wav, segments=[{"t0_ms": 0, "t1_ms": t1_ms, "text": "한국어"}])
    if t1_ms == 2009:
        assert parse_cohere_output(stdout, VULKAN_LOG, wav, 2.010)[1] == ((0, 2.009, "한국어"),)
    else:
        with pytest.raises(CohereEngineError, match="시각"):
            parse_cohere_output(stdout, VULKAN_LOG, wav, 2.010)


def test_preserves_raw_text_when_timestamps_invalid(tmp_path):
    """텍스트는 정상이나 시각이 잘못된 경우 원시 결과를 별도 예외 속성으로 보존한다."""
    wav = tmp_path / "in.wav"
    stdout = response(wav, segments=[
        {"t0_ms": 120, "t1_ms": 1340, "text": "한국어"},
        {"t0_ms": 1400, "t1_ms": 90000, "text": "넘침"},
    ])
    with pytest.raises(CohereEngineError) as exc:
        parse_cohere_output(stdout, VULKAN_LOG, wav, 2)
    assert exc.value.raw_text == "한국어"
    assert exc.value.raw_segments == ((0.12, 1.34, "한국어"),)


def test_accepts_exact_duration(tmp_path):
    wav = tmp_path / "한글 경로.wav"
    stdout = response(wav, segments=[
        {"t0_ms": 0, "t1_ms": 2010, "text": "한국어"},
    ])
    assert parse_cohere_output(stdout, VULKAN_LOG, wav, 2.010)[1] == ((0, 2.010, "한국어"),)


def test_unicode_path_with_emoji_and_spaces(tmp_path):
    """§5.4 — 이모지·공백 포함 경로도 한글과 동일 계약으로 처리한다."""
    wav = tmp_path / "방송 🎬 2026 년.wav"
    assert parse_cohere_output(response(wav), VULKAN_LOG, wav, 2)[0] == "한국어"

def test_accepts_cli_relative_filename(tmp_path):
    wav = tmp_path / "한글 경로.wav"
    assert parse_cohere_output(response(wav, file=wav.name), VULKAN_LOG, wav, 2)[0] == "한국어"


@pytest.mark.parametrize("stderr", [
    "",
    "[info] cohere_v2: using cpu backend: CPU\n",
    "[debug] Found Vulkan0\n",
    VULKAN_LOG + "[info] cohere_v2: using cpu backend: CPU\n",
])
def test_rejects_unconfirmed_vulkan(tmp_path, stderr):
    wav = tmp_path / "in.wav"
    with pytest.raises(CohereEngineError, match="Vulkan"):
        parse_cohere_output(response(wav), stderr, wav, 2)


@pytest.mark.parametrize("changes", [
    {"file": "other.wav"}, {"error": "output truncated"}, {"text": " "},
    {"segments": []}, {"segments": [None]},
    {"segments": [{"t0_ms": -1, "t1_ms": 5, "text": "발화"}]},
    {"segments": [{"t0_ms": 6, "t1_ms": 5, "text": "발화"}]},
    {"segments": [{"t0_ms": 0, "t1_ms": 2001, "text": "발화"}]},
    {"segments": [{"t0_ms": True, "t1_ms": 10, "text": "발화"}]},
    {"segments": [{"t0_ms": 0, "t1_ms": float("nan"), "text": "발화"}]},
    {"segments": [{"t0_ms": 0, "t1_ms": 10, "text": " "}]},
    {"segments": [{"t0_ms": 100, "t1_ms": 200, "text": "앞"},
                  {"t0_ms": 50, "t1_ms": 90, "text": "뒤"}]},
])
def test_rejects_invalid_result(tmp_path, changes):
    wav = tmp_path / "in.wav"
    with pytest.raises(CohereEngineError):
        parse_cohere_output(response(wav, **changes), VULKAN_LOG, wav, 2)


@pytest.mark.parametrize("transform", [
    lambda stdout: stdout + stdout.splitlines()[1],
    lambda stdout: stdout.splitlines()[0] + "\n{broken",
    lambda stdout: stdout.splitlines()[1],
    lambda stdout: stdout.replace('"load_ms":1.0', '"load_ms":1.0,"error":"failed"'),
    lambda stdout: stdout.replace('"load_ms":1.0', '"load_ms":NaN'),
    lambda stdout: stdout.replace('"file":', '"type":"batch_header","file":'),
])
def test_requires_one_header_and_one_row(tmp_path, transform):
    wav = tmp_path / "in.wav"
    with pytest.raises(CohereEngineError):
        parse_cohere_output(transform(response(wav)), VULKAN_LOG, wav, 2)


@pytest.fixture
def media(tmp_path):
    paths = tuple(tmp_path / name for name in ("한글 방송.mp4", "cohere-transcribe-2.0-nano-Q8_0.gguf", "transcribe-cli.exe"))
    for path in paths:
        path.touch()
    return paths


@pytest.mark.parametrize("missing", [1, 2])
def test_missing_model_or_cli_fails_before_extract(monkeypatch, media, missing):
    media[missing].unlink()
    monkeypatch.setattr(engine, "extract_audio_to_wav", lambda *a, **k: pytest.fail("unexpected extraction"))
    with pytest.raises(CohereEngineError):
        engine.transcribe_video_cohere(*media)


def test_preexisting_cancel_skips_extraction(monkeypatch, media):
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(engine, "extract_audio_to_wav", lambda *a, **k: pytest.fail("unexpected extraction"))
    with pytest.raises(engine.CohereCancelled):
        engine.transcribe_video_cohere(*media, cancel_event=cancel)


def test_cancel_after_extraction_discards_wav(fake_model_ok, monkeypatch, media):
    cancel = threading.Event()
    staged = []

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        staged.append(wav)
        cancel.set()
        return 2, True

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: pytest.fail("unexpected process"))
    with pytest.raises(engine.CohereCancelled):
        engine.transcribe_video_cohere(*media, cancel_event=cancel)
    assert len(staged) == 1 and not staged[0].parent.exists()


def test_model_cache_isolated_and_hash_verified(tmp_path, monkeypatch):
    """§5.3 — 전용 캐시 분리, 크기·SHA-256 불일치 거부, 오프라인 사용."""
    monkeypatch.setattr(engine, "models_cache_dir", lambda: tmp_path / "cohere-cache")
    path = engine.model_path_for("cohere-transcribe-2.0-nano-Q8_0")
    assert path.parent == tmp_path / "cohere-cache" and path.name == "cohere-transcribe-2.0-nano-Q8_0.gguf"
    with pytest.raises(ValueError):
        engine.model_path_for("없는-모델")

    # 부재 → 실행 거부(자동 다운로드 없음)
    with pytest.raises(CohereEngineError, match="파일 없음"):
        engine.verify_model(path)

    # 수동 설치 시나리오 — 사용자가 캐시 디렉터리에 파일을 둔다
    path.parent.mkdir(parents=True)
    # 크기 불일치 → 해시 계산 전 거부
    path.write_bytes(b"short")
    with pytest.raises(CohereEngineError, match="크기 불일치"):
        engine.verify_model(path)

    # 크기는 맞지만 내용 손상 → SHA-256 거부
    path.write_bytes(b"\0" * 527797280)
    with pytest.raises(CohereEngineError, match="SHA-256 불일치"):
        engine.verify_model(path)

    # 위조 모델로 transcribe 시작 차단 — CLI 기동 전 거부
    monkeypatch.setattr(engine, "extract_audio_to_wav", lambda *a, **k: pytest.fail("unexpected extraction"))
    cli = tmp_path / "cli.exe"
    cli.touch()
    (tmp_path / "video.mp4").touch()
    with pytest.raises(CohereEngineError, match="SHA-256 불일치"):
        engine.transcribe_video_cohere(tmp_path / "video.mp4", path, cli)



def test_verify_model_reports_size_and_hash(monkeypatch, tmp_path):
    """유효 모델은 (크기, 해시)를 반환하고 취소 이벤트를 존중한다."""
    monkeypatch.setattr(engine, "models_cache_dir", lambda: tmp_path)
    path = engine.model_path_for("cohere-transcribe-2.0-nano-Q8_0")
    # 실제 528MB 파일 없이 검증하려면 스펙을 짧은 픽스처로 교체
    monkeypatch.setattr(engine, "COHERE_MODEL_SPEC", {
        "tiny": (path.name, "x", 4,
                 "67cae9ab36f990c08bebe1466ee5802419ba07d11641f3bb56fc5dac2f1d4304")})
    path.write_bytes(b"\x3b\x5d\x3f\x7c")
    size, digest = engine.verify_model(path)
    assert size == 4 and digest == "67cae9ab36f990c08bebe1466ee5802419ba07d11641f3bb56fc5dac2f1d4304"
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(engine.CohereCancelled):
        engine.verify_model(path, cancel_event=cancel)


@pytest.fixture
def fake_model_ok(monkeypatch):
    """프로세스 계약 테스트 기본값 — 모델 검증 통과로 고정(§5.3 전용 테스트는 실제 검증 사용)."""
    monkeypatch.setattr(engine, "verify_model", lambda *_a, **_kw: (0, ""))


def test_progress_events_report_stages(fake_model_ok, monkeypatch, media):
    """추출→추론→결과 검증 단계가 on_progress로 보고된다(임의 정밀 진행률 금지)."""
    video, model, cli = media
    events: list[str] = []
    cancel = threading.Event()
    staged = []

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        staged.append(wav)
        return 2.0, True

    class Process:
        returncode = 0

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

        def kill(self):
            pytest.fail("no kill expected")

    def popen(argv, *, stdout, stderr, cwd, **_kw):
        stdout.write((
            '{"type":"batch_header","load_ms":1.0}\n' + json.dumps(
                {"file": "input.wav", "text": "한국어",
                 "segments": [{"t0_ms": 120, "t1_ms": 1340, "text": "한국어"}]},
                ensure_ascii=False)).encode("utf-8") + b"\n")
        stderr.write(b"[info] cohere_v2: using vulkan backend: Vulkan0\n")
        return Process()

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(engine, "_spawn_popen", popen)
    result = engine.transcribe_video_cohere(
        video, model, cli, cancel_event=cancel,
        on_progress=lambda stage: events.append(stage),
    )
    assert result.text == "한국어"
    assert set(events) == {"extracting", "transcribing", "verifying"}
    assert events[:3] == ["extracting", "transcribing", "verifying"] or events.count("transcribing") == 1


def test_timeout_scales_with_input_length(fake_model_ok, monkeypatch, media):
    """기본 제한은 입력 길이 기반으로 계산되어 감시에 전달된다 — 하한 보장."""
    video, model, cli = media
    seen: dict[str, float] = {}
    staged = []

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        staged.append(wav)
        return 600.0, True  # 10분 파일

    class Process:
        returncode = 0
        pid = 0

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def popen(argv, *, stdout, stderr, cwd, **_kw):
        stdout.write((
            '{"type":"batch_header","load_ms":1.0}\n' + json.dumps(
                {"file": "input.wav", "text": "한국어",
                 "segments": [{"t0_ms": 0, "t1_ms": 2000, "text": "한국어"}]},
                ensure_ascii=False)).encode("utf-8") + b"\n")
        stderr.write(b"[info] cohere_v2: using vulkan backend: Vulkan0\n")
        return Process()

    real_wait = engine._wait_for_cli

    def spy_wait(proc, cancel_event, timeout_sec):
        seen["limit"] = timeout_sec
        if cancel_event is not None:
            cancel_event.set()  # 감시 진입 확인 후 즉시 탈출
        return real_wait(proc, cancel_event, timeout_sec)

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(engine, "_spawn_popen", popen)
    monkeypatch.setattr(engine, "_wait_for_cli", spy_wait)
    result = engine.transcribe_video_cohere(video, model, cli)
    assert result.text == "한국어"
    # 600초 오디오: 하한 60초를 넘는 길이 기반 제한이어야 한다(정확 계수는 구현 고정값).
    assert seen["limit"] > 60


def test_child_processes_killed_on_cancel(fake_model_ok, monkeypatch, media):
    """취소 시 본 프로세스뿐 아니라 자식 프로세스 트리도 종료를 시도한다."""
    video, model, cli = media
    cancel = threading.Event()
    staged = []
    killed = []

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        staged.append(wav)
        return 2.0, True

    class Process:
        returncode = None

        def __init__(self):
            self.pid = 424242

        def wait(self, timeout=None):
            cancel.set()  # 감시 루프 진입 후에만 취소 — 선행 취소 경합 제거
            raise subprocess.TimeoutExpired("cli", timeout)

        def poll(self):
            return None

        def kill(self):
            killed.append("proc")
            self.returncode = 1

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(engine, "_kill_process_tree",
                        lambda pid: killed.append(f"tree:{pid}"))
    popen_result = Process()

    def popen(*_a, **_kw):
        return popen_result

    monkeypatch.setattr(engine, "_spawn_popen", popen)
    with pytest.raises(engine.CohereCancelled):
        engine.transcribe_video_cohere(video, model, cli, cancel_event=cancel, timeout_sec=30)
    assert "tree:424242" in killed and not staged[0].parent.exists()

@pytest.mark.parametrize("operation", ["directory", "batch_file"])
def test_temp_io_errors_follow_adapter_error_contract(monkeypatch, media, operation):
    def fail(*_args, **_kwargs):
        raise PermissionError("temporary path not writable")

    monkeypatch.setattr(engine, "extract_audio_to_wav", lambda *a, **k: (2.0, True))
    if operation == "directory":
        monkeypatch.setattr(engine.tempfile, "TemporaryDirectory", fail)
    else:
        monkeypatch.setattr(Path, "write_text", fail)
    with pytest.raises(CohereEngineError):
        engine.transcribe_video_cohere(*media)


@pytest.mark.parametrize("scenario", ["ok", "cancel", "cancel_on_exit", "timeout", "exit_error"])
def test_cli_lifecycle_preserves_existing_result(fake_model_ok, monkeypatch, media, scenario):
    video, model, cli = media
    existing = [video.with_suffix(".txt"), video.with_suffix(".srt")]
    for path in existing:
        path.write_bytes(b"original")
    cancel = threading.Event()
    staged = []
    lifecycle = []
    clock = [0.0]

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        staged.append(wav)
        return 2.0, False

    class Process:
        returncode = None

        def wait(self, timeout=None):
            if scenario in {"cancel", "timeout"} and self.returncode is None and timeout is not None:
                if scenario == "cancel":
                    cancel.set()
                else:
                    clock[0] += 2
                raise subprocess.TimeoutExpired("test CLI", timeout)
            if scenario == "cancel_on_exit":
                cancel.set()
            if self.returncode is None:
                self.returncode = 3 if scenario == "exit_error" else 0
            lifecycle.append("reaped")
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            lifecycle.append("killed")
            self.returncode = 1

    def popen(argv, *, stdout, stderr, cwd, **_kwargs):
        assert argv[:8] == [str(cli), "--backend", "vulkan", "-m", str(model), "-l", "ko", "--style"]
        assert argv[8:11] == ["verbatim", "--timestamps", "segment"]
        assert argv[-1] == "--batch-jsonl"
        assert cwd == staged[0].parent
        assert argv[-2] == "input.list"
        assert (cwd / argv[-2]).read_text(encoding="utf-8").splitlines() == ["input.wav"]
        stdout.write(response(staged[0], file="input.wav").encode("utf-8"))
        stderr.write(VULKAN_LOG.encode("utf-8"))
        return Process()

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(engine, "_spawn_popen", popen)
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    if scenario == "ok":
        result = engine.transcribe_video_cohere(*media, cancel_event=cancel, timeout_sec=1)
        assert (result.text, result.segments, result.duration_sec, result.audio_complete) == (
            "한국어", ((0.12, 1.34, "한국어"),), 2.0, False
        )
    else:
        error = engine.CohereCancelled if scenario.startswith("cancel") else CohereEngineError
        with pytest.raises(error):
            engine.transcribe_video_cohere(*media, cancel_event=cancel, timeout_sec=1)
    assert lifecycle == (["killed", "reaped"] if scenario in {"cancel", "timeout"} else ["reaped"])
    assert len(staged) == 1 and not staged[0].parent.exists()
    assert all(path.read_bytes() == b"original" for path in existing)


def test_unreadable_input_reports_engine_error_not_crash(fake_model_ok, media, monkeypatch):
    """P15-10 — 파일 읽기 권한 부족: OSError가 어댑터 계약 오류로 변환된다."""
    video, model, cli = media

    def extract(_video, wav, cancel_event=None):
        raise PermissionError("읽기 권한 없음")

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    with pytest.raises(CohereEngineError, match="WAV 추출 실패"):
        engine.transcribe_video_cohere(video, model, cli)


def test_vulkan_init_failure_is_engine_error(fake_model_ok, media, monkeypatch):
    """P15-10 — 장치/Vulkan 초기화 실패: CLI 비정상 종료로 분류, 조용한 폴백 없음."""
    video, model, cli = media
    staged = []

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        staged.append(wav)
        return 2.0, True

    class Process:
        returncode = 1

        def wait(self, timeout=None):
            return 1

        def poll(self):
            return 1

    def popen(argv, *, stdout, stderr, cwd, **_kw):
        stderr.write(b"[error] ggml_vulkan: could not initialize Vulkan\n")
        return Process()

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(engine, "_spawn_popen", popen)
    with pytest.raises(CohereEngineError, match="비정상 종료"):
        engine.transcribe_video_cohere(video, model, cli)
    assert not staged[0].parent.exists()  # 임시 정리는 유지


def test_temp_cleanup_failure_does_not_mask_original_error(fake_model_ok, tmp_path, monkeypatch, media):
    """P15-10 — 임시 폴더 정리 실패가 원래 오류를 가리지 않는다."""
    video, model, cli = media

    def extract(_video, wav, cancel_event=None):
        wav.touch()
        return 2.0, True

    class Process:
        returncode = 1

        def wait(self, timeout=None):
            return 1

        def poll(self):
            return 1

    def popen(argv, *, stdout, stderr, cwd, **_kw):
        return Process()

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    monkeypatch.setattr(engine, "_spawn_popen", popen)

    class BrokenTemp:
        # 실제 TemporaryDirectory는 생성 시점에 디렉터리를 만든다 — 동일 계약.
        name = str(Path(tmp_path) / "work")

        def __init__(self, **kwargs):
            Path(self.name).mkdir(parents=True, exist_ok=True)

        def __enter__(self):
            return Path(self.name)

        def cleanup(self):
            raise OSError("정리 실패")  # 정리 실패

    monkeypatch.setattr(engine.tempfile, "TemporaryDirectory", lambda **kw: BrokenTemp())
    with pytest.raises(CohereEngineError) as exc:
        engine.transcribe_video_cohere(video, model, cli)
    assert "비정상 종료" in str(exc.value)  # 원래 원인이 보인다



def test_extract_receives_cancel_event(fake_model_ok, monkeypatch, media):
    """P16-07 — 공유 추출기에 cancel_event가 전달되고, 추출 중 취소는 즉시 반영된다."""
    video, model, cli = media
    cancel = threading.Event()
    seen = {}

    def extract(_video, wav, cancel_event=None):
        seen["event"] = cancel_event
        cancel.set()  # 추출 중 사용자 취소 — 공유기가 즉시 중단한 상황
        raise RuntimeError("packets cancelled")

    monkeypatch.setattr(engine, "extract_audio_to_wav", extract)
    with pytest.raises(engine.CohereCancelled):
        engine.transcribe_video_cohere(video, model, cli, cancel_event=cancel)
    assert seen["event"] is cancel


def test_taskkill_failure_does_not_raise_or_mask(monkeypatch, caplog):
    """P16-07 — taskkill 실행 실패는 경고로 남고 예외를 새지 않는다."""

    def broken_run(*_a, **_kw):
        raise subprocess.TimeoutExpired("taskkill", 10)

    monkeypatch.setattr(engine.subprocess, "run", broken_run)
    with caplog.at_level(logging.WARNING, logger="cohere_cpp_engine"):
        engine._kill_process_tree(999)  # 예외가 새어 나가지 않는다
    assert any("taskkill" in record.message for record in caplog.records)


def test_cancel_survives_failing_taskkill(monkeypatch):
    """P16-07 — 종료 실패가 원래 취소 예외를 대체하지 않는다."""

    def broken_run(*_a, **_kw):
        raise PermissionError("taskkill denied")

    monkeypatch.setattr(engine.subprocess, "run", broken_run)
    cancel = threading.Event()
    calls = {"n": 0}

    class Process:
        returncode = None
        pid = 424242

        def wait(self, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                cancel.set()  # 감시 루프 진입 후 취소
            raise subprocess.TimeoutExpired("cli", timeout)

        def poll(self):
            return None

        def kill(self):
            self.returncode = 1

    with pytest.raises(engine.CohereCancelled):
        engine._wait_for_cli(Process(), cancel, 30)


def test_taskkill_nonzero_rc_warns(monkeypatch, caplog):
    """P16-07 — 종료 실패(rc!=0,128)는 잔류 프로세스 확인 경고를 남긴다."""
    monkeypatch.setattr(engine.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 1))
    with caplog.at_level(logging.WARNING, logger="cohere_cpp_engine"):
        engine._run_taskkill(424242)
    assert any("잔류" in record.message for record in caplog.records)


def test_taskkill_rc128_is_benign(monkeypatch, caplog):
    """P16-07 — rc=128(대상 없음)은 poll-kill 경합상 정상으로 경고하지 않는다."""
    monkeypatch.setattr(engine.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 128))
    with caplog.at_level(logging.WARNING, logger="cohere_cpp_engine"):
        engine._run_taskkill(424242)
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
