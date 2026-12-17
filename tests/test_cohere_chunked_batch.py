"""P16-06 배치 러너 계약 — 모델 로딩 1회·엄격 JSONL 매핑·개별 오류 분리를 고정한다."""
import json
import re
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import cohere_chunked_engine as chunked
import cohere_cpp_engine as adapter


def make_wav(path, seconds):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(int(seconds * 16000) * 2))


def nframes(path):
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes()


def batch_stub(monkeypatch, *, fail_ids=None, cancel_on=None):
    """_spawn_popen을 스텁 — 배치·단일 모두 CLI 수준에서 처리한다.

    fail_ids: 잘림으로 처리할 청크 ID 접두 집합. cancel_on: 취소를 유발할 이름.
    spawn 호출 목록을 반환해 모델 로딩 횟수(프로세스 수)를 검증할 수 있다.
    """
    fail_ids = fail_ids or set()
    cancel_on = cancel_on or set()
    spawn_calls = []
    spawn_count = {"n": 0}

    class FakeProc:
        returncode = 0

        def __init__(self, argv, cwd, stderr_path):
            self.argv = argv
            self.cwd = cwd
            self.stderr_path = stderr_path
            self.stdout_path = None

        def wait(self, timeout=None):
            self._write_output()
            return 0

        def poll(self):
            return 0

        def kill(self):
            pass

        def _write_output(self):
            spawn_count["n"] += 1
            # P16-05: 잘림은 첫 번째 배치에서만 발생 — 재시도 배치는 성공(비결정적 루프 실측).
            effective_fail = fail_ids if spawn_count["n"] == 1 else set()
            argv = self.argv
            if "--batch" in argv:
                list_path = Path(argv[argv.index("--batch") + 1])
                names = [Path(ln.strip()).name
                         for ln in list_path.read_text(encoding="utf-8").splitlines()
                         if ln.strip()]
                rows = ['{"type":"batch_header","load_ms":1.0}']
                for name in names:
                    wav_path = list_path.parent / name
                    n = nframes(wav_path)
                    chunk_id = name.replace(".wav", "")
                    if any(chunk_id.startswith(f) for f in effective_fail):
                        rows.append(json.dumps({
                            "file": str(wav_path), "text": "",
                            "error": "output truncated: decode hit the cap",
                            "segments": []}, ensure_ascii=False))
                    else:
                        rows.append(json.dumps({
                            "file": str(wav_path), "text": f"발화 {n}",
                            "segments": [{"t0_ms": 500, "t1_ms": 2000,
                                          "text": f"발화 {n}"}]}, ensure_ascii=False))
                self.stdout_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
                self.stderr_path.write_text("", encoding="utf-8")
            else:  # 단일 파일 재시도 — 비결정적 루프는 재실행에서 성공(실측)
                piece = Path(argv[-1])
                n = nframes(piece)
                rows = json.dumps({
                    "file": str(piece), "text": f"재시도 {n}",
                    "segments": [{"t0_ms": 500, "t1_ms": 2000,
                                  "text": f"재시도 {n}"}]}, ensure_ascii=False)
                out = piece.parent / (piece.stem + "-single.txt")
                out.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                self.stdout_path.write_text("", encoding="utf-8")
                self.stderr_path.write_text("", encoding="utf-8")
                self.returncode = 0

    def spawn(argv, *, cwd, stdout, stderr):
        spawn_calls.append("spawn")
        proc = FakeProc(argv, cwd, Path(stderr.name))
        proc.stdout_path = Path(stdout.name)
        # wait를 호출부가 하도록 _run_cli에 위임 — 여기서는 즉시 출력 작성
        proc._write_output()
        return proc

    monkeypatch.setattr(chunked, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, "abc123"))
    # 재귀 재분할 하위 조각이 adapter.transcribe_video_cohere를 통과할 때
    # 모델·CLI 파일 존재 검사를 통과해야 한다 — 더미 파일 생성.
    return spawn_calls
