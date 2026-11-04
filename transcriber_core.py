"""MP4 → 한글 대화 스크립트 TXT 변환의 순수 로직 (GUI와 테스트가 공유하는 계약 모듈).

검증된 원본: Stream Recorder2/execution/transcribe_videos.py — 포맷·경로·판정 규칙을
품질 동일성 계약대로 그대로 이식한다. 엔진 의존(faster-whisper)은 이 모듈의 래퍼 함수로만 접촉한다.
"""

from __future__ import annotations

from pathlib import Path

MODEL_CHOICES: tuple[tuple[str, str], ...] = (
    ("large-v3 (고품질)", "large-v3"),
    ("small (빠름)", "small"),
)

PLAN_TRANSCRIBE = "transcribe"
PLAN_SKIP = "skip"
PLAN_RETRANSCRIBE = "retranscribe"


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


def collect_mp4s(folder: Path) -> list[Path]:
    """폴더 안의 mp4 파일을 이름순으로 반환한다 (하위 폴더 비재귀)."""
    if not folder.is_dir():
        raise FileNotFoundError(f"대상 폴더가 없습니다: {folder}")
    return sorted(p for p in folder.glob("*.mp4") if p.is_file())


def transcript_path_for(video: Path) -> Path:
    """영상과 같은 폴더의 완성본 스크립트(.txt) 경로."""
    return video.with_suffix(".txt")


def partial_path_for(video: Path) -> Path:
    """변환 진행 중 임시 출력 경로(.txt.part) — 완료 시 .txt로 이름 변경."""
    return video.with_name(video.stem + ".txt.part")


def is_complete(video: Path) -> bool:
    """완성본 .txt가 이미 있으면 True (재실행 시 스킵 판정)."""
    return transcript_path_for(video).is_file()


def plan_for(video: Path, failed_stems: frozenset[str] = frozenset()) -> str:
    """영상 1개의 다음 동작을 결정한다: transcribe | skip | retranscribe.

    완성본이 있으면 스킵이 기본이지만, 검증 FAIL로 기록된 stem은 덮어쓰기 재변환 대상이다.
    """
    if not is_complete(video):
        return PLAN_TRANSCRIBE
    if video.stem in failed_stems:
        return PLAN_RETRANSCRIBE
    return PLAN_SKIP
