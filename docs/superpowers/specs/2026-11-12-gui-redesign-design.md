# Stream Transcriber GUI 리디자인 설계 문서 (안3 · 스튜디오)

- 날짜: 2026-11-12
- 작성: GLM-5.3-Flash (Sisyphus 오케스트레이터) — 사용자 브레인스토밍 + Penpot 목업 3안 확정
- 상태: 빌더 체크 완료 — 사용자 승인 대기
- 목업: Penpot "GUI 리디자인 목업" 페이지 — `안3 · 스튜디오 다크 (mocha)` + `안3L · 스튜디오 라이트 (latte)`

## 1. 의도와 배경 (Why)

v1 A안 "심플 큐형"은 파일/폴더 추가 + 모델 콤보 + 큐 + 로그였으나, 이후 GPU 장치 콤보·
자막(SRT/SMI) 체크박스 2개·TXT 변환 버튼 2개가 상단에 추가되며 기능 대비 UI 밀도가
과다해졌다. 사용자가 새 디자인을 요청해 Penpot에서 목업 3안을 만들어 비교했고,
**안3(상태 요약 카드 + 2행 툴바 + 하단 도크)**가 선택됐다. 라이트/다크 전환과
레이아웃 재구성이 명시적 요구였다.

## 2. 목표 (Goals)

1. 안3 레이아웃 구현: 헤더 → 상태 요약 카드 3개(대기/변환중/완료·OK 실시간 카운트) →
   툴바 1행(+파일, +폴더, TXT 파일, TXT 폴더, 모델 콤보, 장치 콤보) → 툴바 2행(자막
   SRT·SMI 체크 + 우측 힌트 텍스트) → 큐 패널(Treeview: 파일명·상태·진행률) → 하단
   도크(전체 진행바 + ETA + [선택 제거][전체 삭제][변환 시작]) → 로그 1줄(클릭 시 접이식 확장)
2. 라이트(latte)/다크(mocha) 토큰 쌍 + **테마 전환 버튼** (헤더 우측). 기본 다크(mocha)로
   시작하며 **선택은 저장하지 않음**(세션 동안만 유지 — 설정 파일 신규 기능 없음)
3. ttkbootstrap 2.2.7 **커스텀 테마 패밀리 "studio"** (light=latte, dark=mocha) —
   hex 하드코딩 금지, 토큰→테마 앵커 매핑
4. 기존 기능 100% 유지 (아래 비목표 참조)

## 3. 비목표 (Non-goals)

- 기능 변경 없음: 전사 엔진·검증기·스킵 판정·큐 로직·GPU/CPU 폴백 무손대
- 아이콘 라이브러리/이미지 에셋 도입 금지 (텍스트·기호만 — PyInstaller 경량 유지)
- 창 반응형/리사이즈 레이아웃 (고정 크기 유지)
- 다국어 (한글 고정), macOS/Linux 대응

## 4. 반목표 (Anti-goals — 동작해도 실패)

- 기존 127테스트 회귀 (UI 계약 테스트는 갱신 허용하되 커버리지 축소 금지)
- 워커 스레드→위젯 직접 접근 위반 (queue→after 폴링 규칙 유지 — v1 E2E 결함 재발 방지)
- DnD 계약 파손: `dnd_bind` 전환·등록 직후 자가검증(%e 표식)·`report_callback_exception`
  로깅·실행 중 드롭 거부 가드 전부 유지
- PyInstaller 빌드 파손 (onefile·windowed·tkdnd 번들 유지)

## 5. 사용자가 결정한 것

| 항목 | 결정 |
|---|---|
| 진행 경로 | A안 — Penpot 목업先行 → MCP로 디자인 확정 → ttkbootstrap 구현 |
| 디자인 | 목업 3안 중 **안3 · 스튜디오 다크(mocha)** |
| 테마 | **라이트+다크 전환** (latte/mocha 토큰 쌍) |
| 레이아웃 | **재구성** (상태 카드·툴바 2행·도크) |
| 구현 스택 | tkinter 유지 + **ttkbootstrap 2.2.7** (2026-11-05 배포, Treeview 지원) |
| 큐 행 제거 | **도크에 [선택 제거] 버튼 추가** ([전체 삭제] 옆 — 빌더 체크 파인딩 해소) |
| 테마 유지 | **저장 없음** — 실행 시 기본 다크(mocha), 전환은 세션 동안만 |
| 완료·OK 카드 | **완료(기존) + 완료(검증 OK) 포함** 카운트 (FAIL·실패·취소는 큐 행 표시만) |

## 6. 접근 기록 (Approaches)

- 경로: A안 Penpot先行(채택 — 디자인이 목적인 요청) / B안 ttkbootstrap 기본 테마 즉시
  적용(기각 — "새로 디자인" 취지 미충족) / C안 customtkinter·Flet 교체(기각 —
  customtkinter Treeview 미지원 원문 확인, Flet은 127테스트·빌드 전면 재검증 대공사)
- 디자인: 안1(카드 그룹핑·nord) / 안2(2분할·라이트) / **안3(상태 카드·mocha, 채택)** —
  사용자 선택. 선택 근거: 변환 상태 가시성 최상, 기능 추가분의 자리 마련이 가장 깔끔
- 위젯 스타일: ttkbootstrap(채택) vs customtkinter(기각 — Treeview 부재) vs 순수 ttk
  스타일링(기각 — 커스텀 테마 비용 대비 기능 부족)

## 7. 디자인 토큰 (ttkbootstrap 커스텀 테마 "studio" 입력값)

| 토큰 | 다크 (mocha) | 라이트 (latte) | 용도 |
|---|---|---|---|
| bg | #1E1E2E | #EFF1F5 | 창 배경 |
| surface | #181825 | #E6E9EF | 카드·패널 |
| surface2 | #313244 | #CCD0DA | 보조 칩·입력·헤더행 |
| border | #45475A | #BCC0CC | 경계·취소됨 칩 |
| fg | #CDD6F4 | #4C4F69 | 본문 텍스트 |
| muted | #A6ADC8 | #6C6F85 | 보조 텍스트 |
| dim | #6C7086 | #9CA0B0 | 힌트 텍스트 |
| primary | #89B4FA | #1E66F5 | 변환중·주버튼·진행바 |
| primaryFg | #1E1E2E | #FFFFFF | primary 위 텍스트 |
| success | #A6E3A1 | #40A02B | 완료 |
| warning | #F9E2AF | #DF8E1D | 대기 카드 액센트 |
| danger | #F38BA8 | #D20F39 | 검증 FAIL·전체 삭제 |

상태→색 매핑: 변환중=primary / 대기=surface2 / 완료=success / 검증 FAIL=danger /
취소됨=border. 상태 카드 3개 액센트: 대기=warning, 변환중=primary, 완료·OK=success.

마이크로 카피(정확한 문자열 — 빌더 체크에서 목업 미열람 이슈로 명시): 툴바 2행 우측 힌트 =
`드래그 앤 드롭 지원 · 모델 캐시: large-v3 · small` / 로그 접힘 상태 =
`로그: <마지막 줄> (펼치기 ▾)` / 상태 카드 라벨 = `대기` · `변환중` · `완료 · OK` /
헤더 우측 테마 버튼 = `테마 ▾` (클릭 시 라이트↔다크 즉시 전환).

작성자 판정(빌더 체크 처리 — 사용자 확인 목록에 포함): **[전체 삭제]는 큐 목록에서만
제거**하고 산출 TXT/SRT/SMI 파일은 절대 건드리지 않는다 + askyesno 확인 대화상자 추가.
[선택 제거]는 Treeview 선택 행만 제거(기존 _set_editing_enabled 잠금 계약 동일).

## 8. 구현 방향 (빌더가 세부 결정)

- ttkbootstrap 2.x 커스텀 테마: semantic-anchor Theme 정의로 mocha/latte 2종 생성,
  `App(light_theme=..., dark_theme=...)` 페어링 + `toggle_theme()`. 정확한 API는
  공식 문서(theming 가이드) 원문 확인 후 사용
- 큐: `ttk.Treeview` (columns: 파일명·상태·진행률) + 태그 기반 행 색상. 행별 진행바는
  하단 도크의 전체 진행바로 대체(목업과 동일) — 행별 캔버스 위젯 금지(무게)
- 로그 접이식: 기본 1줄 라벨, 클릭 시 Text 위젯 프레임 토글 (기존 `_log`의
  append_app_log 병행 기록 유지)
- DnD: ttk.App 루트 + `TkinterDnD._require(root)` 패턴으로 tkinterdnd2 병행(후보안).
  `create_root`/`register_drop_target`의 기존 자가검증·폴백 경로 보존. 호환성 검증은 빌더 몫 —
  실패 시 대안(테마만 Style 주입)으로 전환 가능하되 계약 유지
- 폰트: `set_global_family("Segoe UI")` (한글은 Windows 시스템 폴백) — 빌더 판단 허용
- High-DPI: `ttk.App` 자동 처리 (Windows)

## 9. 제약 (Constraints)

- Windows 10/11 전용, PyInstaller onefile+windowed 유지, tkdnd 바이너리 번들 유지
- ttkbootstrap 의존성 1개 추가(구동 시 Pillow 필요 — 이미 onnxruntime 등으로 간접 존재
  여부와 무관하게 명시 설치), requirements-lock 갱신
- build.ps1: `--collect-all ttkbootstrap` 등 수집 항목 점검 → 빌드 후 CArchiveReader 검증

## 10. 검증 기준 (Verification)

1. pytest 127테스트 전부 통과 + 신규 UI 계약 테스트(테마 토큰 존재·상태 색 매핑·
   로그 토글 등 최소 3건) 추가
2. build.ps1 BUILD OK → exe에서 테마 전환·목업 대응 레이아웃 실측
3. 사용자 수용 테스트: 실제 방송 녹화 GPU 변환 + 드래그 앤 드롭 + 라이트/다크 전환

## 11. 빌더에게 남긴 것

- ttkbootstrap 커스텀 테마의 정확한 정의 API와 Treeview/Progressbar 스타일 키
- `TkinterDnD._require` 호환성 실증 (실패 시 Style 주입 대안)
- 위젯 배치 디테일(padding·간격 — 목업 비율 준수 범위에서 조정)
- 테스트 갱신 목록과 신규 계약 테스트 설계
