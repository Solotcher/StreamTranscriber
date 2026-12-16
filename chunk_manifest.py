"""청크별 작업 상태 manifest — 중단 후 재개 지원(P15-05).

지시서 §9 기록 항목: 입력 해시, 엔진·모델·버전·양자화, 청킹 설정, 청크 ID·원본
시간 범위, 상태, 재시도 횟수, 청크별 결과 해시, 최종 검증 상태.
원본 또는 설정이 다른 작업의 부분 결과는 재사용하지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from asr_engine_interface import TIMESTAMP_SEGMENT

MANIFEST_VERSION = 1


def file_sha256(path: Path, cancel_event: threading.Event | None = None,
                chunk_bytes: int = 8 << 20) -> str:
    """파일 SHA-256 — 청크 단위 읽기, 취소 확인 지원."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_bytes):
            if cancel_event is not None and cancel_event.is_set():
                raise KeyboardInterrupt("해시 계산 취소")
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class ChunkRecord:
    chunk_id: str
    first_sample: int
    last_sample: int
    start_sec: float
    end_sec: float
    status: str = "pending"  # pending | ok | truncated | error | cancelled
    attempts: int = 0
    result_sha256: str = ""
    depth: int = 0


@dataclass
class Manifest:
    input_sha256: str
    engine_id: str
    model_id: str
    model_revision: str
    quantization: str
    chunk_sec: float
    overlap_sec: float
    total_samples: int
    chunks: list[ChunkRecord] = field(default_factory=list)
    timestamp_type: str = TIMESTAMP_SEGMENT
    final_verified: bool = False
    created_at: str = ""

    def pending_chunks(self) -> list[ChunkRecord]:
        return [c for c in self.chunks if c.status not in ("ok",)]

    def to_dict(self) -> dict:
        return {"manifest_version": MANIFEST_VERSION, **asdict(self)}

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")


def build_manifest(
    wav: Path, *, engine_id: str, model_id: str, model_revision: str, quantization: str,
    chunk_sec: float, overlap_sec: float, chunk_ranges: list[tuple[int, int]],
    input_sha256: str | None = None, cancel_event: threading.Event | None = None,
) -> Manifest:
    """입력 해시와 청크 계획으로 manifest를 생성한다."""
    sha = input_sha256 or file_sha256(wav, cancel_event)
    manifest = Manifest(
        input_sha256=sha, engine_id=engine_id, model_id=model_id,
        model_revision=model_revision, quantization=quantization,
        chunk_sec=chunk_sec, overlap_sec=overlap_sec,
        total_samples=chunk_ranges[-1][1] if chunk_ranges else 0,
        created_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    for index, (first, last) in enumerate(chunk_ranges):
        manifest.chunks.append(ChunkRecord(
            chunk_id=f"chunk-{index:04d}", first_sample=first, last_sample=last,
            start_sec=round(first / 16000, 3), end_sec=round(last / 16000, 3)))
    return manifest


def load_and_validate(path: Path, *, input_sha256: str, engine_id: str, model_id: str,
                      model_revision: str, quantization: str, chunk_sec: float,
                      overlap_sec: float) -> Manifest | None:
    """기존 manifest를 읽고 설정 일치를 검증한다 — 불일치 시 None(재사용 금지)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("manifest_version") != MANIFEST_VERSION:
        return None
    for key, expected in (("input_sha256", input_sha256), ("engine_id", engine_id),
                          ("model_id", model_id), ("model_revision", model_revision),
                          ("quantization", quantization), ("chunk_sec", chunk_sec),
                          ("overlap_sec", overlap_sec)):
        if data.get(key) != expected:
            return None  # 원본 또는 설정이 다르면 부분 결과 재사용 금지
    chunks = [ChunkRecord(**c) for c in data.get("chunks", [])]
    manifest = Manifest(
        input_sha256=data["input_sha256"], engine_id=engine_id, model_id=model_id,
        model_revision=model_revision, quantization=quantization,
        chunk_sec=chunk_sec, overlap_sec=overlap_sec,
        total_samples=data.get("total_samples", 0), chunks=chunks,
        timestamp_type=data.get("timestamp_type", TIMESTAMP_SEGMENT),
        final_verified=data.get("final_verified", False),
        created_at=data.get("created_at", ""))
    return manifest
