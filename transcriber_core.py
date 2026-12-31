"""영상·오디오 → 한글 대화 스크립트 TXT 변환의 순수 로직 (GUI와 테스트가 공유하는 계약 모듈).

검증된 원본: Stream Recorder2/execution/transcribe_videos.py — 포맷·경로·판정 규칙을
품질 동일성 계약대로 그대로 이식한다. 엔진 의존(faster-whisper)은 이 모듈의 래퍼 함수로만 접촉한다.
"""

from __future__ import annotations

import ctypes
import os
import html
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

MODEL_CHOICES: tuple[tuple[str, str], ...] = (
    ("large-v3 (빠름)", "large-v3-q5_0"),
    ("large-v3 (고품질)", "large-v3-f16"),
    ("small (빠름)", "small"),
)

PLAN_TRANSCRIBE = "transcribe"
PLAN_SKIP = "skip"
PLAN_RETRANSCRIBE = "retranscribe"

MEDIA_SUFFIXES: tuple[str, ...] = (
    ".mp4", ".ts", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".mts", ".m2ts", ".mpg", ".mpeg", ".wmv",
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma",
)


@dataclass
class DropPlan:
    """드롭 분류 결과 — 추가 대상 영상과 제외 항목(파일명) 목록."""

    videos: list[Path]
    excluded: list[str]


def plan_drop(paths: list[Path]) -> DropPlan:
    """드롭된 영상·오디오를 대소문자 무관하게 추가하고 폴더는 지원 파일로 확장한다.

    폴더 확장은 collect_videos 계약(하위 폴더 비재귀, 이름순)을 그대로 따른다.
    빈 폴더는 추가 대상이 없으므로 excluded로 보고한다. 입력 순서는 유지된다.
    """
    videos: list[Path] = []
    excluded: list[str] = []
    for path in paths:
        if path.is_dir():
            inner = collect_videos(path)
            if inner:
                videos.extend(inner)
            else:
                excluded.append(path.name)
        elif path.suffix.lower() in MEDIA_SUFFIXES:
            videos.append(path)
        else:
            excluded.append(path.name)
    return DropPlan(videos=videos, excluded=excluded)

COVERAGE_SLACK_SEC = 300
MAX_GAP_SEC = 600
SEG_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\] ")


def model_id_for(display: str) -> str:
    """모델 표시명을 whisper 모델 id로 변환한다 (미등록 표시명은 ValueError)."""
    for known_display, model_id in MODEL_CHOICES:
        if known_display == display:
            return model_id
    raise ValueError(f"알 수 없는 모델 표시명: {display}")


def format_timestamp(seconds: float) -> str:
    """초 단위 시각을 [HH:MM:SS] 문자열로 변환한다 (소수점 버림, 음수는 0 처리)."""
    total = max(int(seconds), 0)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"[{hours:02d}:{minutes:02d}:{secs:02d}]"


def format_segment(start: float, text: str) -> str:
    """세그먼트를 '[HH:MM:SS] 대화' 한 줄 문자열로 포맷한다 (앞뒤 공백 제거)."""
    return f"{format_timestamp(start)} {text.strip()}"


def format_eta(seconds: float) -> str:
    """남은 초를 '남은 약 N초/분/시간 분' 형태로 표시한다."""
    total = max(int(seconds), 0)
    if total < 60:
        return f"남은 약 {total}초"
    hours = total // 3600
    minutes = (total % 3600) // 60
    if hours == 0:
        return f"남은 약 {minutes}분"
    return f"남은 약 {hours}시간 {minutes}분"


def build_header(video_name: str, model_id: str, language: str, compute_type: str) -> str:
    """스크립트 파일 머리 — 원본/모델/언어 메타데이터 블록."""
    return "\n".join(
        [
            "# 대화 스크립트",
            f"# 원본: {video_name}",
            f"# 모델: {model_id} (faster-whisper, {compute_type}) / 언어: {language}",
        ]
    )


def build_footer(segment_count: int, elapsed_sec: float) -> str:
    """스크립트 파일 꼬리 — 세그먼트 수/소요 시간 요약."""
    return f"# 완료: 세그먼트 {segment_count}개, 소요 {int(elapsed_sec)}초"


SRT_EXTENSION = ".srt"
SMI_EXTENSION = ".smi"
MIN_SUBTITLE_SEC = 1.0
DEFAULT_LAST_SUBTITLE_SEC = 3.0
_SAMI_STYLE = (
    '<STYLE TYPE="text/css">\n'
    "<!--\n"
    "P { margin-left:8pt; margin-right:8pt; font-size:18pt; "
    "color:#FFFFFF; background-color:#000000; }\n"
    ".KRCC { Name:한국어; lang:ko-KR; SAMIType:CC; }\n"
    "-->\n"
    "</STYLE>"
)


def format_srt_timestamp(seconds: float) -> str:
    """초를 SRT 시각 HH:MM:SS,mmm(쉼표 밀리초)으로 변환한다."""
    total_ms = max(int(round(seconds * 1000)), 0)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def format_srt(rows) -> str:
    """SRT 본문 — 번호/타임코드/문장 블록(빈 줄 구분)."""
    blocks = []
    for number, (start, end, text) in enumerate(rows, start=1):
        stamp = f"{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}"
        blocks.append(f"{number}\n{stamp}\n{text.strip()}\n")
    return "\n".join(blocks)


def format_smi(rows, title: str = "") -> str:
    """SAMI 본문 — KRCC 스타일 + SYNC(밀리초), 마지막은 빈 SYNC로 종료 표시."""
    lines = [
        "<SAMI>",
        "<HEAD>",
        f"<TITLE>{html.escape(title)}</TITLE>",
        _SAMI_STYLE,
        "</HEAD>",
        "<BODY>",
    ]
    for start, _end, text in rows:
        lines.append(_sami_sync(start, html.escape(text)))
    if rows:
        lines.append(_sami_sync(rows[-1][1], "&nbsp;"))
    lines.extend(["</BODY>", "</SAMI>"])
    return "\n".join(lines)


def _sami_sync(seconds: float, text: str) -> str:
    """SAMI 동기화 태그 1행 — Start는 밀리초 정수."""
    return f"<SYNC Start={int(round(seconds * 1000))}><P Class=KRCC>{text}</P></SYNC>"


def parse_txt_segments(txt: Path) -> list[tuple[float, str]]:
    """완성본 TXT에서 (시작초, 문장) 목록을 읽는다 — # 행(헤더/푸터)은 무시."""
    rows: list[tuple[float, str]] = []
    for line in txt.read_text(encoding="utf-8").splitlines():
        match = SEG_RE.match(line)
        if match:
            stamp = tuple(int(part) for part in match.groups())
            rows.append((_stamp_seconds(stamp), line[match.end():].strip()))
    return rows


def infer_ends(rows, video_duration: float | None = None):
    """시작-only 행에 종료 시각을 부여한다 — 다음 시작, 최소 1초, 마지막은 duration(부적합 시 +3초)."""
    ended: list[tuple[float, float, str]] = []
    for index, (start, text) in enumerate(rows):
        if index + 1 < len(rows):
            end = max(rows[index + 1][0], start + MIN_SUBTITLE_SEC)
        else:
            fallback = start + DEFAULT_LAST_SUBTITLE_SEC
            usable = video_duration is not None and video_duration > start
            end = video_duration if usable else fallback
        ended.append((start, end, text))
    return ended


def write_subtitles(video: Path, rows, formats) -> list[Path]:
    """없는 자막만 기록한다 — SRT=utf-8, SMI=utf-8-sig(BOM)."""
    writers = {
        "srt": (SRT_EXTENSION, "utf-8"),
        "smi": (SMI_EXTENSION, "utf-8-sig"),
    }
    builders = {"srt": lambda: format_srt(rows), "smi": lambda: format_smi(rows, title=video.name)}
    written: list[Path] = []
    for fmt in formats:
        extension, encoding = writers[fmt]
        target = video.with_suffix(extension)
        try:
            with target.open("x", encoding=encoding) as fh:
                fh.write(builders[fmt]())
        except FileExistsError:
            if target.is_file():
                continue
            raise
        written.append(target)
    return written


def generate_subtitles_from_txt(txt: Path, video: Path, formats, video_duration: float | None = None) -> list[Path]:
    """기존 TXT에서 자막을 만든다 — 이미 있는 자막(파일)은 건너뜀(수동 편집 보호). 기록한 경로 반환."""
    extensions = {"srt": SRT_EXTENSION, "smi": SMI_EXTENSION}
    todo = tuple(fmt for fmt in formats if not video.with_suffix(extensions[fmt]).is_file())
    if not todo:
        return []
    rows = infer_ends(parse_txt_segments(txt), video_duration)
    if not rows:  # 세그먼트 0개(무음/음악) — 빈 자막 파일을 남기지 않는다
        return []
    return write_subtitles(video, rows, todo)


def collect_txts(folder: Path) -> list[Path]:
    """폴더 안의 txt 파일을 이름순으로 반환한다 (하위 폴더 비재귀)."""
    if not folder.is_dir():
        raise FileNotFoundError(f"대상 폴더가 없습니다: {folder}")
    return sorted(p for p in folder.glob("*.txt") if p.is_file())


def collect_videos(folder: Path) -> list[Path]:
    """폴더 바로 아래의 영상·오디오 파일을 이름순으로 반환한다."""
    if not folder.is_dir():
        raise FileNotFoundError(f"대상 폴더가 없습니다: {folder}")
    return sorted(
        p for p in folder.iterdir() if p.suffix.lower() in MEDIA_SUFFIXES and p.is_file()
    )


def transcript_path_for(video: Path) -> Path:
    """영상과 같은 폴더의 완성본 스크립트(.txt) 경로."""
    return video.with_suffix(".txt")


def partial_path_for(video: Path) -> Path:
    """변환 진행 중 임시 출력 경로(.txt.part) — 완료 시 .txt로 이름 변경."""
    return video.with_name(video.stem + ".txt.part")


def is_complete(video: Path) -> bool:
    """완성본 .txt가 이미 있으면 True (재실행 시 스킵 판정)."""
    return transcript_path_for(video).is_file()


def output_conflict(video: Path) -> bool:
    """동명 원본이 여럿이거나 기존 TXT·PART가 이 영상의 결과인지 확인할 수 없으면 보류한다."""
    if any(video.with_suffix(ext).is_file() for ext in MEDIA_SUFFIXES if ext != video.suffix.lower()):
        return True
    for target in (transcript_path_for(video), partial_path_for(video)):
        if target.is_symlink():
            return True
        try:
            with target.open(encoding="utf-8-sig") as fh:
                header = fh.readline(1024).rstrip("\r\n")
                source = fh.readline(1024).rstrip("\r\n")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            return True
        if header != "# 대화 스크립트" or source.casefold() != f"# 원본: {video.name}".casefold():
            return True
    return False


def plan_for(video: Path, failed_videos: frozenset[Path] = frozenset()) -> str:
    """영상 1개의 다음 동작을 결정한다: transcribe | skip | retranscribe.

    같은 원본 경로의 검증 FAIL만 재변환한다.
    """
    if not is_complete(video):
        return PLAN_TRANSCRIBE
    if video in failed_videos:
        return PLAN_RETRANSCRIBE
    return PLAN_SKIP


@dataclass
class VerifyResult:
    """검증 판정 — issues가 비어 있으면 ok."""

    ok: bool
    issues: list[str]


def _stamp_seconds(stamp: tuple[int, int, int]) -> int:
    """(시, 분, 초) 튜플을 초로 환산한다."""
    return stamp[0] * 3600 + stamp[1] * 60 + stamp[2]


def _footer_count(lines: list[str]) -> int | None:
    """푸터('# 완료: 세그먼트 N개 ...')에서 N을 읽어 반환한다 (없으면 None)."""
    footer = next((ln for ln in reversed(lines) if ln.startswith("# 완료:")), None)
    if footer is None:
        return None
    match = re.search(r"세그먼트 (\d+)개", footer)
    return int(match.group(1)) if match else None


def _stamp_issues(
    stamps: list[tuple[int, int, int]],
    duration_sec: float | None,
    silence_class: bool = True,
) -> list[str]:
    """타임스탬프 파생 검사 — 역순(항상)/시작·커버리지·갭(silence_class일 때만).

    시작 기준은 묵음 갭 한도(600초) — 인트로 "공백"은 미세 노이즈를 포함해 진폭 기반
    lead-in이 0으로 측정될 수 있어 고정 60초는 오타견했다(사용자 버그, 2026-11-23 재현).
    silence_class=False(오디오 무손실 확인)면 무음 휴리스틱 3종은 오타견이므로 생략한다 —
    AFK 12.8분·잔잔한 종료도 정상 판정(사용자 버그, 2026-11-29 실측).
    """
    issues: list[str] = []
    if not all(a <= b for a, b in zip(stamps, stamps[1:])):
        issues.append("타임스탬프 역순")
    if not silence_class:
        return issues
    # 시작 기준과 갭 한도를 일부러 공유 — B안 계약(정각 600초까지 허용, 갭 검사의 >와 정렬)
    if _stamp_seconds(stamps[0]) > MAX_GAP_SEC:
        issues.append(
            f"시작 시각 기준 초과 (기준 {format_timestamp(MAX_GAP_SEC)}"
            f" / 첫 줄 {format_timestamp(_stamp_seconds(stamps[0]))})"
        )
    if duration_sec is None or duration_sec < 60:
        return issues
    seconds = [_stamp_seconds(stamp) for stamp in stamps]
    needed = duration_sec - COVERAGE_SLACK_SEC
    if seconds[-1] < needed:
        issues.append(
            f"종료 커버리지 부족 (마지막={format_timestamp(seconds[-1])} / 필요≥{format_timestamp(needed)})"
        )
    gaps = [b - a for a, b in zip(seconds, seconds[1:])]
    if gaps and max(gaps) > MAX_GAP_SEC:
        issues.append(f"묵음 갭 초과 (최대 {max(gaps)}초 / 한도 {MAX_GAP_SEC}초)")
    return issues


def verify_transcript(
    txt: Path,
    video_stem: str,
    duration_sec: float | None,
    audio_complete: bool = False,
) -> VerifyResult:
    """완성본 txt의 무결성을 검사한다 — 설계 §7의 7항목(읽기/헤더/푸터/역순/시작/커버리지/갭 + part 잔존).

    audio_complete=True는 "추출이 손상 패킷 스킵 없이 온전히 완료됨"이 확인된 경우 —
    이때만 무음 휴리스틱(시작·커버리지·갭)을 생략한다. False(유실·미확인 기존 파일)는
    엄격 유지 — FAIL 시 재드롭 재변환으로 자가 치유된다.
    """
    issues: list[str] = []
    if txt.with_suffix(".txt.part").exists():
        issues.append(".txt.part 잔존 — 완성 계약 위반")
    try:
        lines = txt.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(f"txt 읽기 실패: {type(exc).__name__}")
        return VerifyResult(False, issues)
    if len(lines) < 2 or lines[0] != "# 대화 스크립트" or video_stem not in lines[1]:
        issues.append("헤더 원본명 불일치")
    stamps = [tuple(map(int, match.groups())) for line in lines if (match := SEG_RE.match(line))]
    footer = _footer_count(lines)
    if footer != len(stamps):
        issues.append(f"푸터 세그먼트 수 불일치 (푸터={footer} / 실제={len(stamps)})")
    if not stamps:
        if duration_sec is not None and duration_sec >= 60:
            issues.append("세그먼트 없음 — 음성 미검출 또는 오디오 유실 (커버리지 판정 불가)")
    else:
        issues.extend(_stamp_issues(stamps, duration_sec, silence_class=not audio_complete))
    return VerifyResult(not issues, issues)


@dataclass(frozen=True)
class TranscribeConfig:
    """전사 옵션 묶음 — 검증된 파이프라인의 고정값(품질 동일성 계약)이 기본값이다."""

    model_id: str = "large-v3-q5_0"
    language: str = "ko"
    compute_type: str = "int8"
    beam_size: int = 5
    cpu_threads: int | None = None


@dataclass
class TranscribeOutcome:
    """영상 1개의 전사 결과 요약."""

    segment_count: int
    elapsed_sec: float
    duration_sec: float
    cancelled: bool
    subtitle_rows: tuple[tuple[float, float, str], ...] = ()
    audio_complete: bool = True  # 오디오 무손실(손상 스킵 0건) — CPU 경로는 디코더 오류 시 예외로 실패하므로 완료=무손실


ProgressCB = Callable[[float, float, int], None]


def _write_segments(
    fh: TextIO,
    segments: object,
    total_sec: float,
    on_progress: ProgressCB | None,
    cancel_event: threading.Event | None,
    subtitle_rows: list[tuple[float, float, str]] | None = None,
) -> tuple[int, bool]:
    """세그먼트를 순회 기록한다 — (기록 수, 취소 여부).

    빈 텍스트는 건너뛰고, 취소는 세그먼트 경계에서만 확인한다 (완성 계약: 취소 시 footer 미기록).
    subtitle_rows가 주어지면 기록된 세그먼트의 (시작, 종료, 텍스트)를 수집한다 — 자막 출력용.
    """
    count = 0
    for seg in segments:
        if cancel_event is not None and cancel_event.is_set():
            return count, True
        if not seg.text.strip():
            continue
        fh.write(format_segment(seg.start, seg.text) + "\n")
        if subtitle_rows is not None:
            subtitle_rows.append((seg.start, seg.end, seg.text.strip()))
        count += 1
        if on_progress is not None:
            on_progress(float(seg.end), total_sec, count)
    return count, False


def transcribe_video(
    model: object,
    video: Path,
    config: TranscribeConfig,
    on_progress: ProgressCB | None = None,
    cancel_event: threading.Event | None = None,
) -> TranscribeOutcome:
    """영상 1개를 전사해 .txt 완성본을 남긴다 — model은 faster-whisper와 동일 인터페이스면 무엇이든 된다.

    취소 시 .part를 남기고(미완료 계약) txt를 만들지 않는다. 정상 완료만 .part→.txt rename.
    """
    started = time.monotonic()
    partial = partial_path_for(video)
    segments, info = model.transcribe(
        str(video),
        language=config.language,
        beam_size=config.beam_size,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    total = float(info.duration or 0)
    subtitle_rows: list[tuple[float, float, str]] = []
    with partial.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(build_header(video.name, config.model_id, config.language, config.compute_type))
        fh.write("\n\n")
        count, cancelled = _write_segments(fh, segments, total, on_progress, cancel_event, subtitle_rows)
        if not cancelled:
            fh.write("\n")
            fh.write(build_footer(count, time.monotonic() - started))
    if cancelled:
        return TranscribeOutcome(count, time.monotonic() - started, total, True)
    partial.replace(transcript_path_for(video))
    return TranscribeOutcome(
        count, time.monotonic() - started, total, False, subtitle_rows=tuple(subtitle_rows)
    )


def load_model(config: TranscribeConfig):
    """faster-whisper 모델을 지연 임포트해 로드한다 (CPU 고정 — 검증된 조합)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise SystemExit("faster-whisper가 설치되어 있지 않습니다: pip install -r requirements.txt") from exc
    # GPU 전용 양자화 id(q5_0/f16)는 faster-whisper에 존재하지 않는다 — CPU는 동일 base 모델로 로드(결과 동일)
    fw_model_id = {"large-v3-q5_0": "large-v3", "large-v3-f16": "large-v3"}.get(config.model_id, config.model_id)
    return WhisperModel(
        fw_model_id,
        device="cpu",
        compute_type=config.compute_type,
        cpu_threads=config.cpu_threads or os.cpu_count() or 4,
        num_workers=1,
    )


def probe_duration(video: Path) -> float | None:
    """영상 길이(초)를 PyAV 메타데이터에서만 읽어 반환한다 — 실패 시 None (UI '길이 알 수 없음'용).

    프로브는 UI 표시용 베스트에포트이므로 모든 실패를 None으로 수렴시키는 것이 이 함수의 계약이다.
    """
    try:
        import av

        with av.open(str(video)) as container:
            if container.duration:
                return container.duration / av.time_base
            stream_seconds = [
                float(stream.duration * stream.time_base)
                for stream in container.streams
                if stream.duration is not None and stream.time_base is not None
            ]
            return max(stream_seconds) if stream_seconds else None
    except Exception:  # noqa: BLE001 — 비미디어/손상/부재 파일 전부 None이 계약
        return None


_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def prevent_sleep() -> None:
    """변환 실행 중 시스템 절전만 임시 방지한다 (디스플레이는 정상 동작, 시스템 설정 무변경)."""
    ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)


def allow_sleep() -> None:
    """prevent_sleep을 해제한다 — 반드시 finally에서 짝지어 호출한다."""
    ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
