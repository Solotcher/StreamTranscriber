import json
import subprocess
import sys
import wave
from pathlib import Path


def test_benchmark_records_failure_without_stopping_other_engine(tmp_path):
    tool = Path(__file__).resolve().parents[1] / "execution" / "asr_benchmark.py"
    wav = tmp_path / "input.wav"
    with wave.open(str(wav), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(32000))
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({
        "fail": [sys.executable, "-c", "import sys; sys.exit(3)", "{wav}"],
        "pass": [sys.executable, "-c", "print('text: result')", "{wav}"],
    }))
    output = tmp_path / "new-results"
    result = subprocess.run(
        [sys.executable, str(tool), str(wav), str(jobs), str(output)],
        capture_output=True,
    )
    assert (output / "results.json").is_file(), result.stderr.decode()
    rows = json.loads((output / "results.json").read_text())["runs"]
    assert result.returncode == 1
    assert [row["returncode"] for row in rows] == [3, 0]
    assert all(row["wall_sec"] > 0 for row in rows)
    assert (output / "pass" / "stdout.log").read_text().strip() == "text: result"

    jobs.write_text(json.dumps({
        "cpu": [sys.executable, "-c", "print('  backend: CPU\\nrun: ok')", "{wav}"],
        "empty": [sys.executable, "-c", "print('  backend: Vulkan0\\nrun: ok')", "{wav}"],
        "vulkan": [sys.executable, "-c",
                   "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('speech'); "
                   "print('  backend: Vulkan0\\nrun: ok')", "{out}", "{wav}"],
    }))
    checked = tmp_path / "checked-results"
    result = subprocess.run(
        [sys.executable, str(tool), str(wav), str(jobs), str(checked), "--require-vulkan"],
        capture_output=True,
    )
    assert (checked / "results.json").is_file(), result.stderr.decode()
    rows = json.loads((checked / "results.json").read_text())["runs"]
    assert result.returncode == 1
    assert [row["verified"] for row in rows] == [False, False, True]


def test_benchmark_creates_missing_parent_directory(tmp_path):
    tool = Path(__file__).resolve().parents[1] / "execution" / "asr_benchmark.py"
    wav = tmp_path / "input.wav"
    with wave.open(str(wav), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(32000))
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({
        "one": [sys.executable, "-c", "print('  backend: Vulkan0\\nrun: ok')", "{wav}"],
    }))
    output = tmp_path / "deep" / "missing" / "leaf"
    result = subprocess.run(
        [sys.executable, str(tool), str(wav), str(jobs), str(output)],
        capture_output=True,
    )
    assert (output / "results.json").is_file(), result.stderr.decode()
