# 방송 스크립트 변환기 (Stream Transcriber) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MP4를 선택해 faster-whisper로 한글 타임스탬프 스크립트 TXT를 만드는 tkinter GUI를 PyInstaller로 단일 EXE로 패키징한다.

**Architecture:** 검증된 파이프라인(`Stream Recorder2/execution/transcribe_videos.py`)을 순수 로직 + 엔진 래퍼로 분리해 `transcriber_core.py`에 이식하고, GUI(`gui_app.py`)는 워커 스레드 + 큐 폴링으로 UI를 갱신하는 얇은 층으로 유지한다. 파일 1개 완료마다 인메모리 검증기를 돌려 OK/FAIL을 표시한다.

**Tech Stack:** Python 3.12 (uv 관리형), tkinter(표준), faster-whisper 1.2.1, av 15.1.0, PyInstaller

**Spec:** `docs/superpowers/specs/2026-11-05-gui-transcriber-design.md` (계획은 스펙과 함께 읽는다)

## Global Constraints

- Python 3.12 사용 — 빌드 venv 베이스는 `C:\Users\User\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe` 명시
- `faster-whisper==1.2.1`, `av==15.1.0` 고정 (PyAV 16+는 faster-whisper 1.2.1과 비호환 — 절대 올리지 않음)
- 엔진 파라미터 고정: `device="cpu"`, `compute_type="int8"`, `language="ko"`, `beam_size=5`, `vad_filter=True`, `condition_on_previous_text=False`, `cpu_threads=os.cpu_count()`
- 모델 선택지는 `large-v3`(기본)와 `small` 2개뿐
- 출력 계약: 영상 옆 `{stem}.txt` = 헤더(`# 대화 스크립트` / `# 원본: {파일명}` / `# 모델: {id} (faster-whisper, {compute}) / 언어: {lang}`) + `[HH:MM:SS] 대화` 줄들 + 푸터(`# 완료: 세그먼트 N개, 소요 X초`) — 기존 형식과 정확히 동일
- 완성 계약: `.txt.part`에 기록 후 `rename` — `.part`가 남아 있으면 미완료로 간주
- 완성본 존재 시 스킵("완료(기존)"), 검증 FAIL stem은 "변환 시작" 시 자동 덮어쓰기 재변환, `.part`만 남은 파일은 재전사(이어하기 없음)
- UI 한국어 고정, 창 제목 "방송 스크립트 변환기", exe명 `StreamTranscriber`
- 함수 25줄 이하, guard clause, 매직넘버 상수화 (글로벌 코딩 룰)
- 로그·문서는 한글 — 프로젝트 `work_log.md`에 `[시각]/MODEL/MCP/TYPE/TARGET/DESCRIPTION/RESULT` 형식으로 작업마다 기록
- pytest로 핵심 로직 검증 (커버리지 90% 목표) — GUI는 수동 E2E가 담당

## Review Focus

1. **한글/가타카나 혼용 경로·파일명** — 목록·txt 생성·검증 전 과정에서 그대로 반영되야 함 (Task 2/3의 유니코드 파일명 테스트가 핀다)
2. **0바이트/손상 mp4 추가** — 크래시 없이 "길이 알 수 없음" 표시, 변환 실패 시 개별 파일만 "실패" 처리하고 배치는 계속 (Task 5 `probe_duration` 테스트 + Task 6 워커 try/except)
3. **변환 중 취소/창 닫기** — 세그먼트 경계 중단, `.part` 보존, 절전 방지 해제, 재실행 시 재전사 (Task 4 취소 테스트 + Task 6 수동 확인)
4. **FAIL 재변환 루프** — FAIL 파일만 재변환되고 정상 완료분은 계속 스킵 (Task 2 `plan_for` 테스트)
5. **장시간 ETA 정직성** — 6시간 영상 ≈ 2.5시간임을 실측 처리율 기반으로 표시, 과대 광고 없음 (Task 4 진행 콜백 테스트가 처리율 계산 입력을 핀다)

---

### Task 1: 프로젝트 스캐폴드 (저장소·의존성·문서)

**Files:**
- Create: `.gitignore`, `requirements.txt`, `README.md`(골격), `work_log.md`(골격 — 이미 빌더 체크가 생성했으면 유지)

**Interfaces:**
- Produces: 이후 모든 작업의 커밋 기반(깃 저장소)과 고정된 의존성 목록

- [ ] **Step 1: 저장소 초기화**

```bash
cd "C:\Users\User\Documents\Study_n_Work\Stream Transcriber"
git init
```

- [ ] **Step 2: `.gitignore` 작성** — `build/`, `dist/`, `.venv*/`, `__pycache__/`, `.superpowers/`, `*.spec`

- [ ] **Step 3: `requirements.txt` 작성**

```
faster-whisper==1.2.1
av==15.1.0
pytest>=8
pyinstaller>=6.10,<7
```

- [ ] **Step 4: README.md 골격** — 제목/한 줄 소개만 (Task 8에서 완성)

- [ ] **Step 5: 커밋** — `git add -A && git commit -m "chore: 프로젝트 스캐폴드 (설계 문서 포함)"` — `git log` 1건 확인

### Task 2: core 순수 함수 — 포맷·경로·큐 판정

**Files:**
- Create: `transcriber_core.py`
- Test: `tests/test_core_format.py`, `tests/test_core_queue.py`

**Interfaces:**
- Produces:
  - `MODEL_CHOICES: tuple[tuple[str, str], ...]` = `(("large-v3 (고품질)", "large-v3"), ("small (빠름)", "small"))`
  - `model_id_for(display: str) -> str`
  - `format_timestamp(seconds: float) -> str` — `[HH:MM:SS]`, 음수→`[00:00:00]`
  - `format_segment(start: float, text: str) -> str` — 앞뒤 공백 제거 후 `[시각] 텍스트`
  - `format_eta(seconds: float) -> str` — `"남은 약 47분"` / 60초 미만 `"남은 약 30초"` / 1시간 이상 `"남은 약 1시간 32분"`
  - `build_header(video_name: str, model_id: str, language: str, compute_type: str) -> str`
  - `build_footer(segment_count: int, elapsed_sec: float) -> str`
  - `collect_mp4s(folder: Path) -> list[Path]` — 이름순, 비재귀, 폴더 없으면 `FileNotFoundError`
  - `transcript_path_for(video: Path) -> Path` / `partial_path_for(video: Path) -> Path` / `is_complete(video: Path) -> bool`
  - `plan_for(video: Path, failed_stems: frozenset[str] = frozenset()) -> str` — 완성본+FAIL stem → `"retranscribe"`, 완성본 → `"skip"`, 아니면 `"transcribe"`

- [ ] **Step 1: 실패 테스트 작성** — `format_timestamp(0)=="[00:00:00]"`, `(3661)=="[01:01:01]"`, `(-5)=="[00:00:00]"`; `format_segment(61.2, " 안녕 ")=="[00:01:01] 안녕"`; `format_eta(2820)=="남은 약 47분"`, `(30)=="남은 약 30초"`, `(5520)=="남은 약 1시간 32분"`; `build_header("a.mp4","large-v3","ko","int8")`에 `# 대화 스크립트`·`# 원본: a.mp4` 포함; `build_footer(3, 8.4)=="# 완료: 세그먼트 3개, 소요 8초"`; `model_id_for("small (빠름)")=="small"`; `collect_mp4s` 정렬/비재귀, 없는 폴더 → `FileNotFoundError`; `plan_for` 3분기(완성본+FAIL→retranscribe, 완성본→skip, 없음→transcribe)
- [ ] **Step 2: 유니코드 경로 테스트 추가** — `tmp_path`에 `제티ジェ티.mp4`·`ジェティ.mp4` 생성 후 `plan_for`/`partial_path_for`가 코드포인트 왜곡 없이 동작 (`Path` 기반이라 자동이지만 회귀 핀으로 유지)
- [ ] **Step 3: pytest 실행 → 전부 FAIL 확인** (`ModuleNotFoundError: transcriber_core`)
- [ ] **Step 4: 구현** — 기존 `execution/transcribe_videos.py`의 `format_timestamp/format_segment/build_header/build_footer/collect_mp4s/경로 함수`를 이식하고 `format_eta`·`plan_for`·`MODEL_CHOICES` 추가. `build_header`는 Path가 아닌 `str`을 받도록 일반화
- [ ] **Step 5: pytest 통과 확인** → **Step 6: 커밋** `feat: core 순수 함수 (포맷/경로/큐 판정)`

### Task 3: 검증기 — 인메모리 무결성 검사

**Files:**
- Modify: `transcriber_core.py`
- Test: `tests/test_core_verify.py`

**Interfaces:**
- Consumes: Task 2의 `format_timestamp`(테스트 픽스처 작성용)
- Produces:
  - `@dataclass VerifyResult: ok: bool; issues: list[str]`
  - `verify_transcript(txt: Path, video_stem: str, duration_sec: float | None) -> VerifyResult`
  - 상수: `COVERAGE_SLACK_SEC = 300`, `MAX_GAP_SEC = 600`, 커버리지/갭 검사는 `duration_sec >= 60`일 때만

- [ ] **Step 1: 실패 테스트 작성** — `tmp_path`에 txt를 만드는 헬퍼로 7케이스: ①정상 트랜스크립트(헤더/푸터 일치/오름차순/시작 0초/커버리지 충족) → ok ②푸터 세그먼트 수 불일치 → FAIL+사유 ③타임스탬프 내림차순 → FAIL ④시작이 `[00:0x:xx]`(60초 이상) → FAIL ⑤마지막 타임스탬프가 `duration-300` 미달 → FAIL ⑥연속 타임스탬프 갭 601초 → FAIL ⑦`.txt.part` 잔존 → FAIL. 추가: `duration_sec=None`(손상 영상)이면 커버리지·갭 검사 생략하고 나머지만 판정, UTF-8 깨진 바이트 파일 → FAIL
- [ ] **Step 2: pytest FAIL 확인** → **Step 3: 구현** — `.tmp/verify_jetti_outputs.py`의 검증 로직 이식(체크 함수 분리, 25줄 이하 유지) → **Step 4: pytest 통과** → **Step 5: 커밋** `feat: 전사 결과 무결성 검증기`

### Task 4: 엔진 래퍼 — 전사 실행·진행 콜백·취소

**Files:**
- Modify: `transcriber_core.py`
- Test: `tests/test_core_engine.py`

**Interfaces:**
- Consumes: Task 2의 포맷/경로 함수
- Produces:
  - `@dataclass(frozen=True) TranscribeConfig: model_id="large-v3"; language="ko"; compute_type="int8"; beam_size=5; cpu_threads: int | None = None`
  - `@dataclass TranscribeOutcome: segment_count: int; elapsed_sec: float; duration_sec: float; cancelled: bool`
  - `ProgressCB = Callable[[float, float, int], None]` — `(현재초, 전체초, 세그먼트수)`
  - `transcribe_video(model, video: Path, config: TranscribeConfig, on_progress: ProgressCB | None = None, cancel_event: threading.Event | None = None) -> TranscribeOutcome` — `model`은 `.transcribe(path, language=, beam_size=, vad_filter=True, condition_on_previous_text=False)`가 `(세그먼트 이터레이터, info)`를 반환하는 어떤 객체든 받는다(duck typing — fake 모델 테스트 가능). 빈 텍스트 세그먼트는 건너뜀. 세그먼트마다 cancel_event 확인 → 즉시 중단, `.part` 유지, `cancelled=True`. 정상 완료 시 `.part` → `.txt` rename
  - `load_model(config: TranscribeConfig)` — faster-whisper 지연 임포트, `WhisperModel(model_id, device="cpu", compute_type=, cpu_threads=, num_workers=1)`

- [ ] **Step 1: 실패 테스트 작성** — fake 모델(세그먼트 3개, `SimpleNamespace(start=.0,end=1.0,text=" 안녕 ")` 등, `info=SimpleNamespace(duration=10.0)`): ①정상 — txt에 헤더+3줄+푸터, `.part` 소멸, outcome `(3, ≥0, 10.0, False)` ②빈 텍스트 세그먼트 스킵 ③`on_progress`가 세그먼트마다 `(end, 10.0, n)` 호출 ④중간에 `cancel_event.set()` → outcome.cancelled=True, txt 없음, `.part` 존재, 이후 세그먼트 미기록
- [ ] **Step 2: pytest FAIL 확인** → **Step 3: 구현** — 기존 `transcribe_video/_write_segments` 이식 + 콜백/취소 주입, 25줄 이하로 분리 → **Step 4: pytest 통과** → **Step 5: 커밋** `feat: 전사 엔진 래퍼 (진행 콜백·취소·원자적 완성)`

### Task 5: 유틸 — 영상 길이 프로브·절전 방지

**Files:**
- Modify: `transcriber_core.py`
- Test: `tests/conftest.py`, `tests/test_core_utils.py`

**Interfaces:**
- Produces:
  - `probe_duration(video: Path) -> float | None` — PyAV로 메타데이터만 읽어 초 반환; 열기 실패/비미디어 → `None` (UI "길이 알 수 없음"용)
  - `prevent_sleep() -> None` / `allow_sleep() -> None` — ctypes `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)` / `(ES_CONTINUOUS)` (단위테스트 없음 — 빌드 후 수동 확인)
  - `tests/conftest.py`: 세션 픽스처 `tiny_mp4` — av로 64x64 검정 프레임 10개(1초) mp4를 `tmp_path_factory`에 생성 (실측 검증: `probe_duration` 결과가 0.9~1.5초)

- [ ] **Step 1: conftest에 av 기반 `tiny_mp4` 픽스처 작성** (비디오 전용 mp4 — 오디오 불요) → **Step 2: 실패 테스트** — `probe_duration(tiny_mp4)` ≈ 1.0초(0.9~1.5), `probe_duration(텍스트 파일)` → `None` → **Step 3: pytest FAIL** → **Step 4: 구현** → **Step 5: pytest 통과** → **Step 6: 커밋** `feat: 영상 길이 프로브(av)·절전 방지 유틸`

### Task 6: GUI — A안 심플 큐형

**Files:**
- Create: `gui_app.py`

**Interfaces:**
- Consumes: Task 2~5 전부 (`collect_mp4s`, `plan_for`, `probe_duration`, `MODEL_CHOICES`, `load_model`, `transcribe_video`, `verify_transcript`, `prevent_sleep/allow_sleep`, `format_eta`)
- Produces: `python gui_app.py` 실행 창. `if __name__ == "__main__"` 가드로 import 시 Tk 미생성

- [ ] **Step 1: 레이아웃 구현 (A안 준수)** — 상단: `[파일 추가] [폴더 추가] [선택 제거]` + `모델: Combobox(MODEL_CHOICES 표시명, 기본 large-v3, readonly, 실행 중 disabled)`; 중앙: Treeview(파일명/길이/상태/진행 — 길이는 `probe_duration`→"2시간 1분" 표시, None이면 "길이 알 수 없음". 진행 셀은 `%` + `format_eta(경과/현재초×(전체초-현재초))` — 기존 `_progress_line` 처리율 외삽 그대로); 하단: 전체 진행 `Progressbar` + `[▶ 변환 시작]`(실행 중 `[■ 취소]`로 전환) + 로그 `Text`(readonly, 최근 줄 자동 스크롤). 파일/폴더 다이얼로그는 `filedialog.askopenfilenames(filetypes=[("MP4","*.mp4")])` / `askdirectory` — 폴더는 `collect_mp4s`
- [ ] **Step 2: 추가 시 판정** — 각 mp4에 `is_complete` → 완성본 있으면 `verify_transcript(txt, stem, probe_duration(v))` 즉시 실행: ok→"완료(기존)", fail→"완료(기존·검증FAIL)" + 실패 stem 집합 등록; 없으면 "대기". 중복 추가는 무시
- [ ] **Step 3: 워커 스레드 구현** — 시작 클릭 시 `model = load_model(config)`(모델 바뀌었으면 재로드, 로그에 "모델 로드 중…" 표시) → `prevent_sleep()` → 큐 순회: `plan_for`가 "skip"이면 건너뛰고 상태 유지, "retranscribe"/"transcribe"면 실행. `transcribe_video(..., on_progress=큐 전송, cancel_event=)` → cancelled→"취소됨(.part 보존)" + 배치 중단, 정상→`verify_transcript`→"완료 + 검증 OK" / "검증 FAIL(사유)" + 실패 stem 등록. 파일별 `try/except Exception` → 상태 "실패(사유)" 로그 남기고 다음 파일 계속. `finally: allow_sleep()`. UI 갱신은 전부 `queue.Queue` + `root.after(100, 폴링)` — 워커 스레드에서 위젯 직접 접근 금지
- [ ] **Step 4: 종료 가드** — `WM_DELETE_WINDOW`: 실행 중이면 `askyesno("변환 중입니다. 취소하고 종료할까요?")` → 예: cancel_event set → `thread.join(timeout=10)` → destroy / 아니오: 무시
- [ ] **Step 5: import 스모크** — `python -c "import gui_app"` 성공(창 미생성) + 전체 pytest 회귀 없음
- [ ] **Step 6: 수동 E2E** — `python gui_app.py` → 17초 샘플(`Stream Recorder2/output/제티ジェ티/20261103_210825_*.mp4`) 추가 → 모델 small로 변환 → "완료 + 검증 OK" 표시, 영상 옆 txt 생성, 같은 파일 재추가 시 "완료(기존)" 확인 → **Step 7: 커밋** `feat: tkinter GUI (A안 심플 큐형)`

### Task 7: EXE 빌드 — PyInstaller

**Files:**
- Create: `build.ps1`
- Generate: `requirements-lock.txt`(빌드 시 pip freeze), `dist/StreamTranscriber.exe`

**Interfaces:**
- Consumes: Task 6의 `gui_app.py` (엔트리포인트)

- [ ] **Step 1: build.ps1 작성** — ASCII 전용. 절차: ①`& $pyExe -m venv .venv` ($pyExe = Global Constraints의 uv CPython 3.12 경로) ②`.venv\Scripts\python.exe -m pip install -U pip` ③`pip install -r requirements.txt` ④`pip freeze > requirements-lock.txt` (재현성) ⑤`.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --name StreamTranscriber --collect-all faster_whisper --collect-all ctranslate2 --collect-all tokenizers --collect-all av --collect-all onnxruntime gui_app.py` ⑥성공 로그 출력. `--collect-all` 목록은 ctranslate2/onnxruntime의 DLL·데이터 누락 방지용 — 빌드 에러 시 해당 패키지 훅을 먼저 확인하고 최소 수정
- [ ] **Step 2: 빌드 실행** — `powershell -File build.ps1` (수 분 소요). 실패 시 훅/히든임포트만 조정(엔진 파라미터 변경 금지)
- [ ] **Step 3: 검증** — `dist/StreamTranscriber.exe` 존재 + 크기 50MB 이상; 콘솔에서 `dist\StreamTranscriber.exe` 백그라운드 실행 → 프로세스 생존 확인 후 종료 (GUI 자동 검증은 Task 8 수용 테스트로 대체)
- [ ] **Step 4: 커밋** — `build.ps1`, `requirements-lock.txt` 커밋 (`feat: PyInstaller 단일 EXE 빌드 스크립트`). `dist/`, `build/`, `.venv/`는 커밋 금지

### Task 8: README 완성 + 최종 검증

**Files:**
- Modify: `README.md`

- [ ] **Step 1: README 완성 (한글)** — 사용법(더블클릭 → 파일/폴더 추가 → 시작 → txt 위치), 상태 표 설명(대기/완료(기존)/완료+검증 OK/검증 FAIL→시작 시 자동 재변환/취소됨/실패), 재전사 정책 명시("이어하기 없음 — 중단된 파일은 처음부터 다시"), 빌드법(build.ps1), 모델 캐시 안내(최초 다운로드 3GB), 처리 속도 참고치(CPU 기준 실측 2.2~2.4x)
- [ ] **Step 2: 전체 게이트** — `pytest` 전부 통과 + `git status` 클린
- [ ] **Step 3: 사용자 수용 테스트 안내** — exe 더블클릭 → 실제 사용 → 피드백 수집
- [ ] **Step 4: 커밋** — `docs: README 사용법·빌드 문서 완성`
