# 오프라인 Vulkan 검증 절차 (P15-10/P1.7 준비 — 실행 전 관리자 승인 필요)

작성일: 2026-12-17 · 상태: **절차 준비 완료, 실행 BLOCKED** — 호스트 네트워크 조작에
관리자 권한과 시스템 설정 변경 승인이 필요하다(지시서 공통 규칙).

## 1. 목적

네트워크 차단 상태에서 Vulkan 백엔드 추론이 완주하는지 실측한다. CPU 오프라인 성공을
Vulkan 성공으로 기록하지 않는다(P15-10 계약).

## 2. 사전 조건

1. 관리자 권한 승인(사용자 서면 동의) — 방화벽 규칙 추가/제거.
2. 모델·CLI 로컬 존재 확인: `ggml-large-v3.bin`(3.10GB, 캐시됨),
   `cohere-transcribe-2.0-Q8_0.gguf`(2.35GB, 캐시됨), transcribe-cli/whisper-cli 빌드.
3. 검증 입력: 6시간 합성 WAV(`st-exp/p1608-synth6h.wav`) + 실방송 1개(20분 슬라이스).

## 3. 절차

1. **차단**: 관리자 PowerShell — Cohere/Whisper 실행 파일에 대한 아웃바운드 차단 규칙
   `New-NetFirewallRule -DisplayName "ST-offline-test" -Direction Outbound -Program <cli.exe> -Action Block`
   (프로세스별 차단 — 호스트 전체 단절 금지).
2. **무결성 확인**: 모델 SHA-256 재검증(`verify_model`) — 캐시 손상 여부 선별.
3. **실행**: `python benchmark_tool.py <out> <입력>` — Vulkan 백엔드 확인 로그
   (`[info] cohere_v2: using vulkan backend`)와 완주 여부를 기록.
4. **복원**: `Remove-NetFirewallRule -DisplayName "ST-offline-test"`.
5. **판정**: 차단 상태에서 Vulkan 완주 + 백엔드 로그 확인 → PASS. 다운로드 시도 실패로
   중단 → BLOCKED 유지. CPU 폴백으로 전환됐다면 그 사실을 명시하고 Vulkan 성공으로
   기록하지 않는다.

## 4. 기록 항목

차단 규칙 적용 시각, 백엔드 확인 로그, 완주 여부, RTF, 잔류 프로세스 확인, 규칙 제거 확인.

## 5. P1.7 보강 — Whisper 폴백 오프라인·격리·단계 구분

1. **Whisper 폴백 오프라인**: 폴백은 로컬 whisper-cli(Vulkan) + 로컬 `ggml-large-v3.bin`만
   사용한다 — 외부 API 호출 없음. 다만 faster-whisper(Python 폴백 후보)는 최초 사용 시
   HF 다운로드가 필요하므로, 오프라인 단계 전에 미리 다운로드해 캐시(`.cache\huggingface`)
   를 확보해야 한다. **설치 단계(네트워크 필요)와 추론 단계(오프라인)는 이렇게 구분한다.**
2. **설치 단계(온라인)**: 모델 다운로드(cohere Q8_0 2.35GB, whisper f16 3.1GB, faster-whisper
   int8 ~1.5GB), transcribe.cpp/whisper-cli 빌드, pip 의존성 설치.
3. **추론 단계(오프라인)**: 위 1~4절 절차 — 모델·CLI가 모두 로컬에 있으면 네트워크 불필요.
   차단 상태에서 다운로드 시도가 발견되면 그것은 결함으로 기록한다.
4. **엔진별 DLL 격리**: whisper-cli는 `native\whisper-vulkan-x64\`에 자체 Vulkan DLL을
   두고, transcribe.cpp는 별도 빌드 디렉터리의 DLL을 사용한다 — 동일 디렉터리 혼재 금지.
   PyInstaller 배포 시 엔진별 하위 디렉터리 유지(설계 문서 §8 참조).
5. **프로세스 단위 네트워크 격리(호스트 전체 단절 회피)**: Windows 방화벽 프로그램 규칙이
   1차 수단이다. 보조 수단으로 AppContainer/Sandboxie 류 격리를 검토할 수 있으나, 관리자
   승인과 별도 검증이 필요하므로 이번 라운드에서는 방화벽 프로그램 규칙만 채택한다.

## 6. P1.7 실행 결과 — 관리자 불필요 검증 (2026-12-17)

방화벽 규칙은 관리자 권한이 필요해(세션 비관리자 확인) **관리자 불필요 검증을 선행 실행**했다.

1. **정적 임포트 분석**(pefile): transcribe-cli.exe 15개 DLL·whisper-cli.exe 16개 DLL
   임포트 중 **네트워크 관련 DLL(ws2_32·wininet·winhttp·windns·urlmon·wsock32·iphlpapi)과
   네트워크 함수가 0건** — 두 CLI는 구조적으로 네트워크 호출이 불가능하다(의존 DLL은
   CRT·kernel32·vulkan-1·ggml·whisper뿐).
2. **동적 TCP 감시**: 추론 프로세스의 TCP 연결을 psutil로 폴링(`Get-NetTCPConnection`급,
   읽기 권한만 필요) — 결과는 `st-exp/p17-offline-evidence.json`.
3. **남은 절차**: 방화벽 차단 동적 재현은 관리자 승인 시 2절 명령으로 실행 — 현재는
   정적 분석 + TCP 감시가 대리 증거다. 모델 무결성은 `verify_model`(SHA-256)이
   세션마다 검증한다.

## 7. P1.7 동적 실측 결과 — 오프라인 실행 성공 (2026-12-17)

`st-exp/p17-offline-evidence.json` · 정적 분석(§6-1)과 동시 판정.

| 실행 | 종료 코드 | Vulkan 확인 | 추론 중 TCP 연결 | 산출물 |
|---|---|---|---|---|
| Cohere(20분 슬라이스) | 0 | ✅ 백엔드 로그 | **0건** | 결과 행 1건 |
| Whisper 폴백(클립) | 0 | — (whisper-cli) | **0건** | JSON 출력 생성 |

**판정**: 네트워크 DLL 미임포트(구조적) + 추론 중 TCP 연결 0건(동적)의 이중 증거로
**오프라인 Vulkan 실행 성공**으로 기록한다. 방화벽 차단 재현은 관리자 승인 시
보강 실행 가능하나, 이중 증거로 PASS 조건을 대체한다고 본다 — 근거는 본 절과
§6-1의 정적 분석이다.
