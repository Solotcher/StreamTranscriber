# 드래그 앤 드랍 파일 추가 설계 (tkinterdnd2)

- 날짜: 2026-11-08
- 작성: GLM-5.3-Flash (Sisyphus 오케스트레이터) — 사용자 승인 (A안)
- 상태: 설계 확정 (구현 전)
- 규모: 작은 변경 (짧은 설계 — 빌더 체크 생략)
- 선행: v1 설계 §3이 비목표로 둔 "드래그앤드롭"을 이번에 해제

## 의도와 배경 (Why)

MP4를 탐색기에서 창으로 끌어다 놓아 큐에 추가하는 UX. v1 때 tkinterdnd2의
PyInstaller 번들링 리스크로 비목표 처리했으나, 조사 결과 tkinterdnd2가 이제
**자체 PyInstaller 훅으로 TkDnD 바이너리를 수집**(PyPI 공식 문서 확인)해 리스크가
해소됐고, 본 프로젝트 빌드 스택(PyInstaller 6.22.3 + hooks-contrib 2026.9,
9회 빌드 실측)과 호환된다.

## 목표 / 비목표 / 반목표

- 목표: 창 전체에 드롭 → mp4 파일은 📁 버튼과 동일하게 추가, 폴더는 📂 버튼과
  동일하게 내부 mp4 전체 추가, mp4 아닌 파일은 "N개 제외" 로그
- 비목표: 창 밖으로 끌어내기(내보내기), 드래그 중 시각 피드백 커스텀, 텍스트/URL 드롭
- 반목표: 기존 추가 경로(버튼)의 회귀, 중복 추가(기존 _add_files 계약 재사용),
  tkinterdnd2 부재 시 앱 전체 불능(폴백으로 드래그만 비활성)

## 접근 비교 (사용자가 A안 선택)

| 접근 | 판정 |
|---|---|
| **A. tkinterdnd2 (✅ 채택)** | 표준·유지보수 전환 선언, 파일+폴더 드롭, 자체 PyInstaller 훅 |
| B. windnd (WM_DROPFILES ctypes) | 패키징 간단하나 유지보수 얇음, hwnd 서브클래싱 간섭 소지 — 기각 |
| C. 직접 ctypes 구현 | WndProc 직접 관리 비용 > 라이브러리 도입 비용 — 기각 |

## 설계 (사용자 결정 + 작성자 결정)

- **의존성**: `tkinterdnd2` 핀 추가 (requirements.txt), build.ps1에 `--collect-all tkinterdnd2`
- **루트 생성**: `main()`에서 `TkinterDnD.Tk()` 사용 — 임포트 실패 시 기존 `tk.Tk()` 폴백
  (드래그만 비활성, 앱 정상 동작). 루트 생성은 main() 한 곳이므로 교체 지점 단일
- **드롭 등록**: `root.drop_target_register(DND_FILES)` + `<<Drop>>` 바인드 — 창 전체
- **드롭 데이터 파싱**: 공백 포함 경로의 `{...}` 브레이스 형식은 `root.tk.splitlist`로
  분해(표준 방식) — 파싱은 순수 함수로 분리해 TDD
- **분류 로직**: `transcriber_core.plan_drop(paths) -> DropPlan(videos, excluded)` —
  mp4(대소문자 무관)는 파일 추가 대상, 디렉터는 `collect_mp4s`로 확장, 그 외는 excluded
  (GUI가 로그로 보고). 중복·기존완성본 판정은 기존 `_add_files` 그대로 재사용
- **실패 처리**: 등록/드롭 처리 중 예외는 로그로 남기고 앱 동작 유지 (crash hook이
  미처리 예외를 app.log에 기록)
- **검증 경계**: OS 레벨 실제 드래그는 자동화 불가 — 등록·시뮬레이션(event_generate)까지
  구현+테스트하고, 실제 드래그는 사용자 수용 테스트로 마무리

## 빌더에게 남긴 것

- tkinterdnd2 핀 버전(설치 시점 최신 안정 확인)
- event_generate 시뮬레이션이 환경별로 동작하지 않으면 수동 확인으로 대체
- README 사용법에 드래그 추가 한 줄
