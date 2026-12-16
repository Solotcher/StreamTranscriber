"""같은 로컬 WAV로 ASR CLI를 순차 실행하고 원본 로그를 보존한다."""

import argparse
import hashlib
import json
import re
import subprocess
import time
import wave
from pathlib import Path


def verified_vulkan_output(run_dir: Path) -> bool:
    """두 실험용 CLI가 실제 Vulkan 실행과 비어 있지 않은 전사를 보고했는지 확인한다."""
    stdout = (run_dir / "stdout.log").read_text(encoding="utf-8", errors="replace")
    stderr = (run_dir / "stderr.log").read_text(encoding="utf-8", errors="replace")
    try:
        if re.search(r"^[ \t]+backend:[ \t]+Vulkan\d+[ \t]*$", stdout, re.M):
            return "run: ok" in stdout.splitlines() and bool(
                (run_dir / "transcript").read_text(encoding="utf-8").strip()
            )
        if re.search(r"^whisper_backend_init_gpu: using Vulkan\d+ backend$", stderr, re.M):
            data = json.loads((run_dir / "transcript.json").read_text(encoding="utf-8"))
            return any(row["text"].strip() for row in data["transcription"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("jobs", type=Path, help="실험 이름 → 실행 파일과 인자 배열(JSON)")
    parser.add_argument("output", type=Path, help="존재하지 않는 결과 디렉터리")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--require-vulkan", action="store_true",
                        help="현재 Cohere/Whisper CLI의 Vulkan 보고와 실제 출력 확인")
    args = parser.parse_args()
    wav = args.wav.resolve(strict=True)
    with wave.open(str(wav), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000):
            parser.error("16 kHz mono PCM s16 WAV가 필요합니다")
        audio_sec = audio.getnframes() / audio.getframerate()
    jobs = json.loads(args.jobs.read_text(encoding="utf-8-sig"))
    if not isinstance(jobs, dict) or not jobs or args.timeout <= 0:
        parser.error("실험 목록과 양수 시간 제한이 필요합니다")
    for name, argv in jobs.items():
        if (not re.fullmatch(r"[a-zA-Z0-9_-]+", name)
                or not isinstance(argv, list)
                or not all(isinstance(arg, str) for arg in argv)
                or "{wav}" not in argv[1:]):
            parser.error(f"잘못된 실험 설정: {name}")
        if not Path(argv[0]).is_absolute() or Path(argv[0]).suffix.lower() in {".cmd", ".bat"}:
            parser.error("실행 파일의 절대 경로가 필요합니다 (.bat/.cmd 제외)")

    with wav.open("rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir(exist_ok=False)
    runs = []
    for name, argv in jobs.items():
        run_dir = output / name
        run_dir.mkdir()
        replacements = {"{wav}": str(wav), "{out}": str(run_dir / "transcript")}
        cmd = [replacements.get(arg, arg) for arg in argv]
        started = time.monotonic()
        rc, error = None, None
        with (run_dir / "stdout.log").open("xb") as stdout, (run_dir / "stderr.log").open("xb") as stderr:
            try:
                rc = subprocess.run(cmd, stdout=stdout, stderr=stderr,
                                    timeout=args.timeout, cwd=run_dir).returncode
            except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                error = f"{type(exc).__name__}: {exc}"
        wall_sec = time.monotonic() - started
        verified = rc == 0 and verified_vulkan_output(run_dir) if args.require_vulkan else None
        runs.append(dict(name=name, argv=cmd, returncode=rc, error=error,
                         wall_sec=wall_sec, verified=verified))
        if error and error.startswith("KeyboardInterrupt:"):
            break
    report = dict(wav_sha256=digest, audio_sec=audio_sec, runs=runs)
    (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    return int(any(run["returncode"] != 0 or run["verified"] is False for run in runs))


if __name__ == "__main__":
    raise SystemExit(main())
