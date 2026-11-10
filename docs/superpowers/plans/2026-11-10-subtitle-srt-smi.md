# SRT/SMI 자막 출력 구현 계획 (C안 — 변환 시 동시 출력 + 기존 TXT 변환)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 변환 시작 전에 SRT/SMI를 각각 선택하면, 변환 시 정확한 종료 시각으로 자막을 함께 출력하고 이미 완료된 TXT도 자막으로 변환한다.

**Architecture:** 자막 포매터·TXT 파서·종료 추정은 `transcriber_core` 순수 함수로 (테스트 대상). 두 변환 경로(CPU/GPU)는 엔진이 이미 갖고 있는 종료 시각을 `TranscribeOutcome.subtitle_rows`로 전달하고(GUI 옵션은 시작 시 메인 스레드에서 한 번 읽음), GUI가 성공 행에 자막 파일을 기록·로그한다. 스킵(완료(기존)) 행은 기존 TXT 파싱 + 종료 추정으로 생성한다.

**Tech Stack:** Python 3.12 표준 라이브러리만 (신규 의존성 없음 — SRT/SMI는 텍스트 형식)

**Spec:** `docs/superpowers/specs/2026-11-10-subtitle-srt-smi-design.md`

## Global Constraints

- **TXT 포맷 무손대** — 품질 동일성 계약. SRT/SMI는 추가 파일(`{stem}.srt`/`{stem}.smi`)일 뿐
- `verify_transcript`/`is_complete`/`plan_for`는 .txt만 검사 — 자막 파일은 스킵·재변환·검증 판정에 영향 없음
- SRT 시각 `HH:MM:SS,mmm`(쉼표), SMI `<SYNC Start=밀리초>` 정수 — 인코딩: SRT=`utf-8`, SMI=`utf-8-sig`(BOM)
- 자막 저장 실패(OSError)는 **행을 실패로 만들지 않는다** — GUI가 로그만 남김(상태 표 무변경)
- 변환 경로는 항상 새로 기록(덮어쓰기), 스킵 경로는 이미 자막이 있으면 건너뜀(수동 편집 보호)
- 자막 형식은 **`_on_start`(메인 스레드)에서 한 번만 읽어** 배치에 전달 — 워커의 위젯 접근 금지(v1 E2E 실측 결함)
- 기본값은 **둘 다 해제** = TXT만 (기존 사용자 동작 불변), 모든 UI 문구 한국어, 기존 테스트 전부 유지 통과
- 함수 25줄 이하, guard clause, 매직넘버 상수화 (글로벌 코딩 룰)

## Review Focus

1. **종료 시각 정밀도 혼동** — 변환 경로는 밀리초(엔진 원본), TXT 변환은 초 정밀+추정. SRT end가 start 이하가 되는 행(같은 초 바닥)은 infer_ends가 최소 1초를 보장해야 함 → Task 1 테스트
2. **자막 실패가 변환을 오염** — 자막 기록 중 OSError가 행 실패 상태로 이어지면 TXT 성공 계약이 훼손됨 → Task 4의 GUI try/except + 상태 무변경 (Task 1에서 write_subtitles가 OSError를 전파하는 계약으로 핀)
3. **스레드 위젯 접근 재발** — 워커에서 체크박스를 읽으면 v1 E2E 결함(RuntimeError: main thread) 재발 → `_subtitle_formats`는 `_on_start`에서만 호출, Task 4 테스트가 순수 읽기 함수임을 핀
4. **parse_transcription_json 계약 진화 파급** — 2-튜플 고정 테스트(tests/test_gpu_parse.py)와 GPU TXT 기록부 언패킹이 같이 바뀌어야 함 → Task 3 테스트
5. **재변환과의 상호작용** — 검증 FAIL 재변환 시 TXT가 갈리면 자막도 새로 기록되어야 함(변환 경로는 항상 덮어씀) vs 스킵 경로의 수동 편집 보호(존재 시 건너뜀) → Task 1/4 테스트

---

### Task 1: core 자막 포매터·TXT 파서·종료 추정·파일 기록

**Files:**
- Modify: `transcriber_core.py` (SEG_RE 근처에 추가)
- Test: `tests/test_core_subtitle.py` (신규)

**Interfaces:**
- Consumes: `SEG_RE`(기존)
- Produces:
  - `format_srt_timestamp(seconds: float) -> str` — `"HH:MM:SS,mmm"`
  - `format_srt(rows: Sequence[tuple[float, float, str]]) -> str` — `N\n{start} --> {end}\n문장\n\n` 블록(끝 빈 줄 포함)
  - `format_smi(rows: Sequence[tuple[float, float, str]], title: str = "") -> str` — `<SAMI>`/KRCC 스타일/`<SYNC Start=밀리초><P Class=KRCC>문장</P>`, 마지막 행 뒤 빈 SYNC(`<SYNC Start=마지막end><P Class=KRCC>&nbsp;</P>`)로 종료
  - `parse_txt_segments(txt: Path) -> list[tuple[float, str]]` — `#` 행 무시, SEG_RE로 시작초+문장
  - `infer_ends(rows: Sequence[tuple[float, str]], video_duration: float | None) -> list[tuple[float, float, str]]` — `end = max(다음 시작, 시작+1.0)`, 마지막은 `video_duration`(시작 이상일 때만, 아니면 시작+3.0), 단독 행도 시작+3.0 규칙
  - `write_subtitles(video: Path, rows: Sequence[tuple[float, float, str]], formats: tuple[str, ...]) -> list[Path]` — formats는 `("srt", "smi")`의 부분집합, SRT=`utf-8`/SMI=`utf-8-sig`, 실패 시 OSError 전파, 기록한 경로 반환
  - `generate_subtitles_from_txt(txt: Path, video: Path, formats: tuple[str, ...], video_duration: float | None = None) -> list[Path]` — 형식별로 대상 파일이 이미 있으면 그 형식만 건너뛰고, 없는 것만 parse→infer→기록. 기록한 경로 반환(전부 존재하면 `[]`)

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_core_subtitle.py` 신규:

```python
"""SRT/SMI 포매터·TXT 파서·종료 추정·파일 기록 테스트."""
from pathlib import Path

import pytest

from transcriber_core import (
    format_srt,
    format_srt_timestamp,
    format_smi,
    generate_subtitles_from_txt,
    infer_ends,
    parse_txt_segments,
    write_subtitles,
)


def make_txt(tmp_path, lines):
    txt = tmp_path / "v.txt"
    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return txt


def test_srt_timestamp_uses_comma_millis():
    assert format_srt_timestamp(0) == "00:00:00,000"
    assert format_srt_timestamp(3661.5) == "01:01:01,500"


def test_format_srt_numbered_blocks():
    srt = format_srt([(0.0, 2.0, "안녕"), (2.5, 4.0, "반가워")])
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,000\n안녕\n\n2\n")
    assert "00:00:02,500 --> 00:00:04,000\n반가워" in srt


def test_format_smi_sync_millis_and_blank_close():
    smi = format_smi([(1.0, 3.0, "안녕")], title="v.mp4")
    assert smi.startswith("<SAMI>")
    assert "KRCC" in smi
    assert '<SYNC Start=1000><P Class=KRCC>안녕</P></SYNC>' in smi
    assert '<SYNC Start=3000><P Class=KRCC>&nbsp;</P></SYNC>' in smi  # 종료 표시
    assert smi.rstrip().endswith("</SAMI>")


def test_parse_txt_segments_skips_hash_lines(tmp_path):
    txt = make_txt(tmp_path, ["# 대화 스크립트", "# 원본: v.mp4", "",
                              "[00:01:01] 안녕", "비매칭 줄", "# 완료: 세그먼트 1개, 소요 8초"])
    assert parse_txt_segments(txt) == [(61.0, "안녕")]


def test_infer_ends_next_start_with_min_1s():
    rows = [(0.0, "a"), (0.5, "b")]  # 같은 초 바닥 — 최소 1초 보장
    assert infer_ends(rows, None) == [(0.0, 1.0, "a"), (0.5, 3.5, "b")]


def test_infer_ends_last_uses_duration_when_valid():
    rows = [(0.0, "a"), (10.0, "b")]
    assert infer_ends(rows, 100.0)[-1] == (10.0, 100.0, "b")
    assert infer_ends(rows, 5.0)[-1] == (10.0, 13.0, "b")  # duration이 시작보다 짧으면 +3초


def test_write_subtitles_srt_utf8_and_smi_bom(tmp_path):
    video = tmp_path / "v.mp4"
    rows = [(0.0, 2.0, "안녕")]
    paths = write_subtitles(video, rows, ("srt", "smi"))
    assert [p.suffix for p in paths] == [".srt", ".smi"]
    srt_bytes = (tmp_path / "v.srt").read_bytes()
    assert not srt_bytes.startswith(b"\xef\xbb\xbf")  # SRT는 BOM 없음
    assert (tmp_path / "v.smi").read_bytes().startswith(b"\xef\xbb\xbf")  # SMI는 BOM


def test_write_subtitles_oserror_propagates(tmp_path):
    (tmp_path / "v.srt").mkdir()  # 같은 이름 디렉터 → 기록 실패
    with pytest.raises(OSError):
        write_subtitles(tmp_path / "v.mp4", [(0.0, 2.0, "x")], ("srt",))


def test_generate_subtitles_from_txt_skips_existing(tmp_path):
    video = tmp_path / "v.mp4"
    make_txt(tmp_path, ["# 대화 스크립트", "[00:00:00] 안녕"])
    (tmp_path / "v.srt").write_text("수동 편집본", encoding="utf-8")
    paths = generate_subtitles_from_txt(tmp_path / "v.txt", video, ("srt", "smi"), 100.0)
    assert [p.suffix for p in paths] == [".smi"]  # 기존 srt는 건너뜀(수동 편집 보호)
    assert (tmp_path / "v.srt").read_text(encoding="utf-8") == "수동 편집본"


def test_generate_subtitles_from_txt_all_exist_returns_empty(tmp_path):
    video = tmp_path / "v.mp4"
    make_txt(tmp_path, ["# 대화 스크립트", "[00:00:00] 안녕"])
    (tmp_path / "v.srt").write_text("x", encoding="utf-8")
    (tmp_path / "v.smi").write_text("x", encoding="utf-8")
    assert generate_subtitles_from_txt(tmp_path / "v.txt", video, ("srt", "smi"), None) == []
```

- [ ] **Step 2: 테스트 실행 → FAIL** — `.\.venv\Scripts\python.exe -m pytest tests/test_core_subtitle.py -q` → ImportError(함수 부재)
- [ ] **Step 3: 구현** — `transcriber_core.py`에 위 인터페이스 그대로. SMI STYLE 블록은 표준 SAMI 예제 형태(P margin/font 18pt/흰 글자 검은 배경 + `.KRCC { Name:한국어; lang:ko-KR; SAMIType:CC; }`), 함수 25줄 이하로 분리(예: `_SAMI_STYLE` 상수, `_sami_sync` 헬퍼). `infer_ends`의 마지막 종료는 `duration`이 `start`보다 클 때만 사용
- [ ] **Step 4: 테스트 통과** — `pytest tests/test_core_subtitle.py -q` PASS + `pytest tests/ -q` 기존 회귀 0
- [ ] **Step 5: 커밋** — `git add transcriber_core.py tests/test_core_subtitle.py` → `git commit -m "feat(subtitle): srt smi formatters with txt parser and end inference"`

---

### Task 2: CPU 경로 — 엔진 종료 시각 수집 (TranscribeOutcome.subtitle_rows)

**Files:**
- Modify: `transcriber_core.py` (`TranscribeOutcome`, `_write_segments`, `transcribe_video`)
- Test: `tests/test_core_engine.py` (갱신)

**Interfaces:**
- Consumes: Task 1 없음(독립) — faster-whisper 세그먼트의 `seg.end`
- Produces: `TranscribeOutcome` 신규 필드 `subtitle_rows: tuple[tuple[float, float, str], ...] = ()` (기본값 → 기존 호출·테스트 무손대). `_write_segments(fh, segments, total_sec, on_progress, cancel_event, subtitle_rows: list | None = None) -> tuple[int, bool]` — 기록된 세그먼트만 rows에 `(seg.start, seg.end, seg.text.strip())` 추가. `transcribe_video`는 정상 완료 시 rows를 outcome에 넣고, 취소 시 기본값 `()`

- [ ] **Step 1: 실패 테스트 갱신** — `tests/test_core_engine.py`의 정상 경로 테스트에 추가:
  `assert outcome.subtitle_rows == ((0.0, 1.0, "안녕"), ...)` (기존 fake 세그먼트의 start/end/strip 텍스트 순서대로), 취소 테스트에 `assert outcome.subtitle_rows == ()` 추가
- [ ] **Step 2: 테스트 실행 → FAIL** — `subtitle_rows` 필드 부재로 AttributeError/단언 실패
- [ ] **Step 3: 구현** — 위 Interfaces 그대로. `transcribe_video`에서 rows 리스트를 만들어 `_write_segments`에 전달하고 정상 완료 시 `subtitle_rows=tuple(subtitle_rows)`
- [ ] **Step 4: 테스트 통과** — `pytest tests/test_core_engine.py -q` PASS + 전체 스위트 PASS
- [ ] **Step 5: 커밋** — `git commit -m "feat(subtitle): cpu path collects engine end times into outcome"`

---

### Task 3: GPU 경로 — parse_transcription_json 3-튜플 진화

**Files:**
- Modify: `whisper_cpp_engine.py` (`parse_transcription_json`, `transcribe_video_gpu` TXT 기록부 L400 부근)
- Test: `tests/test_gpu_parse.py`(갱신), `tests/test_gpu_transcribe.py`(갱신)

**Interfaces:**
- Consumes: 없음(독립) — whisper-cli JSON `offsets.from/to`(밀리초)
- Produces: `parse_transcription_json(json_text: str) -> list[tuple[float, float, str]]` — `(from/1000, to/1000, text)`, 빈 텍스트 스킵 유지. `transcribe_video_gpu`의 TXT 기록 루프는 `for _start, _end, text in segments`로 언패킹만 변경(format_segment 무손대), outcome에 `subtitle_rows=tuple(segments)`

- [ ] **Step 1: 실패 테스트 갱신** — `tests/test_gpu_parse.py` 3건을 3-튜플로:
  `assert segs == [(0.0, 2.2, "아 추위감으로 어떻게 봤냐고"), (2.2, 3.88, "어?")]`, `all(r[2].strip() for r in segs)`. `tests/test_gpu_transcribe.py`의 `test_happy_path_writes_same_format_txt`에 `assert outcome.subtitle_rows == ((0.0, 1.0, "안녕"), (1.0, 2.0, "반가워"))` 추가(fake_run JSON의 `offsets: from=s*1000, to=(s+1)*1000`와 정합)
- [ ] **Step 2: 테스트 실행 → FAIL** — 2-튜플 반환으로 단언 실패
- [ ] **Step 3: 구현** — `parse_transcription_json`만 변경(`start_sec = from/1000; end_sec = to/1000` 추가) + `transcribe_video_gpu` 언패킹/outcome
- [ ] **Step 4: 테스트 통과** — `pytest tests/test_gpu_parse.py tests/test_gpu_transcribe.py -q` PASS + 전체 스위트 PASS
- [ ] **Step 5: 커밋** — `git commit -m "feat(subtitle): gpu path keeps engine end times in outcome"`

---

### Task 4: GUI — 시작 전 자막 옵션 + 저장 배선

**Files:**
- Modify: `gui_app.py` (`_build_topbar` 장치 콤보 뒤, `_set_editing_enabled`, `_on_start`, `_run_batch`/`_process_row`/`_finish_row`/PLAN_SKIP 분기 L413)
- Test: `tests/test_drop_root.py` (추가 — GUI fake 테스트 관례)

**Interfaces:**
- Consumes: Task 1 `write_subtitles`/`generate_subtitles_from_txt`, Task 2/3 `outcome.subtitle_rows`, 기존 `probe_duration`/`transcript_path_for`
- Produces:
  - 상단바: `자막:` 라벨 + `self.srt_var`(tk.BooleanVar, 기본 False) + `SRT` 체크박스 + `self.smi_var` + `SMI` 체크박스
  - `TranscriberApp._subtitle_formats(self) -> tuple[str, ...]` — 체크박스 값만 읽는 순수 위젯 리더(`("srt",)`/`("srt","smi")`/`()`)
  - `_on_start`: `subtitle_formats = self._subtitle_formats()` (메인 스레드) → 워커 인자로 전달
  - `_run_batch(model_id, device_selection, subtitle_formats)` → `_process_row(..., subtitle_formats)` → PLAN_SKIP 시 `self._finish_skip_subtitles(row, subtitle_formats)` 후 return, `_finish_row(index, row, outcome, subtitle_formats)`
  - `_finish_row`: 취소가 아니면 `write_subtitles(row.video, outcome.subtitle_rows, subtitle_formats)` — try/except OSError → 로그만(상태 무변경). 기록 시 `자막 저장: {파일명} — {이름들}`, 실패 시 `자막 저장 실패: {파일명} — {사유}`
  - `_finish_skip_subtitles`: `generate_subtitles_from_txt(transcript_path_for(row.video), row.video, formats, probe_duration(row.video))` — 기록 있으면 `자막 저장: …`, 없으면 `자막 건너뜀(이미 존재): …`, OSError 시 `자막 저장 실패: …`
  - `_set_editing_enabled`: 기존 잠금 목록에 srt_check·smi_check 추가

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_drop_root.py`에 추가:

```python
def test_subtitle_formats_reads_checkboxes():
    class FakeApp:
        srt_var = types.SimpleNamespace(get=lambda: True)
        smi_var = types.SimpleNamespace(get=lambda: False)

    assert gui_app.TranscriberApp._subtitle_formats(FakeApp()) == ("srt",)

    class Both(FakeApp):
        smi_var = types.SimpleNamespace(get=lambda: True)

    assert gui_app.TranscriberApp._subtitle_formats(Both()) == ("srt", "smi")


def test_skip_and_finish_subtitle_logging(tmp_path):
    """스킵 행 자막 생성 — 이미 있으면 '건너뜀' 로그, 성공 시 '자막 저장' 로그."""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    txt = tmp_path / "v.txt"
    txt.write_text("# 대화 스크립트\n[00:00:00] 안녕\n", encoding="utf-8")
    (tmp_path / "v.srt").write_text("수동 편집본", encoding="utf-8")  # srt 존재
    logs: list = []

    class FakeApp:
        _finish_skip_subtitles = gui_app.TranscriberApp._finish_skip_subtitles
        _emit = staticmethod(lambda event: logs.append(event))

    FakeApp._finish_skip_subtitles(FakeApp(), types.SimpleNamespace(video=video), ("srt", "smi"))
    written = [e for e in logs if e[0] == "log" and "자막 저장" in e[1]]
    skipped = [e for e in logs if e[0] == "log" and "건너뜀" in e[1]]
    assert written and ".smi" in written[0][1]  # smi만 새로 기록
    assert not skipped  # 무언가 기록됐으면 건너뜀 로그 없음
```

  (주의: `probe_duration`이 가짜 mp4에서 None을 반환하므로 `_finish_skip_subtitles` 내부 호출이 그대로 통과해야 한다 — 실측 후 필요하면 monkeypatch로 probe_duration만 고정. 단언은 로그 이벤트 불변.)
- [ ] **Step 2: 테스트 실행 → FAIL** — `_subtitle_formats`/`_finish_skip_subtitles` 부재
- [ ] **Step 3: 구현** — 위 Produces 그대로. `_build_topbar`는 장치 콤보 뒤에 배치, `_set_editing_enabled`의 잠금 목록에 추가, `_run_batch`/`_process_row`/`_finish_row`/`_on_start` 시그니처에 subtitle_formats 전달 추가
- [ ] **Step 4: 테스트 통과** — `pytest tests/test_drop_root.py -q` PASS + `pytest tests/ -q` 전체 PASS + `python -c "import gui_app"` OK
- [ ] **Step 5: 커밋** — `git commit -m "feat(subtitle): pre-start srt smi option with conversion of existing txt"`

---

### Task 5: README + exe 재빌드 + 최종 검증

**Files:**
- Modify: `README.md` (사용법 3단계 근처에 자막 옵션 한 줄 + 상태 표 불변 명시 불필요)

**Interfaces:**
- Consumes: Task 1~4 전부
- Produces: 자막 옵션이 포함된 `dist\StreamTranscriber.exe`

- [ ] **Step 1: README 갱신** — 사용법에 "**자막: SRT / SMI** 체크박스를 켜면 변환 완료 시 같은 폴더에 `{영상이름}.srt/.smi` 자막을 함께 저장합니다(이미 완료된 영상을 넣고 시작하면 기존 TXT에서 자막만 생성 — 이미 자막이 있으면 건너뜀)" 추가
- [ ] **Step 2: exe 재빌드** — `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` → `BUILD OK`
- [ ] **Step 3: 최종 검증** — `pytest tests/ -q` 전부 통과 + `git status --short` 클린 + exe 타임스탬프가 마지막 커밋 이후
- [ ] **Step 4: 글로벌룰 로그** — `C:\Users\User\.gemini\rules_mcp_logging.md`에 Work Summary / Files Modified / Root Cause / Resolution / Verification / Follow-ups 한글 기록
- [ ] **Step 5: 사용자 수용 테스트 안내** — ① SRT만 체크 → 변환 → .srt 생성·TXT 무변경 ② SMI만 체크 → .smi 생성(BOM) ③ 둘 다 체크 → 둘 다 ④ 완료(기존) 파일로 시작 → TXT에서 자막 생성 ⑤ 팟플레이어 등에서 자막 표시 확인
