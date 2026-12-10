# 손상 패킷 건너뛰기(err-resilient 추출) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 녹화 비정상 종료로 마지막 패킷이 손상된 영상(사용자 파일: 4시간 26분 녹화물, 손상 1패킷=맨 끝 0.1초)도 전사할 수 있게 한다 — 오디오 디코드 시 손상 패킷을 건너뛰고 나머지를 그대로 추출한다.

**Architecture:** `extract_audio_to_wav`의 디코드 루프에서 `packet.decode()`를 `av.error.InvalidDataError` 한정 try/except로 감싸 건너뛴다(continue). 나머지 계약(반환 float·스트리밍 기록) 무변경. 스킵은 조용히 수행 — 로그 채널이 없고 손상 0.1초는 사용자 관점 무의미(로깅 확장은 별도 과제).

**Tech Stack:** Python 3.12 (.venv), PyAV(av 15.1.0), pytest 152 기반

**Spec:** 사용자 보고 + 진단 실증(.tmp\diag_video.py·scan_corrupt.py — 손상 1패킷 @15,937.9초, 건너뛰기로 전 구간 디코드 실증). 사용자 승인: "지금 수정" (2026-11-27).

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- TDD, 게이트: `pytest tests/ -q --basetemp=".tmp/pytest-tmp"` (%TEMP% ACL 잠금 우회 — 11-23 룰링)
- 커밋 전 전체 게이트 확인
- 종료 시 exe 재빌드 + 스모크 (빌드 전 실행 중 프로세스 확인 — 11-23 룰링)

## Review Focus

- **손상 패킷 1개가 전사 전체를 중단시키지 않는다** → Task 1의 손상-사이-정상 패킷 시나리오가 핀
- **손상 앞뒤 정상 패킷의 오디오는 무손실 기록**된다 → wav 프레임 수 단정이 핀
- **건너뛰기가 아닌 오류는 그대로 전파**된다(정적 결함 은폐 금지) → InvalidDataError 한정 catch가 핀

---

### Task 1: 디코드 루프 손상 패킷 스킵

**Files:**
- Modify: `whisper_cpp_engine.py` (`extract_audio_to_wav` 디코드 루프)
- Test: `tests/test_gpu_wav.py` (추가)

**Interfaces:** extract_audio_to_wav(video, out_wav) → float 무변경

- [ ] **Step 1: 실패 테스트** — tests/test_gpu_wav.py에 추가 (페이크 av: 정상-손상-정상 패킷 시퀀스)

```python
def test_skips_corrupt_packets(monkeypatch, tmp_path):
    """녹화 비정상 종료 — 손상된 패킷은 건너뛰고 나머지는 전부 기록한다(2026-11-27 진단)."""
    import sys
    import types

    import av as real_av
    import numpy as np

    import whisper_cpp_engine as wce

    class FakeFrame:
        def __init__(self, value):
            self._value = value

        def to_ndarray(self):
            return np.full((1, 160), self._value, dtype=np.int16)

    def make_packet(kind, value):
        if kind == "corrupt":
            def decode():
                raise real_av.error.InvalidDataError(
                    1094995529, "Invalid data found when processing input", None, None
                )
            return types.SimpleNamespace(decode=decode)
        frame = FakeFrame(value)
        return types.SimpleNamespace(decode=lambda: iter([frame]))

    fake_av = types.SimpleNamespace()
    fake_av.error = real_av.error
    fake_av.AudioResampler = lambda **k: types.SimpleNamespace(resample=lambda f: [f])
    fake_av.open = lambda path: types.SimpleNamespace(
        streams=types.SimpleNamespace(audio=[object()]),
        demux=lambda s: iter([make_packet("good", 100), make_packet("corrupt", None), make_packet("good", 300)]),
        close=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "av", fake_av)

    out = tmp_path / "out.wav"
    duration = extract_audio_to_wav(tmp_path / "in.wav", out)
    with wave.open(str(out), "rb") as wf:
        assert wf.getnframes() == 320  # 손상 앞뒤 정상 패킷 2개(160×2)만 기록
    assert abs(duration - 320 / 16000) < 1e-6
```

- [ ] **Step 2: RED 확인** — `pytest tests/test_gpu_wav.py::test_skips_corrupt_packets -v` → FAIL(InvalidDataError 전파)

- [ ] **Step 3: 구현** — 디코드 루프를 `try: frames = packet.decode() / except av.error.InvalidDataError: continue` 구조로 교체(주석에 2026-11-27 진단 사례 기록)

- [ ] **Step 4: GREEN 확인** — 동일 명령 + `pytest tests/test_gpu_wav.py -q` 전부 PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: skip corrupt audio packets during extraction"`

### Task 2: 게이트 + 재빌드 + 스모크 + 로그

- [ ] **Step 1:** 전체 게이트 PASS
- [ ] **Step 2:** 실행 중 프로세스 확인 후 `.\build.ps1` BUILD OK
- [ ] **Step 3:** 스모크(10초 생존)
- [ ] **Step 4:** `logs\work.log` 7필드 기록, 최종 리뷰(신규 서브에이전트) 후 보고
