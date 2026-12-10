# VAD 제거(대화 유실 해소) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** silero VAD가 노래·캐릭터 비트 구간을 비음성으로 게이트해 대화를 유실하는 문제(2026-12-02 실측: "몰라! 병원 알아서 갈게!" 유실, VAD-off 재전사로 복원 확인)를 해소한다 — whisper-cli에 전체 오디오를 전달한다.

**Architecture:** build_cli_args에서 VAD 인자 제거 + VAD 모델 다운로드·경로·상수 제거(죽은 코드). 트레이드오프: BGM 가사 혼입 증가는 수용(사용자 결정 — "일단 A로 테스트, 쓸데없는 게 많으면 대안 검토").

**Tech Stack:** Python 3.12 (.venv), PyAV, whisper-cli v1.9.5 Vulkan, pytest 157 기반

**Spec:** 진단 실증(.tmp\diag_h.py·diag_coverage.py·retest_missed.py·vad_thresh_test.py — VAD켬 3구간 0세그먼트 vs VAD끔 19·10·1세그먼트, 임계값 0.25까지 게이트) + 사용자 승인("일단 A로 진행"). 종단 증거: VAD-off 전체 재전사에서 [00:15:24] "몰라! 병원 알아서 갈게!" 복원, 252→666 세그먼트.

## Global Constraints

- 로컬 커밋만 — 원격 푸시 금지 (장부 Ruling 2026-11-05)
- TDD, 게이트: `pytest tests/ -q --basetemp=".tmp/pytest-tmp"`, 커밋 전 전체 게이트
- 종료 시 exe 재빌드 + 스모크 (빌드 전 실행 중 프로세스 확인)

## Review Focus

- **--vad/-vm 인자가 CLI에 절대 포함되지 않는다** → Task 1의 부정 단정이 핀
- **VAD 모델 다운로드·경로 잔존이 없다**(죽은 코드 금지) → Task 1 grep 0건이 핀
- **build_cli_args의 나머지 계약(ko/beam5/no-context/-pp/-oj)은 무변경** → 기존 test_gpu_cli 핀 유지가 핀

---

### Task 1: build_cli_args VAD 제거 + VAD 모델 계약 제거

**Files:**
- Modify: `whisper_cpp_engine.py`(build_cli_args·transcribe_video_gpu의 VAD 다운로드·VAD 상수·vad_model_path), `tests\test_gpu_cli.py`, `tests\test_gpu_paths.py`, `README.md:31`
- Test: `tests\test_gpu_cli.py`(부정 단정으로 교체)

**Interfaces:**
- Produces: `build_cli_args(model: Path, wav: Path, out_prefix: Path) -> list[str]` — vad_model 파라미터 제거
- 호출부: transcribe_video_gpu 내 build_cli_args(model_path, wav_path, out_prefix)

- [ ] **Step 1: 실패 테스트** — tests/test_gpu_cli.py의 VAD 핀을 부정 단정으로 교체

```python
def test_build_cli_args_excludes_vad():
    """2026-12-02 — silero VAD가 노래·비트 구간을 게이트해 대화를 유실(실측) → VAD 제거."""
    args = build_cli_args(
        model=Path(r"C:\m\ggml-large-v3-q5_0.bin"),
        wav=Path(r"C:\t\audio.wav"),
        out_prefix=Path(r"C:\t\out"),
    )
    assert "--vad" not in args and "-vm" not in args  # 유실 원인 제거
    assert args[:6] == [str(Path(r"C:\m\ggml-large-v3-q5_0.bin")), "-f", str(Path(r"C:\t\audio.wav"))] or "-m" in args
```

(실제 편집은 기존 test 구조에 맞춰 기존 핀 테스트를 수정하는 형태로 — `assert "--vad" not in args` + 나머지 인자 유지 단정)

- [ ] **Step 2: RED 확인** — `pytest tests/test_gpu_cli.py -v` → FAIL(현재 --vad 포함)

- [ ] **Step 3: 구현** — ①build_cli_args에서 vad_model 파라미터·`--vad`,`-vm` 인자 제거, docstring에 사유 기록 ②transcribe_video_gpu의 `_ensure_model(vad_model_path(), ...)` 2줄 삭제 ③VAD_MODEL_FILENAME/URL/SIZE·vad_model_path 삭제 ④test_gpu_paths의 VAD 핀 삭제 ⑤README.md:31에서 VAD 문구 제거

- [ ] **Step 4: GREEN 확인** — `pytest tests/ -q --basetemp=".tmp/pytest-tmp"` 전부 PASS

- [ ] **Step 5: 커밋** — `git commit -m "fix: drop vad gating that silently lost dialogue"`

### Task 2: 게이트 + 재빌드 + 스모크 + 로그

- [ ] **Step 1:** 전체 게이트 PASS
- [ ] **Step 2:** 실행 중 프로세스 확인 후 `.\build.ps1` BUILD OK
- [ ] **Step 3:** 스모크(10초 생존)
- [ ] **Step 4:** `logs\work.log` 7필드 기록, 최종 리뷰(신규 서브에이전트) 후 보고
