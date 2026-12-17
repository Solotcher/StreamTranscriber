"""장시간 방송 검증 도구(P16-08/P1.7) — 제품 경로(transcribe_chunked) 벤치마크.

공개 저장소에서 재현 가능한 독립 실행 도구다. 비공개 입력 경로를 인자로 받고
익명 집계만 파일로 남긴다(전사 원문은 저장하지 않는다 -- local-only 실행).

사용:
  python benchmark_tool.py <출력-디렉터리> <입력 mp4|wav> [--chunk-sec 120]
      [--overlap-sec 5] [--job-dir 경로]
산출: <출력>/chunked-result.json — 상태·무결성·청크 집계·경고(원문 제외).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))
import cohere_chunked_engine as chunked  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    media = Path(argv[2])
    chunk_sec, overlap_sec, job_arg = 120.0, 5.0, None
    rest = argv[3:]
    for i, arg in enumerate(rest):
        if arg == "--chunk-sec" and i + 1 < len(rest):
            chunk_sec = float(rest[i + 1])
        elif arg == "--overlap-sec" and i + 1 < len(rest):
            overlap_sec = float(rest[i + 1])
        elif arg == "--job-dir" and i + 1 < len(rest):
            job_arg = Path(rest[i + 1])
    started = time.monotonic()
    if media.suffix.lower() != ".wav":
        # 제품과 동일 공유 추출기 — mp4 등 컨테이너 지원
        from whisper_cpp_engine import extract_audio_to_wav
        wav_path = out / "source.wav"
        duration, complete = extract_audio_to_wav(media, wav_path)
        print(f"extracted {duration:.1f}s complete={complete}", flush=True)
    else:
        wav_path = media
    result = chunked.transcribe_chunked(
        wav_path, _model_path(), _cli_path(),
        chunk_sec=chunk_sec, overlap_sec=overlap_sec, job_dir=job_arg)
    elapsed = time.monotonic() - started
    report = {
        "status": result.status, "audio_complete": result.audio_complete,
        "input_range_verified": result.input_range_verified,
        "inference_complete": result.inference_complete,
        "output_valid": result.output_valid,
        "planned": result.planned_chunks, "attempted": result.attempted_chunks,
        "ok_chunks": result.ok_chunks, "failed": result.failed_chunks,
        "recovered": result.recovered_truncations,
        "unrecovered": result.unrecovered_truncations,
        "duration_sec": round(result.duration_sec, 3),
        "elapsed_sec": round(elapsed, 2),
        "rtf": round(result.duration_sec / elapsed, 2) if elapsed else None,
        "segments": len(result.segments),
        "chars": sum(len(t) for _, _, t in result.segments),
        "structural_errors": list(result.structural_errors),
        "warnings": list(result.warnings),
        "engine_by_chunk": {c.first: c.engine for c in result.chunks
                            if c.engine != "cohere"},  # 폴백 사용 청크만 기록
        # 전사 원문은 저장하지 않는다 — 익명 집계만 공개 대상
    }
    (out / "benchmark-result.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _model_path() -> Path:
    """Cohere Q8_0 모델 — 개발 실험 자산 우선, 없으면 앱 캐시 계약 경로."""
    local = Path(r"C:\Users\User\st-exp\models\cohere-transcribe-2.0-Q8_0.gguf")
    if local.exists():
        return local
    import cohere_cpp_engine as adapter
    return adapter.model_path_for("cohere-transcribe-2.0-Q8_0")


def _cli_path() -> Path:
    """transcribe.cpp CLI — 개발 실험 자산 경로. 부재 시 명확히 실패한다."""
    local = Path(r"C:\Users\User\st-exp\transcribe.cpp\build\bin\Release\transcribe-cli.exe")
    if not local.exists():
        raise FileNotFoundError(f"transcribe-cli.exe 부재: {local}")
    return local


if __name__ == "__main__":
    sys.exit(main(sys.argv))
