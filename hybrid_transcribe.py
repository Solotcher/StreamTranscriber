"""하이브리드 전사 PoC — Nano 전사 → 의심 구간 탐지 → Whisper 재전사(§8).

독립 실행 도구다. 기존 TXT·자막 파일은 읽지도 쓰지도 않는다.
의심 구간 판정 기준(§8 나열 기반, 에너지 등은 보조 신호로만):
- 발화 공백: 오디오 에너지 대비 전사가 비어 있는 구간
- 비정상적으로 긴 타임스탬프: 한 세그먼트가 지정 상한(초)을 넘김
- 반복 문장: 직전 세그먼트와 정규화 텍스트가 동일
- 모델 불일치는 2차 모델 실행 시점에 자동 확보된다(재전사 결과 비교)
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import struct
import sys
import shutil
import tempfile
import wave
from pathlib import Path

from cohere_cpp_engine import verify_model
from asr_engine_interface import TIMESTAMP_SEGMENT

# Nano 실측 세그먼트는 짧다(합성 288초 입력에서 세그먼트 평균 ~28초). 이 값을 넘으면 의심.
SEGMENT_MAX_SEC = 60.0
# 재전사 여유 구간(초) — 문맥 확보용 앞뒤 패딩
RETRANScribe_PAD_SEC = 3.0


def _audio_energy_profile(wav: Path, bucket_sec: float = 1.0) -> list[float]:
    """버킷별 RMS 에너지(0~1) — 의심 구간 탐지의 보조 신호."""
    energies: list[float] = []
    bucket = int(bucket_sec * 16000)
    with wave.open(str(wav), "rb") as audio:
        while True:
            frames = audio.readframes(bucket)
            if not frames:
                break
            samples = struct.unpack(f"<{len(frames) // 2}h", frames)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples))) / 32768.0
            energies.append(rms)
    return energies


def detect_suspicious(
    segments: list[dict], energy: list[float], audio_sec: float, bucket_sec: float = 1.0,
) -> list[dict]:
    """§8 탐지 후보 기준으로 의심 구간을 반환한다 — 각 항목에 근거(reason)를 남긴다."""
    suspicious: list[dict] = []
    for i, seg in enumerate(segments):
        start, end = seg["start_sec"], seg["end_sec"]
        if end - start > SEGMENT_MAX_SEC:
            suspicious.append(dict(start=start, end=end,
                                   reason=f"긴 타임스탬프 {end - start:.1f}초"))
        normalized = re.sub(r"\s+", "", seg["text"])
        if i > 0 and normalized and normalized == re.sub(r"\s+", "", segments[i - 1]["text"]):
            suspicious.append(dict(start=start, end=end, reason="반복 문장"))
    # 발화 공백: 에너지가 유의미한데 전사가 비어 있는 구간(보조 신호 결합)
    covered = [(s["start_sec"], s["end_sec"]) for s in segments]
    for index, rms in enumerate(energy):
        t0, t1 = index * bucket_sec, (index + 1) * bucket_sec
        if rms < 0.02:
            continue
        if any(s <= t0 and t1 <= e for s, e in covered):
            continue
        suspicious.append(dict(start=t0, end=min(t1, audio_sec),
                               reason=f"전사 공백(에너지 {rms:.3f})"))
    return suspicious


def merge_ranges(ranges: list[tuple[float, float]], pad_sec: float,
                 audio_sec: float) -> list[tuple[float, float]]:
    """재전사 구간 병합 — 패딩을 더해 겹치면 하나로 묶는다(문장 중복 방지)."""
    if not ranges:
        return []
    padded = sorted((max(0.0, a - pad_sec), min(audio_sec, b + pad_sec)) for a, b in ranges)
    merged = [list(padded[0])]
    for a, b in padded[1:]:
        if a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def extract_range_wav(source: Path, start: float, end: float, dest: Path) -> float:
    """전체 WAV에서 [start, end) 구간만 잘라 새 WAV로 기록한다 — 기존 파일 불변."""
    with wave.open(str(source), "rb") as src:
        assert (src.getnchannels(), src.getsampwidth(), src.getframerate()) == (1, 2, 16000)
        first = int(round(start * 16000))
        last = int(round(end * 16000))
        src.setpos(first)
        frames = src.readframes(last - first)
    with wave.open(str(dest), "wb") as dst:
        dst.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        dst.writeframes(frames)
    return len(frames) / 2 / 16000  # s16 모노: 바이트 → 샘플 → 초


engine = None  # 재전사 시점에 cohere_cpp_engine으로 설정(순환 임포트 방지)


def retranscribe_range(
    wav: Path, model: Path, cli: Path, cancel_event=None, timeout_sec: float | None = None,
) -> tuple[str, list[tuple[float, float, str]]]:
    """Cohere 2로 의심 구간을 재전사한다 — 어댑터 계약(verify→spawn→parse)을 재사용한다."""
    module = _engine()
    module.verify_model(model, cancel_event)
    with tempfile.TemporaryDirectory(prefix="st-hybrid-") as temp:
        work = Path(temp)
        # CLI는 cwd 기준 상대 경로만 안정적으로 해석한다(어댑터 실측) — piece를 work로 복사.
        copied = work / wav.name
        shutil.copyfile(wav, copied)
        batch = work / "input.list"
        batch.write_text(f"{copied.name}\n", encoding="utf-8")
        args = [str(cli.resolve()), "--backend", "vulkan", "-m", str(model.resolve()),
                "-l", "ko", "--style", "verbatim", "--timestamps", "segment",
                "--batch", batch.name, "--batch-jsonl"]
        stdout_path, stderr_path = work / "out.jsonl", work / "err.log"
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            proc = module._spawn_popen(args, cwd=work, stdout=stdout, stderr=stderr)
            code = module._wait_for_cli(proc, cancel_event, timeout_sec or 3600)
        if code != 0:
            raise module.CohereEngineError(f"Cohere CLI 비정상 종료: {code}")
        text, segments = module.parse_cohere_output(
            stdout_path.read_text(encoding="utf-8"),
            stderr_path.read_text(encoding="utf-8", errors="replace"),
            wav, wave.open(str(wav), "rb").getnframes() / 16000)
    return text, segments


def _engine():
    """cohere_cpp_engine 모듈을 지연 로딩한다 — 어댑터 계약을 그대로 재사용."""
    global engine
    if engine is None:
        engine = _load_engine()
    return engine


def _load_engine():
    import cohere_cpp_engine as module
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("--nano-model", type=Path, required=True)
    parser.add_argument("--whisper-model", type=Path, required=True, help="Cohere 2 모델(재전사용)")
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="존재하지 않는 결과 디렉터리")
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(exist_ok=False)
    module = _engine()
    module.verify_model(args.nano_model)
    module.verify_model(args.whisper_model)

    # 1. Nano 전체 전사
    with tempfile.TemporaryDirectory(prefix="st-hybrid-") as temp:
        work = Path(temp)
        batch = work / "input.list"
        copied = work / args.wav.name
        shutil.copyfile(args.wav, copied)
        batch.write_text(f"{copied.name}\n", encoding="utf-8")
        args_nano = [str(args.cli.resolve()), "--backend", "vulkan", "-m",
                     str(args.nano_model.resolve()), "-l", "ko", "--style", "verbatim",
                     "--timestamps", "segment", "--batch", batch.name, "--batch-jsonl"]
        stdout_path, stderr_path = work / "out.jsonl", work / "err.log"
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            proc = module._spawn_popen(args_nano, cwd=work, stdout=stdout, stderr=stderr)
            code = module._wait_for_cli(proc, None, 3600)
        if code != 0:
            raise module.CohereEngineError(f"Nano 전사 실패: {code}")
        audio_sec = wave.open(str(args.wav), "rb").getnframes() / 16000
        nano_text, nano_segments = module.parse_cohere_output(
            stdout_path.read_text(encoding="utf-8"),
            stderr_path.read_text(encoding="utf-8", errors="replace"),
            args.wav.resolve(), audio_sec)

    # 2. 의심 구간 탐지
    energy = _audio_energy_profile(args.wav)
    nano_rows = [dict(start_sec=s, end_sec=e, text=t) for s, e, t in nano_segments]
    suspicious = detect_suspicious(nano_rows, energy, audio_sec)

    # 3. 재전사 + 비교
    replacements = []
    for start, end in merge_ranges([(s["start"], s["end"]) for s in suspicious],
                                   RETRANScribe_PAD_SEC, audio_sec):
        piece = args.output / f"piece-{start:.1f}-{end:.1f}.wav"
        piece_sec = extract_range_wav(args.wav, start, end, piece)
        try:
            _, re_rows = retranscribe_range(piece, args.whisper_model, args.cli)
        except module.CohereEngineError as exc:
            replacements.append(dict(start_sec=start, end_sec=end, error=str(exc),
                                     replaced=False))
            continue
        offset_rows = [dict(start_sec=round(s + start, 3), end_sec=round(e + start, 3), text=t)
                       for s, e, t in re_rows]
        old_rows = [r for r in nano_rows if not (r["end_sec"] <= start or r["start_sec"] >= end)]
        replacements.append(dict(
            start_sec=round(start, 3), end_sec=round(end, 3),
            original=[dict(start_sec=r["start_sec"], end_sec=r["end_sec"], text=r["text"])
                      for r in old_rows],
            retranscribed=offset_rows,
            changed=any(r["text"] not in {o["text"] for o in old_rows} for r in offset_rows),
            replaced=False,  # 자동 수정은 후보 — 기본 전사를 덮어쓰지 않는다(§8.7)
        ))

    report = dict(
        audio_sec=round(audio_sec, 3),
        nano=dict(engine_id="transcribe.cpp-vulkan", model="cohere-transcribe-2.0-nano",
                  quantization="Q8_0", timestamp_type=TIMESTAMP_SEGMENT,
                  segments=nano_rows, full_text=nano_text),
        suspicious=suspicious,
        retranscribe=dict(
            ranges=[dict(start_sec=r["start_sec"], end_sec=r["end_sec"],
                         replaced=r.get("replaced", False)) for r in replacements]),
        comparisons=replacements,
    )
    (args.output / "hybrid-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(dict(audio_sec=report["audio_sec"],
                          nano_segments=len(nano_rows), suspicious=len(suspicious),
                          retranscribed=len(replacements)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
