"""whisper.cpp Vulkan GPU 엔진 — CLI 조립·모델 다운로드·WAV 추출·JSON 파싱.

transcriber_core의 포맷/검증 계약을 재사용하며, faster-whisper CPU 경로는
이 모듈의 존재와 무관하게 무손대 유지된다 (품질 동일성 계약).
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from collections.abc import Callable
from pathlib import Path

from transcriber_core import (
    TranscribeOutcome,
    build_footer,
    format_segment,
    partial_path_for,
    transcript_path_for,
)

# 모델 id → (GGUF 파일명, 정확한 바이트 크기 — HF tree API 실측)
# large-v3-q5_0: 빠름(기본) — 2026-12-04 A/B에서 말 구간 양호, f16 대비 ~15% 빠름(사용자: 전사 시간 불만)
# large-v3-f16: 고품질 — 노래 구간 환각 루프 제거·가사 복원 개선(2026-12-04 A/B)
# small: q5_1 (small에는 q5_0 변형이 없다)
GGUF_MODEL_MAP: dict[str, tuple[str, int]] = {
    "large-v3-q5_0": ("ggml-large-v3-q5_0.bin", 1081140203),
    "large-v3-f16": ("ggml-large-v3.bin", 3095033483),
    "small": ("ggml-small-q5_1.bin", 190085487),
}

# silero VAD — 2026-12-02 제거: 노래·비트 구간을 게이트해 대화 유실(장부 참조).
# 캐시에 남은 ggml-silero-v5.1.2.bin·ggml-large-v3-q5_0.bin은 무해한 잔존 파일이다(수동 삭제 가능).

_GGUF_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"


def models_cache_dir() -> Path:
    """GGUF 모델 캐시 디렉터리 — HF 캐시(CT2용)와 형식이 달라 분리 보관한다."""
    return Path.home() / ".cache" / "stream-transcriber"


def gguf_path_for(model_id: str) -> Path:
    """모델 id의 GGUF 캐시 경로 (미등록 id는 ValueError — MODEL_CHOICES 계약과 정렬)."""
    if model_id not in GGUF_MODEL_MAP:
        raise ValueError(f"GPU 미지원 모델 id: {model_id}")
    return models_cache_dir() / GGUF_MODEL_MAP[model_id][0]


def gguf_url(filename: str) -> str:
    """HF whisper.cpp 저장소의 GGUF 다운로드 URL."""
    return f"{_GGUF_BASE_URL}/{filename}"


class ModelDownloadError(RuntimeError):
    """GGUF 모델 다운로드 실패 — 취소·네트워크·크기 불일치를 포괄한다."""


def download_model(
    url: str,
    dest: Path,
    expected_size: int,
    on_progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    fetcher: Callable[[str, Path, Callable[[int, int], None] | None, threading.Event | None], None] | None = None,
) -> None:
    """모델을 .part에 받은 뒤 원자적으로 rename한다 — 크기 검증 실패·취소·네트워크 오류 시 .part 정리.

    fetcher 주입점: 테스트는 네트워크 없이 동작을 검증한다 (기본 _urllib_fetch).
    완성본이 이미 있으면 아무 것도 하지 않는다 (재실행 시 재다운로드 방지).
    """
    if dest.is_file():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    if fetcher is None:
        fetcher = _urllib_fetch
    try:
        fetcher(url, part, on_progress, cancel_event)
        actual = part.stat().st_size
        if actual != expected_size:
            raise ModelDownloadError(
                f"다운로드 크기 불일치: {dest.name} (예상 {expected_size} / 실제 {actual})"
            )
        part.replace(dest)
    except ModelDownloadError:
        _discard_part(part)
        raise
    except BaseException as exc:  # 취소(KeyboardInterrupt)·네트워크 오류 전부 잔존 파일 없이 정리
        _discard_part(part)
        raise ModelDownloadError(f"다운로드 실패: {dest.name} — {type(exc).__name__}: {exc}") from exc


def _discard_part(part: Path) -> None:
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass


def _urllib_fetch(
    url: str,
    part: Path,
    on_progress: Callable[[int, int], None] | None,
    cancel_event: threading.Event | None,
) -> None:
    """urllib 스트리밍 다운로드 — 64KB 청크, 취소 이벤트 즉시 반영."""
    request = urllib.request.Request(url, headers={"User-Agent": "StreamTranscriber/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with part.open("wb") as fh:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("다운로드 취소 요청")
                chunk = response.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)


def find_whisper_cli() -> Path | None:
    """whisper-cli(Vulkan 빌드) 탐색 — PyInstaller 번들 → 개발 스테이징 순. 없으면 None."""
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "whisper-vulkan" / "whisper-cli.exe"
        if getattr(sys, "_MEIPASS", "")
        else None,
        Path(__file__).parent / "native" / "whisper-vulkan-x64" / "whisper-cli.exe",
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


_WAV_TARGET_RATE = 16000

STALL_TIMEOUT_SEC = 600
# cli.cpp v1.9.5: fprintf(stderr, "%s: progress = %3d%%\n", __func__, progress)
PROGRESS_RE = re.compile(r"progress =\s*(\d+)%")
CLI_OUT_FLAG = "-of"


class VulkanTranscribeError(RuntimeError):
    """whisper-cli 실행 실패 — 기동 불가·비정상 종료·JSON 부재·정지 감시를 포괄한다."""


class VulkanCancelledError(RuntimeError):
    """사용자 취소로 whisper-cli를 종료했다 — 호출부는 cancelled 결과로 변환한다."""


def build_cli_args(model: Path, wav: Path, out_prefix: Path) -> list[str]:
    """whisper-cli 인자 — ko/beam5/no-context(스펙 §6). VAD는 제거(2026-12-02).

    silero VAD v5.1.2가 노래·캐릭터 비트 구간을 비음성으로 게이트해 대화를 유실했다
    (실측: VAD켬 3구간 0세그먼트 vs VAD끔 19·10·1세그먼트, "몰라! 병원 알아서 갈게!" 유실).
    트레이드오프: BGM 가사 혼입 증가는 수용한다(사용자 결정).
    """
    return [
        "-m", str(model),
        "-f", str(wav),
        "-l", "ko",
        "-bs", "5",
        "-mc", "0",
        "-pp",
        "-oj",
        "-of", str(out_prefix),
    ]


_CLI_OUT_FLAG = "-of"

# 장치 선택 — 표시명과 id (model_id_for와 동일한 표시명→id 계약)
DEVICE_CHOICES: tuple[tuple[str, str], ...] = (
    ("자동(기본)", "auto"),
    ("GPU(Vulkan)", "gpu"),
    ("CPU", "cpu"),
)


def device_id_for(display: str) -> str:
    """장치 표시명을 id로 변환한다 (미등록 표시명은 ValueError)."""
    for known_display, device_id in DEVICE_CHOICES:
        if known_display == display:
            return device_id
    raise ValueError(f"알 수 없는 장치 표시명: {display}")


def resolve_device(selection: str, gpu_cli_present: bool, gpu_disabled: bool) -> str:
    """배치(또는 파일)의 실제 장치를 결정한다 — 스펙 §6 정책.

    auto: CLI 존재 + 세션 실패 이력 없음 → gpu, 아니면 cpu (조용한 폴백이 설계)
    gpu: 항상 gpu — CLI 부재는 caller가 시작 전 차단, 세션 실패 이력과 무관
    cpu: 항상 cpu
    """
    if selection == "cpu":
        return "cpu"
    if selection == "gpu":
        return "gpu"
    if gpu_cli_present and not gpu_disabled:
        return "gpu"
    return "cpu"


def _json_path_from_args(args: list[str]) -> Path:
    """args의 -of 접미 경로에서 whisper-cli가 쓸 JSON 경로를 유도한다."""
    if CLI_OUT_FLAG not in args:
        raise VulkanTranscribeError("args에 -of(출력 접두 경로)가 없습니다")
    return Path(str(args[args.index(CLI_OUT_FLAG) + 1]) + ".json")


def run_whisper_cli(
    cli: Path,
    args: list[str],
    on_progress: Callable[[int], None] | None = None,
    cancel_event: threading.Event | None = None,
    popen_factory: Callable[..., object] | None = None,
    stall_timeout_sec: int = STALL_TIMEOUT_SEC,
) -> Path:
    """whisper-cli를 서브프로세스로 실행한다 — 성공 시 JSON 경로 반환.

    stderr는 reader 스레드가 큐로 넘기고 본 루프는 0.5초 폴링으로 (a) 진행률 파싱
    (b) 취소(≤0.5초 반응) (c) stall_timeout_sec 무출력 감시를 수행한다.
    성공 판정은 returncode AND JSON 존재 — 알 수 없는 인자가 exit(0)하는 cli.cpp 함정 대응.
    """
    if popen_factory is None:
        popen_factory = subprocess.Popen
    json_path = _json_path_from_args(args)
    cmd = [str(cli), *args]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = popen_factory(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags,
        )
    except OSError as exc:
        # exe 손상·잠금 등 기동 실패 — 자동 폴백 정책이 소비할 수 있도록 분류한다
        raise VulkanTranscribeError(f"whisper-cli 기동 실패: {exc}") from exc
    lines_queue: queue.Queue = queue.Queue()
    stderr_lines: list[str] = []
    _EOF = object()

    def _drain_stderr() -> None:
        try:
            for raw in proc.stderr:
                line = raw if isinstance(raw, str) else raw.decode("utf-8", errors="replace")
                stderr_lines.append(line)
                lines_queue.put(line)
        finally:
            lines_queue.put(_EOF)

    def _drain_stdout() -> None:
        try:
            for _ in proc.stdout:
                pass
        except Exception:  # noqa: BLE001 — 파이프 소진이 목적이라 무시가 계약
            pass

    threading.Thread(target=_drain_stderr, daemon=True).start()
    threading.Thread(target=_drain_stdout, daemon=True).start()

    last_output = time.monotonic()
    while True:
        try:
            got = lines_queue.get(timeout=0.5)
        except queue.Empty:
            got = None
        if cancel_event is not None and cancel_event.is_set():
            proc.kill()
            raise VulkanCancelledError("전사 취소 요청 — whisper-cli 종료")
        if got is _EOF:
            break
        if got is None:
            if time.monotonic() - last_output > stall_timeout_sec:
                proc.kill()
                raise VulkanTranscribeError(
                    f"정지 감시({stall_timeout_sec}초 무출력) — whisper-cli 강제 종료"
                )
            continue
        last_output = time.monotonic()
        match = PROGRESS_RE.search(got)
        if match is not None and on_progress is not None:
            on_progress(int(match.group(1)))

    returncode = proc.wait()
    if returncode == 0 and json_path.is_file():
        return json_path
    tail = "".join(stderr_lines[-10:]).strip()[-500:]
    raise VulkanTranscribeError(
        f"whisper-cli 실패 (rc={returncode}) — {tail or 'stderr 출력 없음'}"
    )


_DOWNLOAD_LOG_STEPS = (25, 50, 75, 100)


def _log_milestones(log: Callable[[str], None] | None, label: str):
    """다운로드 진행을 25% 마일스톤으로만 로그에 남긴다 — GUI 로그 도배 방지."""
    if log is None:
        return None
    emitted: list[int] = []

    def on_progress(done: int, total: int) -> None:
        if total <= 0:
            return
        pct = int(done / total * 100)
        for step in _DOWNLOAD_LOG_STEPS:
            if pct >= step and step not in emitted:
                emitted.append(step)
                log(f"{label} {step}% 완료")

    return on_progress


def _ensure_model(
    path: Path,
    url: str,
    expected_size: int,
    label: str,
    log: Callable[[str], None] | None,
    cancel_event: threading.Event | None,
) -> None:
    """모델 캐시가 없으면 다운로드한다 — 진행은 log 마일스톤, 취소는 즉시 반영."""
    if path.is_file():
        return
    if log is not None:
        log(f"{label} 다운로드 중… ({path.name})")
    download_model(
        url,
        path,
        expected_size,
        on_progress=_log_milestones(log, label),
        cancel_event=cancel_event,
    )


def transcribe_video_gpu(
    video: Path,
    model_id: str,
    language: str,
    cli_path: Path,
    on_progress: Callable[[float, float, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    log: Callable[[str], None] | None = None,
) -> TranscribeOutcome:
    """영상 1개를 whisper.cpp Vulkan으로 전사한다 — transcriber_core.transcribe_video와 같은 계약.

    영상·오디오 → PyAV로 16kHz WAV(ASCII 임시 경로) 추출 → whisper-cli 서브프로세스 → JSON 파싱 →
    기존 TXT 포맷 기록 → 원자적 rename. 취소 시 .part(헤더만) 보존, txt 미생성.
    VulkanTranscribeError는 그대로 전파한다(호출부 폴백 정책 소비 — 스펙 §6).
    """
    started = time.monotonic()
    partial = partial_path_for(video)
    work_dir = Path(tempfile.mkdtemp(prefix="st-gpu-"))
    try:
        wav_path = work_dir / "audio.wav"
        try:
            duration_sec, audio_complete = extract_audio_to_wav(video, wav_path, cancel_event=cancel_event)
        except KeyboardInterrupt:
            if cancel_event is None or not cancel_event.is_set():
                raise
            raise VulkanCancelledError("오디오 추출 취소") from None

        gguf_filename, gguf_size = GGUF_MODEL_MAP[model_id]  # 미등록 id는 ValueError
        model_path = models_cache_dir() / gguf_filename
        _ensure_model(model_path, gguf_url(gguf_filename), gguf_size,
                      f"모델({model_id})", log, cancel_event)

        out_prefix = work_dir / "out"

        def _on_cli_progress(pct: int) -> None:
            if on_progress is not None:
                on_progress(pct / 100 * duration_sec, duration_sec, 0)

        json_path = Path(run_whisper_cli(
            cli_path,
            build_cli_args(model_path, wav_path, out_prefix),
            on_progress=_on_cli_progress,
            cancel_event=cancel_event,
        ))
        segments = parse_transcription_json(_read_engine_json(json_path, log))

        if cancel_event is not None and cancel_event.is_set():
            return _write_cancelled_part(partial, video, model_id, language,
                                         duration_sec, started)

        elapsed = time.monotonic() - started
        with partial.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(build_header_gpu(video.name, model_id, language))
            fh.write("\n\n")
            for _start_sec, _end_sec, text in segments:
                fh.write(format_segment(_start_sec, text) + "\n")
            fh.write("\n")
            fh.write(build_footer(len(segments), elapsed))
        partial.replace(transcript_path_for(video))
        return TranscribeOutcome(
            len(segments), elapsed, duration_sec, False, subtitle_rows=tuple(segments),
            audio_complete=audio_complete,
        )
    except VulkanCancelledError:
        return _write_cancelled_part(partial, video, model_id, language,
                                     0.0, started)
    except (ModelDownloadError, json.JSONDecodeError) as exc:
        # 다운로드 실패·JSON 손상도 GPU 경로 실패로 분류해야 자동 폴백이 작동한다(스펙 §4 반목표).
        # 단, 취소로 인한 다운로드 중단은 실패가 아니라 취소 계약으로 처리한다.
        if cancel_event is not None and cancel_event.is_set():
            return _write_cancelled_part(partial, video, model_id, language,
                                         0.0, started)
        raise VulkanTranscribeError(f"GPU 경로 실패: {type(exc).__name__}: {exc}") from exc
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _write_cancelled_part(
    partial: Path,
    video: Path,
    model_id: str,
    language: str,
    duration_sec: float,
    started: float,
) -> TranscribeOutcome:
    """취소 계약 — .part(헤더만) 보존, txt 미생성, 완성 계약 준수."""
    elapsed = time.monotonic() - started
    with partial.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(build_header_gpu(video.name, model_id, language))
        fh.write("\n")
    return TranscribeOutcome(0, elapsed, duration_sec, True)


def extract_audio_to_wav(video: Path, out_wav: Path,
                         cancel_event: "threading.Event | None" = None) -> tuple[float, bool]:
    """미디어 전 구간의 오디오를 16kHz 모노 s16 WAV로 추출한다 — 반환값은 (오디오 길이(초), 무결성).

    무결성은 손상 패킷 스킵 없이 완료되면 True — 검증이 무음 휴리스틱을 신뢰할지 결정한다.
    whisper-cli는 공식 빌드 기준 flac/mp3/ogg/wav만 디코딩하므로(스파이크 실증) PyAV가
    디코딩을 담당한다. 원본 경로(한글·이모지)는 PyAV만 접촉한다 — Review Focus 1.
    디코딩과 동시에 스트리밍 기록한다 — 6시간 오디오도 RAM에 축적되지 않는다(감사 Should).
    실패 시 예외를 그대로 전파한다(호출부에서 GPU 실패로 분류, 부분 wav는 work_dir 정리 폐기).
    cancel_event(P15-05): 패킷 경계에서 협력 취소 — None이면 기존 동작과 동일하다.
    """
    import av

    container = av.open(str(video))
    try:
        if not container.streams.audio:
            raise ValueError("오디오 트랙이 없습니다.")
        audio_stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=_WAV_TARGET_RATE)
        total_samples = 0
        skipped = 0
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(_WAV_TARGET_RATE)
            for packet in container.demux(audio_stream):
                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("오디오 추출 취소")  # 호출부가 분류한다
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:
                    # 녹화 비정상 종료 등으로 손상된 패킷 — 건너뛰고 계속한다.
                    # 2026-11-27 실증: 4시간 26분 녹화물의 마지막 패킷 1개 손상으로
                    # 전사 전체가 중단된 사례(정상 구간은 100% 디코드됨).
                    skipped += 1
                    continue
                for frame in frames:
                    for resampled in resampler.resample(frame):
                        arr = resampled.to_ndarray().reshape(-1)  # s16 mono
                        wf.writeframes(arr.tobytes())
                        total_samples += arr.size
    finally:
        container.close()

    if not total_samples:
        raise ValueError("읽을 수 있는 오디오 데이터가 없습니다.")
    return total_samples / _WAV_TARGET_RATE, skipped == 0


def parse_transcription_json(json_text: str) -> list[tuple[float, float, str]]:
    """whisper-cli -oj JSON을 (시작초, 종료초, 텍스트) 리스트로 변환한다 — 빈 텍스트 세그먼트는 건너뛴다.

    offsets.from/to는 밀리초(v1.9.5 cli.cpp의 t0*10 출력 계약). faster-whisper의
    seg.text strip 처리와 동일하게 앞뒤 공백을 제거한다. 종료 시각(offsets.to)은
    자막(SRT/SMI) 출력을 위해 보존한다.
    """
    data = json.loads(json_text)
    segments: list[tuple[float, float, str]] = []
    for entry in data.get("transcription", []):
        text = entry.get("text", "").strip()
        if not text:
            continue
        start_sec = entry["offsets"]["from"] / 1000
        end_sec = entry["offsets"]["to"] / 1000
        segments.append((start_sec, end_sec, text))
    return segments


def _read_engine_json(json_path: Path, log: Callable[[str], None] | None = None) -> str:
    """whisper-cli의 JSON 출력을 읽는다 — 엔진 출력은 신뢰할 수 없는 바이트로 취급한다.

    CJK 코드포인트가 세그먼트 경계에서 쪼개지면 JSON에 무효 UTF-8 바이트가 남는다
    (whisper.cpp #1798류 — v1.9.5 수정은 full-JSON tokens 배열에만 적용). strict 디코딩이
    실패하면 replace로 완주한다 — 작업 전체 실패 대신 해당 세그먼트 글자 일부만 치환된다.
    """
    raw = json_path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        if log is not None:
            log(f"JSON에 무효 UTF-8 바이트({exc.start}위치) — 치환 문자로 복구해 계속합니다")
        return raw.decode("utf-8", errors="replace")


def append_app_log(message: str) -> None:
    """GUI 로그를 파일로도 남긴다 — 세션 종료 후에도 오류 원문을 추적할 수 있게 한다."""
    try:
        log_path = models_cache_dir() / "app.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"[{stamp}] {message}\n")
    except OSError:
        pass  # 로그 기록 실패가 본 기능을 막지 않는다


def _crash_hook(exc_type, exc_value, exc_tb) -> None:
    """미처리 예외를 app.log에 기록한다 — 워커 로그를 거치지 않는 크래시의 마지막 포획점."""
    import traceback

    text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    append_app_log(f"미처리 예외:\n{text.rstrip()}")


def _threading_crash_hook(args) -> None:
    """threading.excepthook(args 네임스페이스)을 _crash_hook 시그니처로 풀어준다."""
    _crash_hook(args.exc_type, args.exc_value, args.exc_traceback)


def install_crash_logging() -> None:
    """시스템·스레드 미처리 예외 훅을 설치한다 — 앱 시작 시 1회 호출."""
    sys.excepthook = _crash_hook
    threading.excepthook = _threading_crash_hook


def build_header_gpu(video_name: str, model_id: str, language: str) -> str:
    """GPU 경로 스크립트 머리 — 검증기는 1~2행만 검사하므로 3행 엔진 표기 변형은 안전하다."""
    return "\n".join(
        [
            "# 대화 스크립트",
            f"# 원본: {video_name}",
            f"# 모델: {model_id} (whisper.cpp Vulkan) / 언어: {language}",
        ]
    )
