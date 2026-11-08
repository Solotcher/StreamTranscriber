# 드래그 앤 드랍 드롭 무반응 수정 설계 (dnd_bind 전환)

- 날짜: 2026-11-08
- 작성: Sisyphus 오케스트레이터 — 사용자 승인 (A안)
- 상태: 설계 확정 (구현 전)
- 규모: 작은 변경 (짧은 설계 — 빌더 체크 생략)
- 선행: `2026-11-08-drag-drop-design.md`(기능 자체) / 진단 보고(원인 규명)

## 의도와 배경 (Why)

드래그 앤 드랍 기능은 배포됐지만 **드롭이 무반응**이었다(사용자 실사용 보고: + 커서·아이콘 드래그는 정상,
드롭 시 파일 미추가 + 로그 0건). systematic-debugging으로 원인을 규명했고, **표준 tkinter `bind`를
tkinterdnd2 전용 `dnd_bind`로 교체**하는 것으로 해결한다. 조용한 실패를 음성 실패로 바꾸는
방어 2종을 함께 넣는다(같은 종류의 사고 재발 방지).

## 원인 (Root Cause)

tkdnd 2.10.3은 `<<Drop>>`를 `event generate`하지 않는다. `tkdnd_generic.tcl:342-428`
`generic::HandleDrop`이 `bind $_drop_target <<Drop>>` **스크립트**를 읽어 **tkdnd 고유 `%` 코드만**
치환한 뒤 `uplevel #0`으로 평가한다. 표준 tkinter 바인딩 스크립트는 Tk 전용 코드
(`%# %b %f %h %k %s %w %E %K %N`)를 포함하므로 tkdnd가 치환하지 않고 리터럴로 남는다 →
tkinter `_substitute()`가 `getint("%#")`에서 `TclError` → **콜백 본체 미실행**.

`--windowed` exe는 stderr가 없어 tkinter의 "Exception in Tkinter callback"이 보이지 않고,
실패 지점이 `_on_drop` 진입 전이라 try/except·app.log 모두를 건드리지 못한다 → 무음 실패.

등록 범위(창 전체)는 정상이다 — `generic::FindWindowWithCommonTypes`가 포인터 아래 위젯에서
toplevel까지 올라가며 등록 타깃(root)을 찾는다. `+` 커서가 뜨는 것이 등록 성공의 증거다.

## 목표 / 비목표 / 반목표

- 목표: 드롭 시 mp4/폴더가 버튼 경로와 동일하게 추가됨(기존 계약 유지)
- 비목표: 드래그 중 시각 피드백 커스텀, 창 밖 드래그(내보내기), 텍스트/URL 드롭
- 반목표: 기존 버튼 경로 회귀, 중복 추가, 변환 실행 중 추가 허용, 조용한 실패 재발

## 접근 비교 (사용자가 A안 선택)

| 접근 | 판정 |
|---|---|
| **A. `dnd_bind`로 교체 (✅ 채택)** | tkinterdnd2 공식 경로. `_substitute_dnd`가 tkdnd 19인자를 `DnDEvent`로 재구성 → `event.data` 정상. 재현 스크립트 CASE B로 실증 |
| B. 표준 `bind` + Tcl `%D` 스크립트 | 동작하나 Python↔Tcl 경계 코드 증가, 공식 경로 이탈 |
| C. windnd/ctypes 직접 구현 | 유지보수 비용 과다 — 기각 |

## 설계 결정

1. **바인딩 교체**: `root.bind("<<Drop>>", ...)` → `root.dnd_bind("<<Drop>>", ...)`.
   콜백은 `DnDEvent`를 받으며 `event.data`를 그대로 `_on_drop`에 전달한다(추출 로직 유지).
2. **action 반환**: tkdnd 콜백은 `copy/move/link/ask/private` 중 하나를 반환해야 한다 →
   드롭 처리 결과와 무관하게 `"copy"` 반환.
3. **등록 자가검증(방어 1)**: 등록 직후 `root.tk.call('bind', root._w, '<<Drop>>')` 결과에
   tkdnd 치환 코드(`%D`)가 없으면 → 등록 해제 + "드래그 등록 실패" 로그. 조용한 실패를
   음성 실패로 전환한다. 로그 경로는 `append_app_log` + GUI 로그.
4. **콜백 예외 기록(방어 2)**: `root.report_callback_exception`을 오버라이드해 Tkinter 콜백
   예외를 app.log에 남긴다. windowed exe의 stderr 부재를 우회해 조용한 실패를 차단한다.
5. **DnD 비활성 폴백 유지**: `create_root()`의 tk.Tk() 폴백과 `register_drop_target`의
   no-op은 그대로 유지한다(드래그만 비활성, 앱 정상).
6. **기존 계약 무손대**: `plan_drop` 분류·`_add_files` 추가 경로·"변환 중 거부" 가드는 손대지 않는다.

## 검증 경계

- 자동: 바인딩 방식 회귀 핀(표준 `bind`로 되돌리면 실패), 자가검증 실패 시 등록 해제·로그,
  콜백 예외 로그 기록, 기존 94개 스위트 유지, exe 재빌드 + tkdnd 바이너리 아카이브 확인
- 자동(선택): `.tmp/dnd_repro.py`의 tkdnd 디스패치 에뮬레이션을 Tk 필요 회귀 테스트로 승격
- 수동(사용자 수용): 실제 OS 드래그 — 파일 / 폴더 / 공백·이모지 경로 / 비mp4 혼합 / exe

## 빌더에게 남긴 것

- `dnd_bind`가 없는 환경(구버전 tkinterdnd2)에서는 `getattr` 조회 후 표준 bind로 **폴백하지 않는다**
  (그것이 이번 버그의 원인) → 실패 로그만 남기고 등록을 건너뛴다
- 자가검증 판정 문자열은 `%D` 단일 표식으로 충분(구현 시 실제 스크립트 형태 확인 후 확정)
- GUI 문구는 한국어, 로그 파일은 `~/.cache/stream-transcriber/app.log`
