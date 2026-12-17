"""P16-06 배치 CLI 스텁 — --batch --batch-jsonl 계약을 시뮬레이션한다.

출력은 spawn에서 정확히 1회 기록된다(실제 CLI와 동일). wait는 종료 코드만 반환.
"""
import json
import wave
from pathlib import Path

import cohere_chunked_engine as chunked
import cohere_cpp_engine as adapter


def make_wav(path, seconds):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(int(seconds * 16000) * 2))


def nframes(path):
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes()


def batch_stub(monkeypatch, *, fail_ids=(), error_ids=(), fail_over_frames=None,
               transcripts=None, segments_for=None, row_overrides=None,
               cancel_spawn_from=None, first_spawn_only=False):
    """_spawn_popen을 배치 CLI로 위장하고 spawn 호출 기록을 반환한다.

    - fail_ids: 접두 일치 청크 → 잘림 행(error에 "output truncated" 포함)
    - error_ids: 접두 일치 청크 → 일반 오류 행(잘림 아님 — 재분할 대상 아님)
    - fail_over_frames: 프레임 수 초과 파일 → 잘림 행(길이 기반 실패 시뮬레이션)
    - transcripts: {nframes: text} — 행 텍스트 결정(기본 "발화 {n}")
    - segments_for: (nframes, name) → 세그먼트 목록(None이면 기본 500~2000ms)
    - row_overrides: {파일명: 행 dict} — 행 전체 대체(파일 키는 "file"로 채워짐)
    - cancel_spawn_from: N번째 spawn부터 CohereCancelled 발생(사용자 취소)
    - first_spawn_only: 실패 조건을 첫 번째 spawn에만 적용(재시도 성공 시나리오)
    """
    fail_ids = set(fail_ids)
    error_ids = set(error_ids)
    transcripts = transcripts or {}
    row_overrides = row_overrides or {}
    spawn_calls = []
    state = {"n": 0}

    class FakeProc:
        returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            pass

    def batch_names(argv):
        list_path = Path(argv[argv.index("--batch") + 1])
        return list_path, [Path(ln.strip()).name
                           for ln in list_path.read_text(encoding="utf-8").splitlines()
                           if ln.strip()]

    def spawn(argv, *, cwd, stdout, stderr):
        state["n"] += 1
        if "--batch" in argv:
            list_path, names = batch_names(argv)
            spawn_calls.append(("batch", list(names)))
        else:
            list_path, names = None, []
            spawn_calls.append(("single", []))
        if cancel_spawn_from is not None and state["n"] >= cancel_spawn_from:
            raise adapter.CohereCancelled("사용자 취소(스텁)")
        skip_fails = first_spawn_only and state["n"] > 1
        if "--batch" in argv:
            rows = ['{"type":"batch_header","load_ms":1.0}']
            for name in names:
                wav_path = list_path.parent / name
                n = nframes(wav_path)
                chunk_id = name.replace(".wav", "")
                if name in row_overrides:
                    row = dict(row_overrides[name])
                elif (not skip_fails
                      and (any(chunk_id.startswith(f) for f in fail_ids)
                           or (fail_over_frames is not None and n > fail_over_frames))):
                    row = {"text": "", "segments": [],
                           "error": "output truncated: decode hit the cap"}
                elif any(chunk_id.startswith(f) for f in error_ids):
                    row = {"text": "", "segments": [], "error": "모델 추론 실패"}
                else:
                    segs = (segments_for(n, name) if segments_for else None) or [
                        {"t0_ms": 500, "t1_ms": 2000,
                         "text": transcripts.get(n, f"발화 {n}")}]
                    row = {"text": transcripts.get(n, f"발화 {n}"), "segments": segs}
                row["file"] = str(wav_path)
                rows.append(json.dumps(row, ensure_ascii=False))
            Path(stdout.name).write_text("\n".join(rows) + "\n", encoding="utf-8")
            Path(stderr.name).write_text("", encoding="utf-8")
        return FakeProc()

    monkeypatch.setattr(chunked, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, "abc123"))
    return spawn_calls
