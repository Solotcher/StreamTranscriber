# 기존 TXT 단독 SRT/SMI 변환 구현 계획 (C — 폴더 + 파일 다중 선택)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 영상 없이 남은 과거 TXT를 선택(폴더/파일)해 SRT/SMI로 일괄 변환하는 GUI 진입점을 추가한다.

**Architecture:** 코어는 `collect_txts` 헬퍼 1개만 신규(변환 함수는 기존 재사용). GUI는 하단 바 버튼 2개 → 기존 `자막: SRT/SMI` 체크박스를 클릭 시점에 읽고, 워커 스레드에서 파일별 `generate_subtitles_from_txt`를 돌려 `txt_done` 전용 이벤트로 잠금 해제·요약 로그를 남긴다(전사 배치 상태 무손대).

**Tech Stack:** Python 3.12 표준 라이브러리만 (신규 의존성 없음)

**Spec:** `docs/superpowers/specs/2026-11-10-txt-standalone-conversion-design.md`

## Global Constraints

- **코어 변경은 collect_txts 1개뿐** — generate_subtitles_from_txt/parse_txt_segments/infer_ends/write_subtitles는 기존 재사용(테스트 존재)
- TXT 변환은 **전사 배치 상태 표·진행 막대를 건드리지 않는다** — 전용 `txt_done` 이벤트, `batch_done` 재사용 금지
- 체크박스 두 개 모두 해제면 `messagebox.showinfo("알림", "자막 형식(SRT/SMI)을 먼저 선택하세요.")` 후 중단
- 변환은 워커 스레드(`self.worker` 재사용) — 실행 중 큐 편집·드롭·시작·재변환 클릭은 기존 잠금 계약으로 차단, 취소 없음
- 파일별 OSError는 실패 집계 후 계속 진행 — 한 파일 실패가 전체를 중단하지 않는다
- 마지막 자막 종료는 영상 부재 시 시작+3초(infer_ends None 계약) — UI 문구 한국어, 기존 테스트 전부 유지 통과
- 함수 25줄 이하, guard clause, 매직넘버 상수화 (글로벌 코딩 룰)

## Review Focus

1. **batch_done 재사용 오염** — TXT 변환 종료를 batch_done로 처리하면 큐 요약 로그("완료 0 / 전체 0")와 진행 막대 100%가 오염됨 → txt_done 전용 이벤트, Task 2 테스트
2. **worker 이중 실행** — 변환 중 변환/시작 버튼 클릭 → self.worker 가드로 로그 후 중단해야 함(무음 no-op 금지) → Task 2 테스트
3. **체크박스 미선택 무음 실행** — 형식 미선택 시 안내 후 중단 → Task 2 테스트
4. **collect_txts 오탐** — `.txt.part`/`.srt`/`.smi`/디렉터는 수집 대상이 아님 → Task 1 테스트
5. **한 파일 실패가 전체 중단** — OSError는 실패 집계 후 계속 → Task 2 테스트

---

### Task 1: core — collect_txts 헬퍼

**Files:**
- Modify: `transcriber_core.py` (`collect_mp4s` 바로 뒤)
- Test: `tests/test_core_subtitle.py` (추가)

**Interfaces:**
- Consumes: 없음
- Produces: `collect_txts(folder: Path) -> list[Path]` — 폴더 안의 `*.txt`를 이름순으로 반환(비재귀, `is_file` 필터). 폴더 부재 시 `FileNotFoundError`

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_core_subtitle.py`에 추가:

```python
def test_collect_txts_sorted_nonrecursive_and_filters(tmp_path):
    from transcriber_core import collect_txts

    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_text("x", encoding="utf-8")
    (tmp_path / "b.txt").write_text("x", encoding="utf-8")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / "v.txt.part").write_text("x", encoding="utf-8")
    (tmp_path / "v.srt").write_text("x", encoding="utf-8")
    (tmp_path / "v.smi").write_text("x", encoding="utf-8")
    (tmp_path / "dir.txt").mkdir()  # 같은 이름 디렉터는 제외
    import pytest
    from transcriber_core import collect_txts as collect

    assert [p.name for p in collect_txts(tmp_path)] == ["a.txt", "b.txt"]
    with pytest.raises(FileNotFoundError):
        collect_txts(tmp_path / "없는폴더")
```

  (import 정리는 구현 시 파일 상단으로 — 함수 내 import는 임시 형태. 최종 코드는 상단 import 사용.)
- [ ] **Step 2: 테스트 실행 → FAIL** — `collect_txts` 부재 ImportError
- [ ] **Step 3: 구현** — `collect_mp4s`와 동일 패턴:

```python
def collect_txts(folder: Path) -> list[Path]:
    """폴더 안의 txt 파일을 이름순으로 반환한다 (하위 폴더 비재귀)."""
    if not folder.is_dir():
        raise FileNotFoundError(f"대상 폴더가 없습니다: {folder}")
    return sorted(p for p in folder.glob("*.txt") if p.is_file())
```

- [ ] **Step 4: 테스트 통과** — `pytest tests/test_core_subtitle.py -q` PASS + 전체 스위트 PASS
- [ ] **Step 5: 커밋** — `git commit -m "feat(subtitle): collect_txts helper for standalone conversion"`

---

### Task 2: GUI — TXT 변환 버튼 2개 + 워커 변환 루프

**Files:**
- Modify: `gui_app.py` (`_build_bottom` start_btn 뒤 버튼 2개, `_set_editing_enabled`에 TXT 버튼 추가, `_on_convert_txt_files`/`_on_convert_txt_folder`/`_start_txt_conversion`/`_run_txt_conversion`/`_finish_txt_conversion` 신규, `_handle_event`에 `txt_done` 분기)
- Test: `tests/test_drop_root.py` (추가)

**Interfaces:**
- Consumes: Task 1 `collect_txts`, 기존 `generate_subtitles_from_txt`/`_subtitle_formats`/`probe_duration` 불요(영상 없음)
- Produces:
  - 하단 버튼: `self.txt_file_btn`(text="📝 TXT 변환", command=`_on_convert_txt_files`) / `self.txt_folder_btn`(text="🗂️ TXT 변환", command=`_on_convert_txt_folder`) — start_btn 뒤, log_text 앞에 pack(side="left")
  - `TranscriberApp._on_convert_txt_files(self) -> None` — 형식 확인 → `askopenfilenames(title="TXT 파일 선택", filetypes=[("TXT", "*.txt"), ("모든 파일", "*.*")])` → `_start_txt_conversion`
  - `TranscriberApp._on_convert_txt_folder(self) -> None` — 형식 확인 → `askdirectory(title="TXT 폴더 선택")` → `collect_txts`(FileNotFoundError → 오류창, 0개 → 안내창) → `_start_txt_conversion`
  - `TranscriberApp._start_txt_conversion(self, txts: list[Path], formats: tuple[str, ...]) -> None` — `self.worker is not None`이면 `self._log("다른 작업 진행 중 — 종료 후 다시 시도하세요")` 후 return, txts 비면 return, 잠금(`_set_editing_enabled(False)` + start_btn/txt 버튼 state="disabled") + 워커 스레드 기동(target=`_run_txt_conversion`)
  - `TranscriberApp._run_txt_conversion(self, txts: list[Path], formats: tuple[str, ...]) -> None` (워커) — 파일별 `generate_subtitles_from_txt(txt, txt, formats, None)`: 기록 있으면 `("log", f"자막 변환: {txt.name} — {파일들}")`+written+=1, 없으면 `("log", f"자막 건너뜀: {txt.name}")`+skipped+=1, OSError는 `("log", f"자막 변환 실패: {txt.name} — {exc}")`+failed+=1 후 계속. 종료에 `("txt_done", written, skipped, failed)` 발행
  - `_handle_event` 분기: `kind == "txt_done"` → `self._finish_txt_conversion(written, skipped, failed)`
  - `TranscriberApp._finish_txt_conversion(self, written: int, skipped: int, failed: int) -> None` — `self.worker = None`, `_set_editing_enabled(True)`, start_btn/txt 버튼 state="normal", `self._log(f"TXT 자막 변환 완료 — 저장 {written} / 건너뜀 {skipped} / 실패 {failed}")` (진행 막대·큐 상태 무손대)
  - `_set_editing_enabled`: 기존 잠금 목록에 txt_file_btn/txt_folder_btn 추가(전사 배치 중에도 TXT 변환 잠금)

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_drop_root.py`에 추가:

```python
def make_txt_file(directory, name):
    p = directory / name
    p.write_text("# 대화 스크립트\n[00:00:00] 안녕\n", encoding="utf-8")
    return p


def test_run_txt_conversion_logs_and_finishes(tmp_path):
    t1 = make_txt_file(tmp_path, "a.txt")
    make_txt_file(tmp_path, "b.txt")
    (tmp_path / "c.txt").write_text("# 대화 스크립트\n# 완료: 세그먼트 0개\n", encoding="utf-8")  # 0세그먼트 → 건너뜀
    (tmp_path / "d.txt").mkdir()  # 디렉터 충돌 → 실패
    events: list = []

    class FakeApp:
        _run_txt_conversion = gui_app.TranscriberApp._run_txt_conversion
        _emit = staticmethod(lambda event: events.append(event))

    app = FakeApp()
    app._run_txt_conversion([t1, tmp_path / "b.txt", tmp_path / "c.txt", tmp_path / "d.txt"], ("srt",))
    assert ("txt_done", 2, 1, 1) in events  # 저장 2 / 건너뜀 1 / 실패 1
    assert any(e[0] == "log" and "자막 변환: a.txt" in e[1] for e in events)


def test_finish_txt_conversion_unlocks_and_summarizes():
    events: list = []
    locks: list = []
    button_states: list = []

    class FakeApp:
        _finish_txt_conversion = gui_app.TranscriberApp._finish_txt_conversion
        _set_editing_enabled = staticmethod(lambda enabled: locks.append(enabled))
        _log = staticmethod(lambda msg: events.append(("log", msg)))
        start_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))
        txt_file_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))
        txt_folder_btn = types.SimpleNamespace(configure=lambda **kw: button_states.append(kw.get("state")))

    app = FakeApp()
    app.worker = object()  # 변환 실행 중 시뮬레이션
    app._finish_txt_conversion(2, 1, 1)
    assert app.worker is None
    assert locks == [True]
    assert button_states == ["normal"] * 3
    assert any("TXT 자막 변환 완료 — 저장 2 / 건너뜀 1 / 실패 1" in e[1] for e in events if e[0] == "log")


def test_start_txt_conversion_guard_logs_and_does_not_spawn(monkeypatch):
    """이미 실행 중이면 로그 1줄을 남기고 스레드를 기동하지 않는다."""
    events: list = []
    locks: list = []
    created: list = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None):
            created.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(gui_app.threading, "Thread", FakeThread)

    class FakeApp:
        worker = object()  # 이미 실행 중
        _start_txt_conversion = gui_app.TranscriberApp._start_txt_conversion
        _log = staticmethod(lambda msg: events.append(("log", msg)))
        _set_editing_enabled = staticmethod(lambda enabled: locks.append(enabled))
        start_btn = types.SimpleNamespace(configure=lambda **kw: None)
        txt_file_btn = types.SimpleNamespace(configure=lambda **kw: None)
        txt_folder_btn = types.SimpleNamespace(configure=lambda **kw: None)

    app = FakeApp()
    app._start_txt_conversion([Path("a.txt")], ("srt",))
    assert any("다른 작업 진행 중" in e[1] for e in events if e[0] == "log")
    assert created == []  # 스레드 미기동
    assert locks == []  # 잠금도 걸지 않는다
```
- [ ] **Step 2: 테스트 실행 → FAIL** — 메서드 부재 AttributeError
- [ ] **Step 3: 구현** — 위 Produces 그대로. `_build_bottom`은 start_btn.pack 뒤 log_text.pack 앞에 두 버튼 삽입. busy 가드 테스트는 `monkeypatch.setattr("gui_app.threading.Thread", ...)` 방식으로 Thread 생성 여부를 관찰(기동 안 됨을 핀다)
- [ ] **Step 4: 테스트 통과** — `pytest tests/test_drop_root.py -q` PASS + 전체 스위트 PASS + `python -c "import gui_app"` OK
- [ ] **Step 5: 커밋** — `git commit -m "feat(subtitle): standalone txt conversion from folder or files"`

---

### Task 3: README + exe 재빌드 + 최종 검증

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: Task 1~2 전부
- Produces: TXT 변환 진입점이 포함된 `dist\StreamTranscriber.exe`

- [ ] **Step 1: README 갱신** — 자막 옵션 단락에 "**📝 TXT 변환 / 🗂️ TXT 변환** 버튼으로 영상 없이 남은 TXT도 자막으로 변환할 수 있습니다 (폴더/파일 선택, 이미 자막이 있으면 건너뜀)" 추가
- [ ] **Step 2: exe 재빌드** — `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` → `BUILD OK`
- [ ] **Step 3: 최종 검증** — `pytest tests/ -q` 전부 통과 + `git status --short` 클린 + exe 타임스탬프 > 마지막 커밋
- [ ] **Step 4: 글로벌룰 로그** — `C:\Users\User\.gemini\rules_mcp_logging.md`에 표준 섹션 한글 기록
- [ ] **Step 5: 사용자 수용 테스트 안내** — ① SRT 체크 → 📝 TXT 변환(파일) → 선택한 TXT의 .srt 생성 ② 🗂️ TXT 변환(폴더) → 폴더 전체 일괄 ③ 재실행 → 건너뜀 로그 ④ 형식 미선택 시 안내창 ⑤ 플레이어 표시 확인
