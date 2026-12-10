# Stream Transcriber (방송 스크립트 변환기)

**한국어** | [English](#english)

---

MP4 방송 녹화를 faster-whisper(large-v3)로 한글 타임스탬프 대화 스크립트 TXT로 변환하는 Windows 데스크톱 앱. 전사는 **100% 로컬 GPU**에서 실행되며 오디오는 외부로 전송되지 않습니다.

## 사용법

1. `dist\StreamTranscriber.exe` 더블클릭 (Python 설치 불요)
2. **📁 파일 추가** 또는 **📂 폴더 추가**로 MP4를 목록에 등록 (폴더는 그 안의 mp4 전부) — **영상이나 폴더를 창으로 끌어다 놓아도 추가됩니다**
3. 모델 선택 — 기본 `large-v3 (빠름)`, 정확도 우선은 `large-v3 (고품질)`(다운로드 약 3GB), 경량은 `small (빠름)`
4. **자막: SRT / SMI** 체크박스를 켜면 변환 완료 시 같은 폴더에 `{영상이름}.srt` / `{영상이름}.smi` 자막을 함께 저장합니다. 이미 완료된 영상을 넣고 시작하면 기존 TXT에서 자막만 생성(이미 자막이 있으면 건너뜀). 둘 다 끄면 TXT만 저장(기본)
   - **📝 TXT 파일 / 🗂️ TXT 폴더** 버튼으로 영상 없이 남은 TXT도 자막으로 변환할 수 있습니다(파일 선택 / 폴더 일괄 — 이미 자막이 있으면 건너뜀)
5. 장치 선택 — 기본 `자동(기본)`: GPU 있으면 Vulkan으로, 없으면 CPU로 변환. `GPU(Vulkan)`은 강제, `CPU`는 CPU 고정
6. **▶ 변환 시작** — 파일마다 진행률·남은 시간이 표시되고, 끝난 파일부터 같은 폴더에 `{영상이름}.txt`로 저장
7. 완료된 파일은 자동으로 무결성 검증돼 상태에 **검증 OK / FAIL**이 표시됨

## UI — 스튜디오 테마

- 상단 **상태 카드(대기 / 변환중 / 완료 · OK)**가 실시간으로 집계됩니다. 검증 FAIL·실패·취소는 목록 행 색으로 확인하세요.
- 우측 상단 **테마 ▾** 버튼으로 라이트(latte)/다크(mocha)를 즉시 전환합니다 (선택은 저장되지 않으며 실행 시 다크로 시작).
- 하단 도크: 전체 진행률 + **선택 제거**(목록에서 파일 1개 제거) / **전체 삭제**(대기열만 비움 — 변환된 TXT/자막 파일은 삭제되지 않음, 확인 창 표시).
- 로그 영역은 접혀 있고 마지막 줄만 표시됩니다 — 클릭하면 펼쳐집니다.
- 창 전체 드래그 앤 드롭 지원 (mp4 / 폴더).

## GPU 가속 (whisper.cpp Vulkan)

- AMD·NVIDIA·Intel 그래픽카드를 Vulkan으로 사용 (AMD RX 7600 실측: 6시간 방송 약 2시간 30분 → **약 45분**)
- GPU 경로 첫 실행 시 기본 모델 large-v3 q5_0(약 1.08GB)을 `~\.cache\stream-transcriber\`에 자동 다운로드 — 이후 캐시 재사용. `large-v3 (고품질)` 선택 시 f16(약 3GB) 추가 다운로드
- `자동(기본)`은 GPU 실행이 실패하면 해당 파일부터 CPU로 조용히 계속합니다 (로그에 기록)
- `GPU(Vulkan)`을 강제 선택하면 GPU 오류 시 해당 파일만 실패 처리됩니다 — CPU로 돌리려면 장치를 바꾸세요
- 취소는 GPU 경로에서 즉시 강제 종료됩니다 (CPU 경로와 달리 세그먼트 경계 대기 없음, .txt는 생성되지 않음)

중간에 그만두려면 **■ 취소** (현재 파일의 세그먼트 경계에서 안전 중단). 창을 닫으면 확인 창이 뜹니다.

## 상태 표

| 상태 | 의미 |
|---|---|
| 대기 | 변환 전 |
| 변환 중… | 진행률·남은 시간 표시 |
| 완료 + 검증 OK | 전사 완료 + 무결성 검증 통과 |
| 검증 FAIL — (사유) | txt는 남지만 문제 발견. **다음 "변환 시작"에서 자동으로 덮어쓰기 재변환됨** |
| 완료(기존) | 이미 완성본이 있어 스킵됨 (앱을 다시 켜서 같은 파일을 넣어도 스킵) |
| 취소됨(.part 보존) | 중단됨 — **다음 실행 시 처음부터 재전사** |
| 실패(사유) | 해당 파일만 실패 처리, 나머지는 계속 진행 |

## 꼭 알아둘 것

- **이어하기는 없습니다.** 취소·중단된 파일은 다음 실행에서 처음부터 다시 변환됩니다 (품질 동일성 계약).
- txt는 항상 `.txt.part`에 쓰고 완료 시 원자적으로 `.txt`로 이름이 바뀌므로, `.txt`가 있다면 그 파일은 끝까지 쓰인 것입니다.
- 최초 실행 시 모델이 캐시에 없으면 다운로드됩니다 (기본 large-v3 q5_0 약 1.08GB — 이후 캐시 재사용. 고품질 f16은 약 3GB).
- CPU 변환 실측: 실시간의 약 2.2~2.4배 소요 (6시간 방송 ≈ 2시간 30분). Ryzen 5 5600X 기준.
- 검증 기준: UTF-8, 헤더/푸터 정합, 타임스탬프 오름차순(항상) + 시작·종료 커버리지·묵음 갭 검사(오디오 유실 가능성이 있을 때만 — 온전히 디코드됐으면 생략해 긴 무음 인트로·AFK를 오타견하지 않음).

## 빌드 (개발자)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

- venv(`.venv`)를 만들고 `requirements.txt`를 설치한 뒤 PyInstaller로 `dist\StreamTranscriber.exe`를 만듭니다.
- **사전 준비 (GPU 바이너리)**: `native\whisper-vulkan-x64\`에 whisper.cpp v1.9.5 Vulkan 빌드 산출물
  (whisper-cli.exe, whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu.dll, ggml-vulkan.dll)이 있어야 합니다.
  빌드 방법은 [whisper.cpp 저장소](https://github.com/ggml-org/whisper.cpp)를 참조하세요.
- 고정 의존성: `faster-whisper==1.2.1`, `av==15.1.0` (PyAV 16+는 faster-whisper 1.2.1과 비호환 — 올리지 말 것), `ttkbootstrap==2.2.7` (스튜디오 테마 UI)
- 재현성: 빌드 시 `requirements-lock.txt`가 갱신됩니다.

## 개발

```powershell
.venv\Scripts\python.exe -m pytest tests/     # 핵심 로직 테스트
.venv\Scripts\python.exe gui_app.py           # 개발 모드 실행
```

## Built with AI (개발: 100% AI)

**이 프로젝트는 100% AI로 개발되었습니다.** 코드·테스트·문서·디버깅·코드 리뷰의 모든 줄이 AI 코딩 에이전트가 작성했습니다:

- **모델**: [GLM-5.3-Flash](https://z.ai) (Z.ai) — 기록된 모든 세션(70+ 작업 항목, 2026-11-05 → 2026-12-11)과 머지 전 AI 코드 리뷰에 사용
- **하니스**: [OpenCode](https://opencode.ai) — 스펙 기반 TDD 워크플로(설계 문서 → 구현 계획 → TDD → 머지 전 새 컨텍스트 AI 코드 리뷰)
- **인간 역할**: 코드 작성 없음 — 요구사항·우선순위·실측 하드웨어(AMD RX 7600)·사이클별 최종 수용

모든 변경은 자동화 테스트 스위트(159+ 테스트)로 검증되며, 실패한 실험과 진단을 포함한 전체 개발 로그가 로컬에 기록됩니다.

---

## English

Convert Korean stream VOD recordings (MP4) into timestamped dialogue script TXT files — a Windows desktop app. Transcription runs **100% locally** on your GPU: audio never leaves your machine.

### Usage

1. Double-click `dist\StreamTranscriber.exe` (no Python required)
2. **Add Files** or **Add Folder** to queue MP4s (a folder adds every mp4 inside) — you can also **drag & drop videos or folders onto the window**
3. Model selection — default `large-v3 (fast)`, `large-v3 (high quality)` for accuracy-first runs (~3.1 GB download), or `small (fast draft)`
4. **Subtitles: SRT / SMI** checkboxes save `{video}.srt` / `{video}.smi` alongside the TXT on completion. Dropping an already-converted video regenerates only the subtitles from the existing TXT (skipped when subtitles already exist). Both unchecked = TXT only (default)
   - **TXT File / TXT Folder** buttons convert leftover TXT files into subtitles without the videos (single / batch — skipped when subtitles exist)
5. Device — default `Auto`: GPU (Vulkan) when available, else CPU. `GPU(Vulkan)` forces GPU, `CPU` pins to CPU
6. **Start Conversion** — per-file progress and ETA shown; finished files are saved as `{video}.txt` in the same folder
7. Finished files are automatically integrity-checked and shown as **Verified OK / FAIL**

### UI — Studio Theme

- Top **status cards (Pending / Converting / Done · OK)** update in real time. Verification FAIL / failure / cancellation show as row colors in the queue.
- The **Theme ▾** button in the top-right toggles light (latte) / dark (mocha) instantly (choice not persisted; starts dark).
- Bottom dock: overall progress + **Remove Selected** (one file) / **Clear All** (empties the queue — converted TXT/subtitle files are NOT deleted; confirmation shown).
- The log area is collapsed to the last line — click to expand.
- Whole-window drag & drop (mp4 / folders).

### AI Models

| Path | Engine | Model | Size | Notes |
|---|---|---|---|---|
| **GPU (default)** | [whisper.cpp](https://github.com/ggml-org/whisper.cpp) v1.9.5 Vulkan | **Whisper large-v3, q5_0** | 1.08 GB | fast; accurate for spoken Korean |
| GPU (high quality) | whisper.cpp Vulkan | **Whisper large-v3, f16** | 3.1 GB | full precision, no quantization loss; noticeably better on songs/singing (~15% slower) |
| GPU (light) | whisper.cpp Vulkan | Whisper small, q5_1 | 190 MB | quick drafts |
| **CPU (auto fallback)** | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 1.2.1 (CTranslate2 int8) | Whisper large-v3 | — | same base weights as the GPU path |

- Model weights: OpenAI [Whisper large-v3](https://github.com/openai/whisper) (MIT). Quantized GGUFs come from the official [ggml-org/whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp) repository — auto-downloaded on first use, cached in `~\.cache\stream-transcriber\`.
- **No VAD gating** — the full audio track is transcribed so dialogue over music/singing is never silently dropped (VAD removed 2026-12-02 after measuring that it silently dropped sung/spoken segments).
- A/B measured (2026-12-04): f16 vs q5_0 — f16 eliminated a hallucination loop on a song region and restored missing lyrics; spoken-dialogue quality identical.

### GPU Acceleration (whisper.cpp Vulkan)

- AMD·NVIDIA·Intel GPUs via Vulkan (measured on AMD RX 7600: a 6-hour stream ≈ 2 h 30 m → **~45 min**)
- First GPU run auto-downloads the default model — Whisper large-v3 q5_0 (~1.08 GB) into `~\.cache\stream-transcriber\`, then reuses the cache. `large-v3 (high quality)` additionally downloads f16 (~3 GB)
- `Auto (default)` quietly continues on CPU per-file if GPU execution fails (logged)
- `GPU(Vulkan)` forced mode marks only the failing file as failed — switch the device to CPU to continue
- Cancellation on the GPU path force-kills immediately (no segment-boundary wait, unlike the CPU path; no .txt is created)

To stop mid-run use **■ Cancel** (safe stop at the current file's segment boundary). Closing the window shows a confirmation dialog.

### Status Meanings

| Status | Meaning |
|---|---|
| Pending | queued |
| Converting… | progress + ETA shown |
| Done + Verified OK | transcription finished + integrity check passed |
| Verified FAIL — (reason) | txt exists but a problem was found. **Automatically re-transcribed (overwrite) on the next "Start Conversion"** |
| Done (existing) | a finished file already exists — skipped |
| Cancelled (.part kept) | stopped — **re-transcribed from scratch on the next run** |
| Failed (reason) | only that file fails; the rest continue |

### Good to Know

- **There is no resume.** Cancelled/interrupted files are re-converted from scratch on the next run (quality-parity contract).
- txt is always written to `.txt.part` and atomically renamed to `.txt` on completion — if a `.txt` exists, it was fully written.
- First run downloads the model if not cached (default large-v3 q5_0 ~1.08 GB; high-quality f16 ~3 GB).
- CPU conversion measured: ~2.2–2.4× realtime (6-hour stream ≈ 2 h 30 m). Ryzen 5 5600X.
- Verification: UTF-8, header/footer consistency, timestamp ordering (always) + start/coverage/silence-gap checks (only when audio loss is possible — skipped when the decode is confirmed lossless, so long silent intros and AFK breaks are not false-flagged).

### Build (Developers)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

- Creates a venv, installs `requirements.txt`, and builds `dist\StreamTranscriber.exe` with PyInstaller.
- **Prerequisite (GPU binaries)**: whisper.cpp v1.9.5 Vulkan build artifacts (whisper-cli.exe, whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu.dll, ggml-vulkan.dll) in `native\whisper-vulkan-x64\` — build them from the [whisper.cpp repository](https://github.com/ggml-org/whisper.cpp).
- Pinned dependencies: `faster-whisper==1.2.1`, `av==15.1.0` (PyAV 16+ is incompatible with faster-whisper 1.2.1 — do not upgrade), `ttkbootstrap==2.2.7` (studio theme UI).
- Reproducibility: `requirements-lock.txt` is refreshed on build.

### Development

```powershell
.venv\Scripts\python.exe -m pytest tests/     # core + engine tests
.venv\Scripts\python.exe gui_app.py           # run in dev mode
```

### Built with AI

**This project is 100% AI-developed.** Every line of code, every test, all docs, debugging, and code reviews were written by an AI coding agent:

- **Model**: [GLM-5.3-Flash](https://z.ai) by Z.ai — used in every recorded session (70+ work items, 2026-11-05 → 2026-12-11), including the AI code reviews before each merge
- **Harness**: [OpenCode](https://opencode.ai) running a spec-driven, test-driven workflow — design doc → implementation plan → TDD (watch each test fail first) → fresh-context AI code review before every merge
- **Human role**: zero human-written code — the human provided requirements, prioritization, real-world testing hardware (AMD RX 7600), and final acceptance of every cycle

All changes are covered by the automated test suite (159+ tests), and the full development log — including failed experiments and their diagnoses — is kept locally.
