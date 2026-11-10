# SRT/SMI 자막 출력 설계 (C안 — 변환 시 동시 출력 + 기존 TXT 변환)

- 날짜: 2026-11-10
- 작성: Sisyphus 오케스트레이터 — 사용자 승인 (C안 + UI 옵션 요구사항 확정)
- 상태: 설계 확정 (구현 전)
- 규모: 작은 변경 (짧은 설계 — 빌더 체크 생략)
- 선행 조사: SRT/SMI 가능성 보고(2026-11-10, rules_mcp_logging.md) — TXT는 시작 시각만 보유, CPU는 seg.end 보유, GPU는 JSON offsets.to를 버리고 있음이 실측됨

## 의도와 배경 (Why)

변환 결과를 자막 플레이어에서 바로 쓰기 위함. 현재 출력은 원본 스크립트용 TXT(`[HH:MM:SS] 문장`,
시작 시각만)뿐이다. 사용자 결정: **C안** — ① 변환 시 자막 동시 출력 + ② 기존 TXT 일괄 변환, 둘 다.
단, **변환 시작 전에** 자막 형식을 선택하는 UI 옵션으로, **SRT와 SMI를 각각 선택 가능**하게 한다.

## 원인이 될 제약 (Root Constraint)

- TXT는 시작 시각만 보유(소수점 버림 초) → TXT 기반 변환은 종료 시각 추정 필요(다음 세그먼트 시작 =
  표준 휴리스틱). SMI는 시작 시각만 사용하는 형식이라 무손실, SRT는 종료 필수라 추정.
- 변환 경로(CPU/GPU)는 정확한 종료 시각을 이미 갖고 있다 — CPU `seg.end`(진행률에만 사용 중),
  GPU JSON `offsets.to`(밀리초, 현재 `parse_transcription_json`이 버림). → 변환 시 출력은 밀리초 정밀도.

## 목표 / 비목표 / 반목표

- 목표: ① 상단바에 자막 옵션(SRT/SMI 체크박스, 실행 전 선택) ② 변환 성공 시 선택 형식 동시 출력
  ③ 완료(기존) 스킵 파일도 기존 TXT에서 자막 생성(이미 자막이 있으면 건너뜀)
- 비목표: 자막 스타일 편집 UI, SRT/SMI 이외 형식(VTT/ASS), 자막 미리보기, 다중 언어 트랙,
  번역, .part 단계 자막 기록(자막은 TXT 확정 후에만 생성)
- 반목표: TXT 포맷 변경(품질 동일성 계약 위반), 자막 저장 실패가 변환 실패로 표시되는 것,
  실행 중 옵션 변경(체크박스는 실행 중 잠금 — 기존 편집 잠금 계약에 합류), TXT 재인코딩

## 접근 비교 (사용자가 C안 선택)

| 접근 | 판정 |
|---|---|
| **C. 변환 시 동시 출력 + 기존 TXT 변환 (✅ 채택)** | 포매터 공유로 중복 최소. 변환분은 밀리초 정밀, 기존분은 초 정밀(SMI 무손실) |
| A. 변환 시 동시 출력만 | 기존 TXT 자산 활용 불가 |
| B. 기존 TXT 변환만 | 신규 변환에 정밀 자막 불가 |

## 설계 결정 (사용자 결정 + 작성자 결정)

1. **UI**: 상단바에 `자막:` 라벨 + `SRT`·`SMI` 체크박스 2개(독립 선택, 기본 **둘 다 해제** = TXT만,
   기존 사용자 동작 불변). 실행 중 편집 잠금에 합류(`_set_editing_enabled`).
2. **읽기 시점(스레드 안전)**: 자막 형식은 **변환 시작 클릭 시 메인 스레드에서 한 번만 읽어** 배치에
   전달한다 — 워커 스레드의 위젯 접근은 v1 E2E에서 실측된 결함(work_log)이므로 금지.
3. **포매터는 core 순수 함수**: `transcriber_core`에 `format_srt`/`format_smi`/`format_srt_timestamp`/
   `parse_txt_segments`/`infer_ends`/`write_subtitles`/`generate_subtitles_from_txt` 추가.
   SRT=`HH:MM:SS,mmm --> HH:MM:SS,mmm`+번호 블록, SMI=`<SAMI>`+KRCC 스타일+`<SYNC Start=밀리초>`
   (마지막은 빈 SYNC로 종료 표시).
4. **종료 시각 흐름**:
   - 변환 경로: CPU는 `_write_segments`가 `(seg.start, seg.end, 텍스트)`를 수집해 `TranscribeOutcome`
     에 신규 필드 `subtitle_rows`(기본값 `()`, 기존 계약 무손대)로 반환. GPU는
     `parse_transcription_json`을 `(start, end, text)` 3-튜플로 **계약 진화**(기존 2-튜플 테스트 갱신)
     → outcome에 rows. TXT 기록부는 기존 format_segment 그대로(무손대).
   - 스킵 경로(완료(기존)): `parse_txt_segments` → `infer_ends`(다음 시작, 최소 1초, 마지막은
     `probe_duration` 값, 없으면 시작+3초) → 자막 생성.
5. **파일 기록 규칙**: `{stem}.srt`는 UTF-8, `{stem}.smi`는 UTF-8 BOM(`utf-8-sig`) — 플레이어 호환.
   변환 경로는 **항상 새로 기록**(신규 데이터), 스킵 경로는 **이미 자막이 있으면 건너뜀**(수동 편집 보호;
   재변환으로 TXT가 갈린 경우는 변환 경로가 덮어쓰므로 자연 갱신).
6. **실패 처리**: 자막 저장 실패(OSError)는 **행을 실패로 만들지 않는다** — TXT가 성공 계약의 본체.
   GUI가 try/except로 로그만 남긴다(바깥 경계에서 사용자 메시지 — 글로벌 코딩 룰). 상태 표는 변화 없음
   (상태는 전사 결과를 표현), 자막 생성은 로그로 보고.
7. **엔진 경계 유지**: whisper_cpp_engine은 transcriber_core의 포맷/검증 계약을 재사용(기존 설계 유지).
   GUI는 옵션 전달과 파일 기록 호출만.

## 검증 경계

- 자동: 포매터 블록 구조(SRT 쉼표 밀리초·번호, SMI SYNC/KRCC/빈 SYNC), TXT 파서(헤더/푸터 스킵),
  종료 추정(다음 시작·최소 1초·마지막 duration/None), 파일 기록(BOM·OSError·존재 스킵),
  outcome.subtitle_rows(CPU/GPU), parse 3-튜플 진화, `_subtitle_formats` 읽기(fake로 핀)
- 수동: exe에서 자막 옵션 체크 → 변환 → .srt/.smi 생성 확인, 완료(기존) 파일 재시작 시 자막 생성 확인,
  플레이어(팟플레이어 등)에서 자막 표시 확인

## 빌더에게 남긴 것

- SMI STYLE 블록의 정확한 CSS 문자열(구현 시 표준 SAMI 예제 기준 확정, 테스트는 구조만 핀)
- `parse_transcription_json` 3-튜플 진화 시 기존 2-튜플 테스트의 갱신 범위(tests/test_gpu_parse.py)
- 체크박스 위젯 변수(tk.BooleanVar)는 FakeTk 테스트 대상이 아니라 `_subtitle_formats`만 fake로 핀
- 스킵 경로 로그 문구(한국어)와 자막 저장 로그 문구 세부
