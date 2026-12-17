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
