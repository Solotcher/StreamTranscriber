# GPU 가속 (whisper.cpp Vulkan) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stream Transcriber에 whisper.cpp Vulkan GPU 전사 경로를 추가한다 — 장치 선택 UI(자동/GPU/CPU), GPU 실패 시 CPU 폴백, 동일 TXT 포맷·검증.

**Architecture:** 신규 `whisper_cpp_engine.py`가 whisper-cli 서브프로세스를 조립·실행한다 (MP4→PyAV로 16kHz WAV 임시추출 → CLI 실행 → JSON 파싱 → 기존 TXT 포맷 기록). `transcriber_core.py`는 무손대(faster-whisper CPU 경로 유지), `gui_app.py`는 장치 콤보와 폴백 분기만 추가한다.

**Tech Stack:** Python 3.12 + tkinter (기존), PyAV 15.1.0 (오디오 추출), whisper.cpp v1.9.5 Vulkan (자체 빌드, `whisper-cli` 서브프로세스), PyInstaller `--add-binary`.

**Spec:** `docs/superpowers/specs/2026-11-08-gpu-vulkan-design.md` (본 계획은 스펙과 함께 읽는다)

## Global Constraints

- whisper.cpp **v1.9.5 태그 핀**, 자체 빌드 (스펙 §7 확정). 커뮤니티 빌드(jerryshell)는 참조용으로만, 번들 금지.
- `transcriber_core.py`의 기존 함수·파라미터 **무손대** — faster-whisper CPU 품질 동일성 계약 (기존 테스트 전부 유지 통과).
- whisper-cli에 전달되는 모든 경로는 **ASCII 안전** (임시 디렉터리 `tempfile.mkdtemp(prefix="st-gpu-")` + 캐시는 `~/.cache/stream-transcriber/`). 원본 영상 경로(한글·이모지)는 PyAV만 접촉.
- GGUF URL/크기 (HF API 실측값): `https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-q5_0.bin` = **1,081,140,203**바이트 / `https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin` = **190,085,487**바이트 / VAD `https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin`.
- CLI 성공 판정은 **returncode AND JSON 파일 존재** — whisper-cli는 알 수 없는 인자에서 `exit(0)`하는 함정 존재 (v1.9.5 cli.cpp 실증).
- GPU 실패 정책 (스펙 §6): 자동=해당 파일 CPU 폴백 1회 + 세션 내 GPU 비활성, GPU 강제=파일 실패(조용한 CPU 폴백 금지), 검증 FAIL=CPU 폴백 유발 안 함, stall(-pp 무출력 600초)=kill → GPU 실패 분류.
- 모든 UI 문구·주석 한국어, 파일 쓰기는 `encoding="utf-8"`, `.txt.part` → rename 원자적 계약 유지.
- Python 3.12, `av==15.1.0` 고정 (올리지 말 것), 테스트는 pytest.

## Review Focus

1. **이모지/비ASCII 영상 파일명** (예: `🔥제목.mp4`) — 원본 경로는 PyAV만 만지고 whisper-cli엔 ASCII temp WAV만 전달돼야 함. → Task 5 테스트가 이모지 파일명으로 핀다.
2. **무음·음악 장시간 파일** — 빈 텍스트 세그먼트 스킵 + VAD + `-mc 0`으로 환각 억제, 커버리지 검증 FAIL은 GPU 폴백 유발 안 함. → Task 3 테스트가 빈 텍스트 스킵을 핀다.
3. **GPU/드라이버 부재 PC** — 자동은 CPU로 조용히, GPU 강제는 오류 안내 후 미시작. → Task 8 테스트가 resolve_device 행렬을 핀다.
4. **다운로드 중단/손상** (네트워크 끊김, 크기 불일치) — `.part` 처리 + 재시도 시 재다운로드 + 크기 검증 실패는 명확한 오류. → Task 4 테스트가 fake fetcher로 핀다.
5. **stderr 정지** (드라이버 TDR/데드락) — 600초 무출력 → kill → GPU 실패 분류. → Task 6 테스트가 stall을 핀다.

---

### Task 1: 빌드 환경 구축 + whisper.cpp v1.9.5 Vulkan 빌드 + 스테이징 + 재벤치마크

**Files:**
- Create: `native/whisper-vulkan-x64/` (whisper-cli.exe, whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu.dll, ggml-vulkan.dll) — **gitignore 대상**
- Modify: `.gitignore` (native/ 추가)
- Create: `.tmp/bench_v195.md` (재벤치마크 기록 — gitignore 대상)

**Interfaces:**
- Produces: `native/whisper-vulkan-x64/whisper-cli.exe` — 이후 모든 태스크가 `find_whisper_cli()`로 소비
- 이 태스크는 환경 구축이므로 TDD가 아니라 검증 단계로 진행한다.

- [ ] **Step 1: 빌드 도구 설치 확인/설치** — `cmake --version` 부재 시 `winget install Kitware.CMake`, `glslc --version` 부재 시 `winget install KhronosGroup.VulkanSDK`, VS Build Tools(C++ 워크로드) 부재 시 `winget install Microsoft.VisualStudio.2022.BuildTools --override "--add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --quiet"` 설치. 설치 후 **새 셸에서 도구 인식 확인**.

- [ ] **Step 2: 소스 클론** — `git clone --depth 1 -b v1.9.5 https://github.com/ggml-org/whisper.cpp "$Root\.tmp\whisper.cpp"` (`$Root` = 프로젝트 루트, `.tmp`는 이미 gitignore).

- [ ] **Step 3: 빌드** — VS x64 개발자 프롬프트에서:
  `cmake -B build -A x64 -DGGML_VULKAN=ON -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=ON -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF` → `cmake --build build --config Release --target whisper-cli`
  (예제 전체가 아니라 cli 타겟만 — server/talk-llama 등 불필요产物 방지)

- [ ] **Step 4: 스테이징** — `build/bin/Release/`에서 6개 파일(whisper-cli.exe, whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu.dll, ggml-vulkan.dll)을 `native/whisper-vulkan-x64/`로 복사. `.gitignore`에 `native/` 추가.

- [ ] **Step 5: 버전·동작 확인** — `native\whisper-vulkan-x64\whisper-cli.exe --version` 출력에 `1.9.5` 포함 확인. 스파이크 샘플로 실측:
  `whisper-cli.exe -m .tmp\spike\ggml-large-v3-q5_0.bin -f .tmp\spike\sample_dialog.wav -l ko -bs 5 -mc 0 --vad -vm <silero> -oj -of .tmp\spike\bench_out`
  (silero는 먼저 `curl -L -o ggml-silero-v5.1.2.bin https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin`)
  로그에 `AMD Radeon RX 7600` 감지 + `Vulkan` 백엔드 확인.

- [ ] **Step 6: 재벤치마크 게이트** — 180초 샘플 처리 시간 **31초 이하** (스파이크 8.3배 실시간 × ±30% 게이트). 초과 시 스파이크 커뮤니티 빌드와의 플래그 기본값 차이(`-fa` 기본값 등)를 점검하고 결과를 `.tmp/bench_v195.md`에 기록 후 사용자 보고. 통과 시 기록 후 커밋:
  ```bash
  git add .gitignore
  git commit -m "chore: ignore native whisper-vulkan build output"
  ```

### Task 2: whisper_cpp_engine 기초 — 모델 매핑·경로·URL

**Files:**
- Create: `whisper_cpp_engine.py`
- Test: `tests/test_gpu_paths.py`

**Interfaces:**
- Produces:
  - `GGUF_MODEL_MAP: dict[str, tuple[str, int]]` — `{"large-v3": ("ggml-large-v3-q5_0.bin", 1081140203), "small": ("ggml-small-q5_1.bin", 190085487)}`
  - `VAD_MODEL_FILENAME: str = "ggml-silero-v5.1.2.bin"`
  - `models_cache_dir() -> Path` — `Path.home() / ".cache" / "stream-transcriber"`
  - `gguf_path_for(model_id: str) -> Path` — 미등록 id는 `ValueError`
  - `vad_model_path() -> Path`
  - `gguf_url(filename: str) -> str` — `https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{filename}`
  - `VAD_MODEL_URL: str` — `https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin`

- [ ] **Step 1: 실패 테스트 작성**

```python
"""whisper_cpp_engine 모델 매핑·경로 테스트."""
import pytest

from whisper_cpp_engine import (
    GGUF_MODEL_MAP,
    VAD_MODEL_FILENAME,
    VAD_MODEL_URL,
    gguf_path_for,
    gguf_url,
    models_cache_dir,
    vad_model_path,
)


def test_large_v3_maps_to_q5_0_with_measured_size():
    filename, size = GGUF_MODEL_MAP["large-v3"]
    assert filename == "ggml-large-v3-q5_0.bin"
    assert size == 1081140203


def test_small_maps_to_q5_1_with_measured_size():
    filename, size = GGUF_MODEL_MAP["small"]
    assert filename == "ggml-small-q5_1.bin"
    assert size == 190085487


def test_unknown_model_id_raises():
    with pytest.raises(ValueError):
        gguf_path_for("medium")


def test_paths_live_in_user_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("whisper_cpp_engine.Path.home", lambda: tmp_path)
    assert models_cache_dir() == tmp_path / ".cache" / "stream-transcriber"
    assert gguf_path_for("large-v3") == models_cache_dir() / "ggml-large-v3-q5_0.bin"
    assert vad_model_path() == models_cache_dir() / VAD_MODEL_FILENAME


def test_urls_match_huggingface_layout():
    assert gguf_url("ggml-small-q5_1.bin") == (
        "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin"
    )
    assert VAD_MODEL_URL.endswith("ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin")
```

- [ ] **Step 2: 테스트 실행 확인** — `python -m pytest tests/test_gpu_paths.py -v` → FAIL (ModuleNotFoundError).
- [ ] **Step 3: 구현** — 위 인터페이스 그대로. 파일 독스트링: "whisper.cpp Vulkan GPU 엔진 — CLI 조립·다운로드·WAV 추출·JSON 파싱. transcriber_core의 포맷/검증 계약을 재사용한다." `gguf_path_for`는 `models_cache_dir()` 생성은 하지 않음(다운로더가 mkdir).
- [ ] **Step 4: 테스트 통과 확인** — 같은 명령 → PASS.
- [ ] **Step 5: 커밋** — `git add whisper_cpp_engine.py tests/test_gpu_paths.py` → `git commit -m "feat(gpu): gguf model mapping and cache paths"`

### Task 3: JSON 파싱 + GPU 헤더

**Files:**
- Modify: `whisper_cpp_engine.py`
- Test: `tests/test_gpu_parse.py`

**Interfaces:**
- Consumes: 없음 (독립)
- Produces:
  - `parse_transcription_json(json_text: str) -> list[tuple[float, str]]` — `(start_sec, 텍스트)` 리스트. `offsets.from`(밀리초)→초, `text.strip()` 후 빈 문자열 세그먼트 스킵
  - `build_header_gpu(video_name: str, model_id: str, language: str) -> str` — 3행 헤더: `"# 대화 스크립트"` / `"# 원본: {video_name}"` / `"# 모델: {model_id} (whisper.cpp Vulkan) / 언어: {language}"`

- [ ] **Step 1: 실패 테스트 작성** — 스파이크 out_dialog.json의 실제 구조를 축소한 샘플 사용:

```python
"""whisper_cpp_engine JSON 파싱·헤더 테스트."""
from whisper_cpp_engine import build_header_gpu, parse_transcription_json

SAMPLE_JSON = """
{
  "result": {"language": "ko"},
  "transcription": [
    {"timestamps": {"from": "00:00:00,000", "to": "00:00:02,200"},
     "offsets": {"from": 0, "to": 2200}, "text": " 아 추위감으로 어떻게 봤냐고"},
    {"timestamps": {"from": "00:00:02,200", "to": "00:00:03,880"},
     "offsets": {"from": 2200, "to": 3880}, "text": " 어?"},
    {"timestamps": {"from": "00:00:04,220", "to": "00:00:05,780"},
     "offsets": {"from": 4220, "to": 5780}, "text": "   "}
  ]
}
"""


def test_parses_offsets_ms_to_seconds_and_strips_text():
    segs = parse_transcription_json(SAMPLE_JSON)
    assert segs == [(0.0, "아 추위감으로 어떻게 봤냐고"), (2.2, "어?")]


def test_empty_text_segments_are_skipped():
    segs = parse_transcription_json(SAMPLE_JSON)
    assert all(text.strip() for _, text in segs)


def test_gpu_header_keeps_lines_1_2_contract():
    header = build_header_gpu("clip.mp4", "large-v3", "ko")
    lines = header.splitlines()
    assert lines[0] == "# 대화 스크립트"
    assert "clip.mp4" in lines[1]
    assert lines[2] == "# 모델: large-v3 (whisper.cpp Vulkan) / 언어: ko"
```

- [ ] **Step 2: 테스트 실행 확인** → FAIL.
- [ ] **Step 3: 구현** — `parse_transcription_json`은 `json.loads` 후 `data["transcription"]` 순회. `build_header_gpu`는 `"\n".join` 3행 (검증기가 1~2행만 검사하므로 3행 변형 안전 — 스펙 §6).
- [ ] **Step 4: 테스트 통과 확인** → PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat(gpu): whisper.cpp json parsing and gpu header"`

### Task 4: 모델 다운로더 + CLI 탐색

**Files:**
- Modify: `whisper_cpp_engine.py`
- Test: `tests/test_gpu_download.py`

**Interfaces:**
- Consumes: Task 2의 경로/URL 함수
- Produces:
  - `ModelDownloadError(RuntimeError)`
  - `download_model(url: str, dest: Path, expected_size: int, on_progress: Callable[[int, int], None] | None = None, cancel_event: threading.Event | None = None, fetcher=None) -> None` — `dest.with_suffix(dest.suffix + ".part")`에 받아 완료 시 rename. `expected_size` 불일치 → `.part` 삭제 + `ModelDownloadError`. `fetcher`는 `Callable[[str, Path, Callable, threading.Event | None], None]` 주입점(기본 `_urllib_fetch`: `urllib.request.urlopen` 스트리밍, 64KB 청크, 취소 즉시 중단).
  - `find_whisper_cli() -> Path | None` — 후보 2곳 순서대로: (1) `Path(getattr(sys, "_MEIPASS", "")) / "whisper-vulkan" / "whisper-cli.exe"` (PyInstaller 번들), (2) `Path(__file__).parent / "native" / "whisper-vulkan-x64" / "whisper-cli.exe"` (개발). 존재하는 첫 경로, 없으면 `None`.

- [ ] **Step 1: 실패 테스트 작성**

```python
"""whisper_cpp_engine 다운로더·CLI 탐색 테스트 — fetcher 주입으로 네트워크 무관 검증."""
import threading

import pytest

from whisper_cpp_engine import ModelDownloadError, download_model


def fake_fetcher(url, part, on_progress, cancel_event):
    part.write_bytes(b"x" * 10)
    if on_progress is not None:
        on_progress(10, 10)


def test_download_renames_part_to_dest(tmp_path):
    dest = tmp_path / "ggml-model.bin"
    download_model("https://example/m", dest, expected_size=10, fetcher=fake_fetcher)
    assert dest.read_bytes() == b"x" * 10
    assert not dest.with_suffix(".bin.part").exists()


def test_size_mismatch_deletes_part_and_raises(tmp_path):
    dest = tmp_path / "ggml-model.bin"

    def short_fetcher(url, part, on_progress, cancel_event):
        part.write_bytes(b"x" * 5)

    with pytest.raises(ModelDownloadError):
        download_model("https://example/m", dest, expected_size=10, fetcher=short_fetcher)
    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []  # .part 잔존 없음


def test_cancel_stops_download(tmp_path):
    dest = tmp_path / "ggml-model.bin"
    cancel = threading.Event()
    cancel.set()

    def cancelling_fetcher(url, part, on_progress, cancel_event):
        assert cancel_event is not None and cancel_event.is_set()
        raise KeyboardInterrupt

    with pytest.raises(ModelDownloadError):
        download_model("https://example/m", dest, expected_size=10,
                       cancel_event=cancel, fetcher=cancelling_fetcher)
    assert not dest.exists()


def test_find_whisper_cli_dev_path_discovery(tmp_path, monkeypatch):
    import whisper_cpp_engine as eng

    monkeypatch.setattr(eng, "__file__", str(tmp_path / "whisper_cpp_engine.py"))
    assert eng.find_whisper_cli() is None  # 후보 없음
    native = tmp_path / "native" / "whisper-vulkan-x64"
    native.mkdir(parents=True)
    (native / "whisper-cli.exe").write_bytes(b"MZ")
    assert eng.find_whisper_cli() == native / "whisper-cli.exe"
```

- [ ] **Step 2: 테스트 실행 확인** → FAIL.
- [ ] **Step 3: 구현** — `_urllib_fetch`는 `urllib.request.urlopen(url, timeout=30)` 후 `Content-Length`를 total로, 64KB 청크 read마다 `on_progress(done, total)`과 `cancel_event.is_set()` 확인(설정 시 `close()` + 중단). `download_model`은 mkdir(parents=True) → fetch → 크기 검증 → rename. `KeyboardInterrupt`/`OSError`는 `.part` 정리 후 `ModelDownloadError`로 래핑(취소 사유 포함).
- [ ] **Step 4: 테스트 통과 확인** → PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat(gpu): gguf downloader with part-file contract and cli discovery"`

### Task 5: WAV 오디오 추출 (PyAV)

**Files:**
- Modify: `whisper_cpp_engine.py`
- Test: `tests/test_gpu_wav.py`

**Interfaces:**
- Consumes: 없음 (av 직접)
- Produces: `extract_audio_to_wav(video: Path, out_wav: Path) -> float` — 16kHz 모노 s16 WAV로 전 구간 추출, 반환값은 오디오 길이(초). 실패 시 예외 그대로 전파(호출부에서 GPU 실패로 분류).

- [ ] **Step 1: 실패 테스트 작성** — conftest 스타일을 따라 로컬에서 미디어 생성 (외부 의존 없음):

```python
"""whisper_cpp_engine WAV 추출 테스트 — 1초 스테레오 WAV → 16kHz 모노 변환 + 이모지 파일명."""
import math
import wave

import pytest

from whisper_cpp_engine import extract_audio_to_wav


def write_stereo_wav(path, seconds: float = 1.0, rate: int = 44100):
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            v = int(12000 * math.sin(2 * math.pi * 440 * i / rate))
            frames += v.to_bytes(2, "little", signed=True) * 2
        wf.writeframes(bytes(frames))


def test_extracts_16k_mono_with_duration(tmp_path):
    src = tmp_path / "src.wav"
    write_stereo_wav(src, seconds=1.0)
    out = tmp_path / "out.wav"
    duration = extract_audio_to_wav(src, out)
    assert abs(duration - 1.0) < 0.05
    with wave.open(str(out), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert abs(wf.getnframes() / 16000 - 1.0) < 0.05


def test_handles_emoji_filename(tmp_path):
    src = tmp_path / "🔥제목만 있는 영상.mp4 대신 wav로 준비"
    write_stereo_wav(src)
    out = tmp_path / "out.wav"
    extract_audio_to_wav(src, out)
    assert out.is_file()
```

- [ ] **Step 2: 테스트 실행 확인** → FAIL.
- [ ] **Step 3: 구현** — 스파이크 `extract_sample.py`의 전체 구간판: `av.open(video)` → `streams.audio[0]` → `av.AudioResampler(format="s16", layout="mono", rate=16000)` → 전 프레임 수집 → `wave` 모듈로 기록. 수집은 np 배열 대신 bytes 누적으로 단순화 가능(선택). 길이는 샘플 수/16000.
- [ ] **Step 4: 테스트 통과 확인** → PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat(gpu): 16khz mono wav extraction via pyav"`

### Task 6: CLI 실행 어댑터 (진행률·취소·정지 감시)

**Files:**
- Modify: `whisper_cpp_engine.py`
- Test: `tests/test_gpu_cli.py`

**Interfaces:**
- Consumes: 없음 (subprocess 주입)
- Produces:
  - `VulkanTranscribeError(RuntimeError)`, `VulkanCancelledError(RuntimeError)`
  - `PROGRESS_RE = re.compile(r"progress =\s*(\d+)%")` (cli.cpp v1.9.5: `whisper_print_progress_callback: progress =  42%`)
  - `STALL_TIMEOUT_SEC: int = 600`
  - `build_cli_args(model: Path, wav: Path, out_prefix: Path, vad_model: Path) -> list[str]` — 정확히 `["-m", str(model), "-f", str(wav), "-l", "ko", "-bs", "5", "-mc", "0", "--vad", "-vm", str(vad_model), "-pp", "-oj", "-of", str(out_prefix)]`
  - `run_whisper_cli(cli: Path, args: list[str], on_progress: Callable[[int], None] | None = None, cancel_event: threading.Event | None = None, popen_factory=subprocess.Popen, stall_timeout_sec: int = STALL_TIMEOUT_SEC) -> Path` — 성공 시 JSON 경로(`{out_prefix}.json`) 반환.
    동작 계약: stderr를 **reader 스레드**가 읽어 `queue.Queue`로 넘기고 본 루프는 `get(timeout=0.5)` — (a) 진행률 라인 파싱→`on_progress(pct)`, (b) `cancel_event` 세트 → `kill()` + `VulkanCancelledError`, (c) **라인이 `stall_timeout_sec` 동안 없으면** kill + `VulkanTranscribeError("정지 감시(N초) …")`, (d) 종료 후 `returncode != 0` 또는 JSON 부재 → stderr 꼬리 500자를 담아 `VulkanTranscribeError`. stdout은 별도 스레드가 소진(파이프 데드락 방지). Windows: `creationflags=subprocess.CREATE_NO_WINDOW`.

- [ ] **Step 1: 실패 테스트 작성** — stub Popen으로 4대 경로를 핀다:

```python
"""whisper_cpp_engine CLI 어댑터 테스트 — stub Popen으로 진행·취소·정지·실패를 핀다."""
import threading

import pytest

from whisper_cpp_engine import (
    VulkanCancelledError,
    VulkanTranscribeError,
    build_cli_args,
    run_whisper_cli,
)


class StubProc:
    def __init__(self, stderr_lines, returncode=0, delay: float = 0.0):
        self.stderr = iter(stderr_lines)
        self.stdout = iter(())
        self.returncode = None
        self._rc = returncode
        self._delay = delay
        self.killed = False
        self.args = []

    def kill(self):
        self.killed = True
        self.returncode = self._rc if self._rc else 1

    def wait(self, timeout=None):
        return self.returncode if self.returncode is not None else self._rc


def make_factory(stderr_lines, returncode=0, writes_json=False, json_path=None):
    def factory(*pos_args, **kwargs):
        proc = StubProc(stderr_lines, returncode)
        if writes_json:
            json_path.write_text("{}", encoding="utf-8")
        return proc

    return factory


def test_build_cli_args_exact_flags():
    args = build_cli_args(
        model=r"C:\m\ggml-large-v3-q5_0.bin", wav=r"C:\t\audio.wav",
        out_prefix=r"C:\t\out", vad_model=r"C:\m\ggml-silero-v5.1.2.bin",
    )
    assert args[:2] == ["-m", r"C:\m\ggml-large-v3-q5_0.bin"]
    assert args[2:4] == ["-f", r"C:\t\audio.wav"]
    assert args[4:10] == ["-l", "ko", "-bs", "5", "-mc", "0"]
    assert "--vad" in args
    assert args[args.index("-vm") + 1] == r"C:\m\ggml-silero-v5.1.2.bin"
    assert args[args.index("-of") + 1] == r"C:\t\out"
    assert "-pp" in args and "-oj" in args


def test_progress_lines_call_on_progress(tmp_path):
    calls = []
    json_path = tmp_path / "out.json"
    f = make_factory(["x: progress =  10%\n", "y: progress =  50%\n"],
                     returncode=0, writes_json=True, json_path=json_path)
    result = run_whisper_cli("cli", [], on_progress=calls.append, popen_factory=f, stall_timeout_sec=5)
    assert calls == [10, 50]
    assert result == json_path


def test_cancel_kills_and_raises_cancelled(tmp_path):
    cancel = threading.Event()
    cancel.set()
    f = make_factory([], returncode=0)
    with pytest.raises(VulkanCancelledError):
        run_whisper_cli("cli", [], cancel_event=cancel, popen_factory=f, stall_timeout_sec=5)


def test_stall_kills_and_raises_transcribe_error(tmp_path):
    # stderr가 아예 없는 stub — get(timeout) 루프에서 정지 감시가 발화해야 한다
    f = make_factory([], returncode=0)
    with pytest.raises(VulkanTranscribeError, match="정지 감시"):
        run_whisper_cli("cli", [], popen_factory=f, stall_timeout_sec=1)


def test_nonzero_return_without_json_raises_with_stderr_tail(tmp_path):
    f = make_factory(["error: model file not found\n"], returncode=3)
    with pytest.raises(VulkanTranscribeError, match="model file not found"):
        run_whisper_cli("cli", [], popen_factory=f, stall_timeout_sec=5)


def test_zero_return_without_json_still_raises(tmp_path):
    # whisper.cpp 함정: 알 수 없는 인자가 exit(0) — JSON 부재로 실패 판정해야 한다
    f = make_factory([], returncode=0)
    with pytest.raises(VulkanTranscribeError):
        run_whisper_cli("cli", [], popen_factory=f, stall_timeout_sec=5)


def test_success_returns_json_path(tmp_path):
    json_path = tmp_path / "out.json"
    f = make_factory([], returncode=0, writes_json=True, json_path=json_path)
    result = run_whisper_cli(
        "cli", [], popen_factory=f, stall_timeout_sec=5,
    )
    assert result == json_path
```

  (StubProc의 stderr는 iterator가 아니라 `.readline()`을 요구할 수 있다 — 구현이 readline 기반이면 stub을 `iter([]).__next__` 래퍼로 맞춘다. 테스트는 stub 인터페이스를 구현에 맞춰 조정 가능하되, 단언 자체(진행 리스트/예외 타입/kill 호출)는 변경 금지.)

- [ ] **Step 2: 테스트 실행 확인** → FAIL.
- [ ] **Step 3: 구현** — 위 동작 계약 그대로. reader 스레드는 daemon=True. `proc.wait()` 후 판정. JSON 경로는 `Path(str(out_prefix) + ".json")`.
- [ ] **Step 4: 테스트 통과 확인** → PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat(gpu): whisper-cli subprocess adapter with progress cancel and stall watchdog"`

### Task 7: transcribe_video_gpu 통합

**Files:**
- Modify: `whisper_cpp_engine.py`
- Test: `tests/test_gpu_transcribe.py`

**Interfaces:**
- Consumes: Task 3~6 전부 + `transcriber_core`의 `format_segment`, `build_footer`, `TranscribeOutcome`, `partial_path_for`, `transcript_path_for`, `probe_duration`
- Produces:
  - `transcribe_video_gpu(video: Path, model_id: str, language: str, cli_path: Path, on_progress: Callable[[float, float, int], None] | None = None, cancel_event: threading.Event | None = None, log: Callable[[str], None] | None = None) -> TranscribeOutcome`
  - 동작: `tempfile.mkdtemp(prefix="st-gpu-")` → `extract_audio_to_wav` → 모델/VAD 없으면 `download_model(log로 진행)` → `run_whisper_cli(on_progress=pct → (pct/100*duration, duration, 0))` → `parse_transcription_json` → `.txt.part` 기록(헤더+세그먼트+푸터) → rename → 임시 디렉터리 finally 삭제. `VulkanCancelledError`는 내부에서 받아 `TranscribeOutcome(cancelled=True)` 반환(.part 헤더만 남음). `VulkanTranscribeError`는 그대로 전파(호출부 폴백 정책이 소비).

- [ ] **Step 1: 실패 테스트 작성** — 하위 함수를 monkeypatch로 치환해 파일 시스템 계약만 검증:

```python
"""transcribe_video_gpu 통합 테스트 — 하위 단계는 stub, 파일 계약을 핀다."""
import json

import pytest

from transcriber_core import TranscribeOutcome, partial_path_for, transcript_path_for
from whisper_cpp_engine import transcribe_video_gpu


def make_video(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    return video


def patch_happy_engine(monkeypatch, tmp_path, segments):
    import whisper_cpp_engine as eng

    def fake_extract(video, out_wav):
        out_wav.write_bytes(b"RIFF")
        return 10.0

    def fake_download(url, dest, expected_size, on_progress=None, cancel_event=None, fetcher=None):
        dest.write_bytes(b"m")

    def fake_run(cli, args, on_progress=None, cancel_event=None, popen_factory=None, stall_timeout_sec=600):
        prefix = args[args.index("-of") + 1]
        payload = {"transcription": [
            {"offsets": {"from": int(s * 1000), "to": int((s + 1) * 1000)}, "text": f" {t} "}
            for s, t in segments
        ]}
        json.dump(payload, open(prefix + ".json", "w", encoding="utf-8"), ensure_ascii=False)
        return f"{prefix}.json"

    monkeypatch.setattr(eng, "extract_audio_to_wav", fake_extract)
    monkeypatch.setattr(eng, "download_model", fake_download)
    monkeypatch.setattr(eng, "run_whisper_cli", fake_run)


def test_happy_path_writes_same_format_txt(tmp_path, monkeypatch):
    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕"), (1.0, "반가워")])
    outcome = transcribe_video_gpu(make_video(tmp_path), "large-v3", "ko", "cli")
    assert isinstance(outcome, TranscribeOutcome) and not outcome.cancelled
    assert outcome.segment_count == 2
    txt = transcript_path_for(make_video(tmp_path))
    lines = txt.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# 대화 스크립트"
    assert "[00:00:00] 안녕" in lines
    assert lines[-1].startswith("# 완료: 세그먼트 2개")
    assert not partial_path_for(make_video(tmp_path)).exists()


def test_cancel_leaves_part_and_no_txt(tmp_path, monkeypatch):
    import whisper_cpp_engine as eng

    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])

    def fake_run_cancel(*args, **kwargs):
        raise eng.VulkanCancelledError("취소")

    monkeypatch.setattr(eng, "run_whisper_cli", fake_run_cancel)
    video = make_video(tmp_path)
    outcome = transcribe_video_gpu(video, "large-v3", "ko", "cli")
    assert outcome.cancelled
    assert partial_path_for(video).exists()
    assert not transcript_path_for(video).exists()


def test_engine_error_propagates(tmp_path, monkeypatch):
    import whisper_cpp_engine as eng

    patch_happy_engine(monkeypatch, tmp_path, [(0.0, "안녕")])

    def fake_run_fail(*args, **kwargs):
        raise eng.VulkanTranscribeError("정지 감시")

    monkeypatch.setattr(eng, "run_whisper_cli", fake_run_fail)
    with pytest.raises(eng.VulkanTranscribeError):
        transcribe_video_gpu(make_video(tmp_path), "large-v3", "ko", "cli")
```

- [ ] **Step 2: 테스트 실행 확인** → FAIL.
- [ ] **Step 3: 구현** — 흐름 그대로. 다운로드 진행은 `log` 콜백으로 4분위 마일스톤만 남기면 구현이 단순해진다: `on_progress`에서 `(done/total)`을 받아 25% 경계마다 `log(f"모델 다운로드 중… {pct}%")` — 상수 `_DOWNLOAD_LOG_STEPS = (25, 50, 75, 100)`. 푸터 소요시간은 `time.monotonic()` 실측.
- [ ] **Step 4: 테스트 통과 확인** → PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat(gpu): transcribe_video_gpu integration with atomic completion"`

### Task 8: 장치 판정 + GUI 연결

**Files:**
- Modify: `whisper_cpp_engine.py` (장치 상수·판정)
- Modify: `gui_app.py:101-115` (topbar 콤보), `229-243` (_on_start), `255-298` (_run_batch/_process_row)
- Test: `tests/test_gpu_device.py`

**Interfaces:**
- Consumes: Task 7 `transcribe_video_gpu`, Task 4 `find_whisper_cli`, 기존 `load_model`/`transcribe_video`
- Produces:
  - `DEVICE_CHOICES: tuple[tuple[str, str], ...] = (("자동(기본)", "auto"), ("GPU(Vulkan)", "gpu"), ("CPU", "cpu"))`
  - `device_id_for(display: str) -> str` (미등록 → ValueError, `model_id_for`와 동일 패턴)
  - `resolve_device(selection: str, gpu_cli_present: bool, gpu_disabled: bool) -> str` — `auto`: `gpu if gpu_cli_present and not gpu_disabled else "cpu"` / `gpu`: 항상 `"gpu"` / `cpu`: 항상 `"cpu"`
  - GUI: `_ensure_cpu_model(config)` 헬퍼로 기존 모델 로드 블록 이동(동작 무변경), 장치 콤보 추가, 배치 시작 전 GPU 강제+CLI 부재 → `messagebox.showerror` 후 중단, 폴백/실패 분기는 스펙 §6 정책 그대로

- [ ] **Step 1: 실패 테스트 작성**

```python
"""장치 선택 판정 테스트 — 스펙 §6 정책 행렬."""
import pytest

from whisper_cpp_engine import DEVICE_CHOICES, device_id_for, resolve_device


def test_device_choices_display_and_ids():
    assert DEVICE_CHOICES == (("자동(기본)", "auto"), ("GPU(Vulkan)", "gpu"), ("CPU", "cpu"))
    assert device_id_for("GPU(Vulkan)") == "gpu"


def test_auto_uses_gpu_when_present():
    assert resolve_device("auto", gpu_cli_present=True, gpu_disabled=False) == "gpu"


def test_auto_falls_back_to_cpu_when_cli_missing():
    assert resolve_device("auto", gpu_cli_present=False, gpu_disabled=False) == "cpu"


def test_auto_falls_back_to_cpu_after_session_failure():
    assert resolve_device("auto", gpu_cli_present=True, gpu_disabled=True) == "cpu"


def test_manual_gpu_stays_gpu_even_when_disabled():
    # GPU 강제는 조용한 CPU 폴백 금지 — caller가 사전에 CLI 부재를 차단한다
    assert resolve_device("gpu", gpu_cli_present=True, gpu_disabled=True) == "gpu"


def test_cpu_stays_cpu():
    assert resolve_device("cpu", gpu_cli_present=True, gpu_disabled=False) == "cpu"
```

- [ ] **Step 2: 테스트 실행 확인** → FAIL.
- [ ] **Step 3: 구현** — 판정 함수는 whisper_cpp_engine에. GUI 변경:
  1. `_build_topbar`에 `장치:` 라벨 + `self.device_combo`(readonly, width 12) 추가.
  2. `_on_start`: 모델 id 다음 `device_selection = device_id_for(self.device_combo.get())`; `device_selection == "gpu" and find_whisper_cli() is None` → `messagebox.showerror("GPU 사용 불가", "GPU 바이너리(whisper-cli)를 찾을 수 없습니다. 빌드되지 않았거나 손상되었습니다.")` 후 return.
  3. `_run_batch(model_id, device_selection)`: `self.gpu_disabled = False`; 행 루프 안에서 `resolve_device(device_selection, find_whisper_cli() is not None, self.gpu_disabled)`; gpu면 `transcribe_video_gpu(..., log=lambda msg: self._emit(("log", msg)))` 시도 — `VulkanTranscribeError` 발생 시: `device_selection == "auto"` → `self.gpu_disabled = True` + 로그 `f"GPU 실패({exc}) — 이 배치는 CPU로 계속합니다"` + CPU 경로로 진행 / 아니면 기존 실패 처리 + 로그 `"CPU로 시도하려면 장치를 CPU로 변경하세요"`. cpu면 `_ensure_cpu_model(config)` 후 기존 `transcribe_video` (기존 코드 이동).
  4. `transcribe_video_gpu`에 넘기는 `on_progress`는 기존 progress 이벤트 재사용 (count는 0으로 들어옴 — `_set_progress`는 count 미사용이라 무영향).
- [ ] **Step 4: 테스트 통과 확인** → `pytest tests/test_gpu_device.py -v` PASS + **전체 스위트** `python -m pytest tests/ -q` PASS (기존 회귀 0).
- [ ] **Step 5: 커밋** — `git add -A` → `git commit -m "feat(gpu): device selection ui with auto fallback policy"`

### Task 9: 빌드 통합 (build.ps1) + README

**Files:**
- Modify: `build.ps1`
- Modify: `README.md` (GPU 섹션)

**Interfaces:**
- Consumes: Task 1의 `native/whisper-vulkan-x64/`
- Produces: `dist\StreamTranscriber.exe`에 `whisper-vulkan/` 하위로 바이너리 번들

- [ ] **Step 1: build.ps1 수정** — requirements 설치 후, PyInstaller 인자 앞에:
  ```powershell
  $Native = Join-Path $Root "native\whisper-vulkan-x64"
  if (-not (Test-Path (Join-Path $Native "whisper-cli.exe"))) {
      throw "GPU binaries missing under native\whisper-vulkan-x64 - run plan Task 1 first"
  }
  ```
  PyInstaller 호출에 다음을 추가(루프로 6개 파일): `--add-binary "<파일>;whisper-vulkan"` — target dir을 `whisper-vulkan`으로 고정(`find_whisper_cli()`의 `_MEIPASS/whisper-vulkan` 후보와 일치).
- [ ] **Step 2: 빌드 실측** — `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` → `BUILD OK` + exe 크기 기록(기존 대비 +60~70MB 예상). 스펙 §9 제약 확인.
- [ ] **Step 3: README 갱신** — 사용법에 장치 선택(자동/GPU/CPU), GPU 첫 실행 시 모델 추가 다운로드(1.08GB), GPU 실패 시 CPU 자동 폴백, 실측 성능(RX 7600: 6시간 방송 약 45분) 추가. 빌드 섹션에 `native/` 사전 준비 안내.
- [ ] **Step 4: 커밋** — `git add build.ps1 README.md` → `git commit -m "feat(gpu): bundle vulkan binaries in onefile build and document device selection"`

### Task 10: E2E + 완료 판정

**Files:**
- 없음 (검증 전용 — 스펙 §10 DoD)

- [ ] **Step 1: 전체 테스트** — `python -m pytest tests/ -q` → 전부 통과 (기존 + 신규).
- [ ] **Step 2: 개발 모드 E2E (GPU)** — `.venv\Scripts\python.exe gui_app.py` → 스파이크의 3분 대화 샘플(mp4로 재추출한 것 또는 wav) 추가 → 장치 `자동` → 변환 → **"완료 + 검증 OK"** + 로그에 GPU 사용 흔적 확인.
- [ ] **Step 3: 폴백 E2E** — `native\whisper-vulkan-x64`를 임시 이름 변경 → 자동 모드 재실행 → CPU로 변환 성공 + 폴백 로그 확인 → 이름 복원.
- [ ] **Step 4: exe E2E** — `dist\StreamTranscriber.exe` 실행(venv 불요) → 동일 샘플 GPU 변환 → "완료 + 검증 OK".
- [ ] **Step 5: 장시간 실측** — 실제 방송 녹화(30분 이상) GPU 변환 1건 → 검증 OK + 소요 시간 기록 (스펙 DoD 5. 스파이크 배율과 큰 차이 시 보고).
- [ ] **Step 6: 커밋(있다면) + 완료 보고** — 결과를 사용자에게 보고, 사용자 직접 수용(DoD 6) 요청.
