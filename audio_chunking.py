"""장시간 오디오 청킹 계획 — 샘플 인덱스 기반, 발화 삭제 없음(P15-02).

원본 미디어의 PCM(16kHz mono s16)을 청크로 나누는 계획만 담당한다.
실제 PCM은 파일에서 순차 읽는다(RAM 전체 적재 금지). 무음 탐지는
경계 선택의 보조 수단이며, 어떤 발화 구간도 삭제하지 않는다.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass

RATE = 16000
# P15-01 결론: 512토큰 상한은 반복 루프로 도달하므로, 상한 도달 청크의 적응형
# 재분할이 핵심 방어다. 초기 설정은 지시서 §6 실험 시작점이며 최종 기본값이 아니다.
DEFAULT_CHUNK_SEC = 120.0
DEFAULT_OVERLAP_SEC = 5.0
DEFAULT_MIN_CHUNK_SEC = 10.0  # 최소 청크 길이 — 이보다 짧은 재분할은 금지
DEFAULT_MAX_DEPTH = 3         # 최대 분할 깊이 (무한 재시도 금지)


@dataclass(frozen=True)
class ChunkPlan:
    """청크 계획 — 정수 샘플 인덱스로 경계를 관리해 반올림 누적 오류를 막는다."""

    source: str
    total_samples: int
    chunks: tuple[tuple[int, int], ...]  # (시작 샘플, 종료 샘플) — 종료는 미포함
    chunk_sec: float
    overlap_sec: float

    @property
    def total_sec(self) -> float:
        return self.total_samples / RATE


def plan_chunks(
    total_samples: int,
    *,
    chunk_sec: float = DEFAULT_CHUNK_SEC,
    overlap_sec: float = DEFAULT_OVERLAP_SEC,
) -> list[tuple[int, int]]:
    """전체 샘플을 겹침 있는 청크로 나눈다 — 원본 전체를 덮고, 발화를 삭제하지 않는다.

    경계는 정수 샘플 인덱스로만 계산해 오프셋 누적 반올림 오류를 방지한다.
    마지막 청크가 지정 길이보다 짧아도 정상이다(부분 청크 허용).
    """
    if total_samples <= 0:
        raise ValueError("total_samples는 양수여야 합니다")
    if chunk_sec <= 0 or overlap_sec < 0:
        raise ValueError("chunk_sec은 양수, overlap_sec은 0 이상이어야 합니다")
    step = int(round((chunk_sec - overlap_sec) * RATE))
    if step <= 0:
        raise ValueError("chunk_sec이 overlap_sec보다 커야 합니다")
    chunks: list[tuple[int, int]] = []
    start = 0
    while start < total_samples:
        end = min(start + int(round(chunk_sec * RATE)), total_samples)
        chunks.append((start, end))
        if end >= total_samples:
            break
        start = end - int(round(overlap_sec * RATE))
    return chunks


def plan_file(path, *, chunk_sec: float = DEFAULT_CHUNK_SEC,
              overlap_sec: float = DEFAULT_OVERLAP_SEC) -> ChunkPlan:
    """WAV 파일의 실제 샘플 수로 청크 계획을 생성한다 — 포맷 계약(16kHz mono s16) 검증."""
    with wave.open(str(path), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, RATE):
            raise ValueError(f"16kHz mono s16 WAV가 필요합니다: {path}")
        total = audio.getnframes()
    return ChunkPlan(
        source=str(path), total_samples=total,
        chunks=tuple(plan_chunks(total, chunk_sec=chunk_sec, overlap_sec=overlap_sec)),
        chunk_sec=chunk_sec, overlap_sec=overlap_sec)


def read_chunk(path, first: int, last: int) -> bytes:
    """청크 구간의 PCM 프레임을 파일에서 읽는다 — 원본 전체를 RAM에 올리지 않는다.

    P16-03: 실제 읽은 프레임 수를 검증한다 — 잘린 PCM·손상 헤더의 짧은 읽기를
    조용히 반환하지 않고 손상으로 보고한다(무음 성공과 구분).
    """
    expected_frames = last - first
    with wave.open(str(path), "rb") as audio:
        audio.setpos(first)
        frames = audio.readframes(expected_frames)
    if len(frames) != expected_frames * 2:  # s16 mono: 프레임당 2바이트
        got = len(frames) // 2
        raise ValueError(f"짧은 읽기: {got}/{expected_frames} 프레임 — PCM 손상 의심 ({path})")
    return frames


def write_chunk_wav(pcm: bytes, dest) -> None:
    """청크 PCM을 16kHz mono s16 WAV로 기록한다."""
    with wave.open(str(dest), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(pcm)


def split_range(first: int, last: int, *, depth: int, min_chunk_sec: float = DEFAULT_MIN_CHUNK_SEC) -> list[tuple[int, int]]:
    """상한 도달 청크의 적응형 재분할 — 원본 샘플 범위를 보존한다.

    최소 청크 길이 이하로는 더 자르지 않고, 마지막 조각이 남는 구간은 이전 조각에
    흡수해 어떤 샘플도 누락·중복되지 않게 한다(겹침 없는 균등 분할).
    """
    span = last - first
    if span <= 0:
        raise ValueError("빈 구간은 분할할 수 없습니다")
    min_samples = int(min_chunk_sec * RATE)
    if span <= min_samples or depth <= 0:
        return [(first, last)]
    parts = 1
    while parts * 2 <= 2 ** depth and span // (parts * 2) > min_samples:
        parts *= 2
    if parts == 1:
        return [(first, last)]  # 최소 길이를 지키며 나눌 수 없다 — 단일 유지
    step = span // parts
    ranges: list[tuple[int, int]] = []
    for i in range(parts):
        a = first + i * step
        b = last if i == parts - 1 else a + step
        ranges.append((a, b))
    return ranges
