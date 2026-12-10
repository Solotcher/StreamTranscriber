# Stream Transcriber

Convert Korean stream VOD recordings (MP4) into timestamped dialogue script TXT files — a Windows desktop app. Transcription runs **100% locally** on your GPU: audio never leaves your machine.

## Usage

1. Double-click `dist\StreamTranscriber.exe` (no Python required)
2. **📁 Add Files** or **📂 Add Folder** to queue MP4s (a folder adds every mp4 inside) — you can also **drag & drop videos or folders onto the window**
3. Model selection — default `large-v3 (fast)`, `large-v3 (high quality)` for accuracy-first runs (~3.1 GB download), or `small (fast draft)`
4. **Subtitles: SRT / SMI** checkboxes save `{video}.srt` / `{video}.smi` alongside the TXT on completion. Dropping an already-converted video regenerates only the subtitles from the existing TXT (skipped when subtitles already exist). Both unchecked = TXT only (default)
   - **TXT File / TXT Folder** buttons convert leftover TXT files into subtitles without the videos (single / batch — skipped when subtitles exist)
5. Device — default `Auto`: GPU (Vulkan) when available, else CPU. `GPU(Vulkan)` forces GPU, `CPU` pins to CPU
6. **Start Conversion** — per-file progress and ETA shown; finished files are saved as `{video}.txt` in the same folder
7. Finished files are automatically integrity-checked and shown as **Verified OK / FAIL**

## UI — Studio Theme

- Top **status cards (Pending / Converting / Done · OK)** update in real time. Verification FAIL / failure / cancellation show as row colors in the queue.
- The **Theme ▾** button in the top-right toggles light (latte) / dark (mocha) instantly (choice not persisted; starts dark).
- Bottom dock: overall progress + **Remove Selected** (one file) / **Clear All** (empties the queue — converted TXT/subtitle files are NOT deleted; confirmation shown).
- The log area is collapsed to the last line — click to expand.
- Whole-window drag & drop (mp4 / folders).

## AI Models

| Path | Engine | Model | Size | Notes |
|---|---|---|---|---|
| **GPU (default)** | [whisper.cpp](https://github.com/ggml-org/whisper.cpp) v1.9.5 Vulkan | **Whisper large-v3, q5_0** | 1.08 GB | fast; accurate for spoken Korean |
| GPU (high quality) | whisper.cpp Vulkan | **Whisper large-v3, f16** | 3.1 GB | full precision, no quantization loss; noticeably better on songs/singing (~15% slower) |
| GPU (light) | whisper.cpp Vulkan | Whisper small, q5_1 | 190 MB | quick drafts |
| **CPU (auto fallback)** | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 1.2.1 (CTranslate2 int8) | Whisper large-v3 | — | same base weights as the GPU path |

- Model weights: OpenAI [Whisper large-v3](https://github.com/openai/whisper) (MIT). Quantized GGUFs come from the official [ggml-org/whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp) repository — auto-downloaded on first use, cached in `~\.cache\stream-transcriber\`.
- **No VAD gating** — the full audio track is transcribed so dialogue over music/singing is never silently dropped (VAD removed 2026-12-02 after measuring that it silently dropped sung/spoken segments).
- A/B measured (2026-12-04): f16 vs q5_0 — f16 eliminated a hallucination loop on a song region and restored missing lyrics; spoken-dialogue quality identical.

## GPU Acceleration (whisper.cpp Vulkan)

- AMD·NVIDIA·Intel GPUs via Vulkan (measured on AMD RX 7600: a 6-hour stream ≈ 2 h 30 m → **~45 min**)
- First GPU run auto-downloads the default model — Whisper large-v3 q5_0 (~1.08 GB) into `~\.cache\stream-transcriber\`, then reuses the cache. `large-v3 (high quality)` additionally downloads f16 (~3 GB)
- `Auto (default)` quietly continues on CPU per-file if GPU execution fails (logged)
- `GPU(Vulkan)` forced mode marks only the failing file as failed — switch the device to CPU to continue
- Cancellation on the GPU path force-kills immediately (no segment-boundary wait, unlike the CPU path; no .txt is created)

To stop mid-run use **■ Cancel** (safe stop at the current file's segment boundary). Closing the window shows a confirmation dialog.

## Status Meanings

| Status | Meaning |
|---|---|
| Pending | queued |
| Converting… | progress + ETA shown |
| Done + Verified OK | transcription finished + integrity check passed |
| Verified FAIL — (reason) | txt exists but a problem was found. **Automatically re-transcribed (overwrite) on the next "Start Conversion"** |
| Done (existing) | a finished file already exists — skipped |
| Cancelled (.part kept) | stopped — **re-transcribed from scratch on the next run** |
| Failed (reason) | only that file fails; the rest continue |

## Good to Know

- **There is no resume.** Cancelled/interrupted files are re-converted from scratch on the next run (quality-parity contract).
- txt is always written to `.txt.part` and atomically renamed to `.txt` on completion — if a `.txt` exists, it was fully written.
- First run downloads the model if not cached (default large-v3 q5_0 ~1.08 GB; high-quality f16 ~3 GB).
- CPU conversion measured: ~2.2–2.4× realtime (6-hour stream ≈ 2 h 30 m). Ryzen 5 5600X.
- Verification: UTF-8, header/footer consistency, timestamp ordering (always) + start/coverage/silence-gap checks (only when audio loss is possible — skipped when the decode is confirmed lossless, so long silent intros and AFK breaks are not false-flagged).

## Build (Developers)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

- Creates a venv, installs `requirements.txt`, and builds `dist\StreamTranscriber.exe` with PyInstaller.
- **Prerequisite (GPU binaries)**: whisper.cpp v1.9.5 Vulkan build artifacts (whisper-cli.exe, whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu.dll, ggml-vulkan.dll) in `native\whisper-vulkan-x64\` — build them from the [whisper.cpp repository](https://github.com/ggml-org/whisper.cpp).
- Pinned dependencies: `faster-whisper==1.2.1`, `av==15.1.0` (PyAV 16+ is incompatible with faster-whisper 1.2.1 — do not upgrade), `ttkbootstrap==2.2.7` (studio theme UI).
- Reproducibility: `requirements-lock.txt` is refreshed on build.

## Development

```powershell
.venv\Scripts\python.exe -m pytest tests/     # core + engine tests
.venv\Scripts\python.exe gui_app.py           # run in dev mode
```

## Built with AI

**This project is 100% AI-developed.** Every line of code, every test, all docs, debugging, and code reviews were written by an AI coding agent:

- **Model**: [GLM-5.3-Flash](https://z.ai) by Z.ai — used in every recorded session (70+ work items, 2026-11-05 → 2026-12-11), including the AI code reviews before each merge
- **Harness**: [OpenCode](https://opencode.ai) running a spec-driven, test-driven workflow — design doc → implementation plan → TDD (watch each test fail first) → fresh-context AI code review before every merge
- **Human role**: zero human-written code — the human provided requirements, prioritization, real-world testing hardware (AMD RX 7600), and final acceptance of every cycle

All changes are covered by the automated test suite (159+ tests), and the full development log — including failed experiments and their diagnoses — is kept locally.
