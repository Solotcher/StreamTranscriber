# 방송 스크립트 변환기 (Stream Transcriber) 설계 문서

- 날짜: 2026-11-05
- 작성: GLM-5.3-Flash (Sisyphus 오케스트레이터) — 사용자와 브레인스토밍으로 확정
- 상태: 설계 확정 (구현 전)

## 1. 의도와 배경 (Why)

`Stream Recorder2`가 녹화한 방송 영상(`output/<스트리머>/<타임스탬프>_<제목>.mp4`)을
한글 대화 스크립트 TXT로 바꾸는 작업은 지금까지 opencode 세션에서 수동으로 수행했다
(빵이 2건, 제티제티 3건 — Stream Recorder2/work_log.md 참조). 이 방식의 문제:

- 변환 작업이 opencode 세션의 자식 프로세스로 묶여 세션 재시작 시 강제 종료됨
  (2026-11-04 00:28 사건 — 74% 지점에서 사망, WMI 분리 기동으로 임시 복구한 이력 있음)
- 사용자가 매번 AI 에이전트에게 부탁해야 한다

따라서 **사용자가 더블클릭 한 번으로 직접 돌릴 수 있는 독립 EXE 프로젝트**를 만든다.

## 2. 목표 (Goals)

1. Windows에서 EXE 더블클릭 → GUI 창 (A안 "심플 큐형" — 2026-11-05 목업 승인)
2. MP4 다중 파일 선택 / 폴더 선택 → 큐 등록 → 순차 전사 → 영상과 같은 폴더에 `{같은이름}.txt` 저장
3. 파일별 실시간 진행률(%) + 남은 시간 표시
4. 파일 1개 완료 시마다 자동 무결성 검증 → 목록에 "검증 OK / FAIL" 표시
5. 취소 버튼(안전 중단) + 변환 중 창 닫기 시 확인 대화상자
6. 전사 품질이 기존 검증 파이프라인과 동일해야 함 (엔진 임의 변경 금지)
7. **성공 판정: 사용자가 나(AI) 없이 exe 실행 → 파일 추가 → 변환 → txt 수령까지 혼자 완수**

## 3. 비목표 (Non-goals, v1에서 만들지 않는 것)

- GPU 가속 (대상 머신 CPU-only: Ryzen 5 5600X, nvidia-smi 부재)
- 전사 결과 편집/뷰어 기능
- 스트림 다운로드 기능 (녹화는 기존 Stream Recorder2가 담당)
- 드래그앤드롭 (tkinterdnd2 추가 의존성 → 빌드 리스크로 v1 제외)
- 다국어 UI, 음성 언어 변경 옵션 (UI 한국어 고정, 음성 언어 ko 고정)
- 예약 녹화/폴더 감시 기능

## 4. 반목표 (Anti-goals — 이러면 기술적으로 동작해도 실패)

- 기존 파이프라인과 전사 품질이 달라지는 것 (파라미터 임의 변경 금지)
- 장시간 영상(6시간 실측 이력 있음)에서 멈춤·크래시·메모리 누수
- 한글/가타카나 혼용 경로에서 인코딩 오류 (코드포인트 불일치 사건 재발)
- **완성되지 않은 파일이 `.txt`로 존재하는 것** — `.txt.part` → rename 원자적 계약 유지 필수

## 5. 사용자가 결정한 것

| 항목 | 결정 |
|---|---|
| 실행 형태 | 독립 EXE (더블클릭, Python 설치 불요) |
| UI 방식 | GUI (파일/폴더 선택 다이얼로그) |
| 레이아웃 | A안 심플 큐형: [파일 추가][폴더 추가] + 모델 드롭다운 + 파일 목록(진행률) + [변환 시작] + 로그 영역 |
| 검증 | 파일 완료 시마다 자동 검증 표시 |
| 위치 | `C:\Users\User\Documents\Study_n_Work` 아래 새 프로젝트 폴더 |

## 6. 작성자 결정 (작성자 판단 — 검토자가 타당성 확인)

- **기술 스택**: Python 3.12 + tkinter(표준 라이브러리) + PyInstaller(`--onefile --windowed`)
- **엔진**: 기존 `Stream Recorder2/execution/transcribe_videos.py`의 검증된 설정을 그대로 이식
  - faster-whisper 1.2.1 + **av==15.1.0 고정** (PyAV 16+와 비호환 — 검증 노트 존재)
  - large-v3 / language=ko / compute_type=int8 / device=cpu / beam_size=5
  - vad_filter=True, condition_on_previous_text=False (롱스트림 반복 루프 방지)
  - cpu_threads=os.cpu_count()
- **모델 드롭다운**: `large-v3(고품질, 기본)` / `small(빠름)` 2개만
- **출력 형식**: 기존과 동일 — 헤더(원본명/모델/언어) + `[HH:MM:SS] 대화` 줄 + 푸터(세그먼트 수/소요 시간)
- **스킵 로직**: 완성본 `.txt` 존재 시 스킵, 목록 상태 "완료(기존)" 표시
- **취소 동작**: 세그먼트 경계에서 취소 플래그 확인 → `.part` 파일 유지(미완료), 상태 "취소됨"
- **종료 확인**: 변환 진행 중 창 닫기 → messagebox 확인
- **프로젝트명**: 폴더 `Stream Transcriber`, 창 제목 "방송 스크립트 변환기",
  exe명 `StreamTranscriber.exe` (한글 exe명은 빌드 스크립트 인코딩 리스크 회피)
- **모델 캐시**: HuggingFace 캐시(`~/.cache/huggingface`) 재사용 — 이 머신엔 large-v3 이미 캐시됨(약 3GB).
  캐시 없는 PC 첫 실행 시 다운로드 진행 상황을 UI 상태로 표시
- **진행률 계산**: faster-whisper 세그먼트 `end / info.duration` 기반 + 처리율 외삽 ETA (기존 진행줄 로직 재사용).
  원본 길이는 `info.duration`을 그대로 사용 — 별도 ffprobe 호출 불요
- **미완료 파일 재실행**: 취소/중단으로 `.part`만 남은 파일은 다음 실행 시 **처음부터 재전사**한다
  (이어하기 없음 — faster-whisper 세그먼트 스트림 특성상 재개는 엔진 변경을 수반해 품질 동일성 위배.
  2026-11-05 빌더 체크 + 사용자 확정). UI는 재전사임을 명시한다
- **FAIL 파일 재변환**: 검증 FAIL 파일은 "변환 시작" 클릭 시 **자동으로 덮어쓰기 재변환**한다 (사용자 확정).
  "완료(기존)" 상태의 정상 파일은 스킵 유지. 모델 교체 후 재변환 경로도 동일하게 해결된다
- **절전 방지**: 변환 실행 중 `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`로
  시스템 절전만 임시 방지(디스플레이는 끄게 둠), 종료·취소·완료 시 즉시 해제. 시스템 전원 설정은 변경하지 않음
- **빌드 인터프리터**: build.ps1은 검증된 venv의 베이스인 uv 관리형 CPython 3.12
  (`C:\Users\User\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe`)를 명시 사용 —
  검증된 조합(faster-whisper 1.2.1 + av 15.1.0)과 동일 Python 계열에서 재현
- **모델 캐시 현황**: 이 머신에 large-v3와 small **모두** 캐시됨 → 첫 실행 다운로드 경로는 구현하되 사실상 미동작(리스크 낮음)

## 7. 자동 검증 항목 (파일 1개 완료 시마다)

기존 `.tmp/verify_jetti_outputs.py`의 검증을 인메모리로 이식:

1. `.txt` 존재 + `.part` 잔존 없음
2. UTF-8 strict 디코딩
3. 헤더 원본명 일치
4. 푸터 세그먼트 수 = 실제 세그먼트 수
5. 타임스탬프 오름차순 + 시작 `[00:00:xx]`
6. 종료 커버리지: 마지막 타임스탬프 ≥ `info.duration − 5분`
7. 최대 묵음 갭 ≤ 10분

→ 전부 통과 시 목록에 "검증 OK", 하나라도 실패 시 "검증 FAIL(사유)" 표시.
검증 실패는 전사 자체를 지우지 않고 표시만 하며, **해당 파일은 다음 "변환 시작"에서 자동으로
덮어쓰기 재변환된다** (§6 FAIL 파일 재변환 참조).

## 8. 제안 구조 (빌더가 조정 가능)

```
Stream Transcriber/
├── transcriber_core.py   # 순수 로직(포맷/검증/스킵판정) + faster-whisper 래퍼(진행 콜백·취소 이벤트)
├── gui_app.py            # tkinter UI — 워커 스레드 + queue→after() 폴링으로 UI 갱신 (tkinter 스레드 안전 규칙)
├── tests/                # pytest — 포맷터·검증기·스킵판정·부분파일 계약 (핵심 로직 90% 목표)
├── build.ps1             # venv 생성 → requirements 설치 → PyInstaller 빌드 → dist/StreamTranscriber.exe
├── requirements.txt      # faster-whisper==1.2.1, av==15.1.0 (+ dev: pytest, pyinstaller)
├── README.md             # 사용법/빌드법 (한글)
└── docs/superpowers/specs/이 문서
```

## 9. 제약 (Constraints)

- Windows 10/11 전용 (사용자 환경 단일)
- CPU-only 전사: 6시간 영상 약 2.5시간 소요 전제 — UI에 이를 정직히 표시(ETA)
- 한글 경로/가타카나 경로 완전 지원 (pathlib 기반, UTF-8 명시)
- PyInstaller + ctranslate2/av/faster_whisper 조합의 hidden import/훅 문제는 빌드 스크립트에서 해결할 것
- 저장소: git 초기화, `.gitignore`에 `build/`, `dist/`, `__pycache__/`, `.superpowers/` 포함

## 10. 완료 판정 (Definition of Done)

1. `pytest` 전부 통과 (핵심 로직 커버리지 90% 목표)
2. 짧은 mp4(17초 샘플 등)로 GUI 수동 E2E: 추가 → 변환 → txt 생성 → "검증 OK" 표시
3. 빌드된 `dist/StreamTranscriber.exe`가 venv 없이 실행되어 동일 동작
4. 사용자가 직접 exe를 실행해 사용 완료 (최종 수용 테스트)

## 11. 빌더에게 남긴 것

- PyInstaller 빌드 스크립트의 정확한 훅/옵션 조합
- tkinter 위젯 배치의 세부 다듬기 (레이아웃은 A안 목업 준수)
- 테스트 파일 구성 세부
- 에러 메시지 문구 (한글, 사용자 친화적)
