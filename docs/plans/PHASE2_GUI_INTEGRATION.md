# Phase 2 GUI 통합 계획 (§11 산출물)

## 전제

Phase 1 결과: Cohere Transcribe 2 Q8_0이 FLEURS 100클립에서 CER 4.68%로 기존 Whisper(5.68%)보다 낮았으나, 실제 방송 파일에서 **Nano가 512토큰 출력 상한으로 실패**했다. 큰 모델(Cohere 2)의 실방송 완주 검증이 Phase 2의 첫 관문이다. 하이브리드는 기대 미달로 기본 채택하지 않는다.

## 단계

### 1. Cohere 2 실방송 완주 검증 (선행 조건)

- 실제 방송 1시간 42분 파일(이전 A/B에서 Nano 실패, Whisper 완주)로 Cohere 2 Q8_0 전사 실측.
- 성공 시: 처리시간·출력 무결성(끝부분 도달) 기록. 실패 시: 512토큰 상한 경고 확인 후 GUI 통합 보류.

### 2. 선택형 엔진 UI (실험 옵션)

- 기존 계획(`docs/superpowers/plans/2026-12-15-cohere-selection.md`) 승인 이력을 이어받는다: 기본값 Whisper, Cohere는 명시적 선택.
- 결과는 전용 폴더 `.stream-transcriber-cohere/<stem>.cohere.txt`에 저장 — 기존 TXT·자막 보존(§10).
- 상태 표기: `완료(Cohere TXT)` / `완료(기존 Cohere TXT)` — 기존 Whisper의 무결성 `검증 OK` 표기를 재사용하지 않는다(검증기가 Cohere 출력을 아직 검증하지 않음).
- 자막 생성: Cohere 결과에서는 하지 않는다(세그먼트 시각의 자막 경계 신뢰도 미검증).

### 3. 공통 인터페이스 연결

- UI·배치 워커는 `asr_engine_interface.EngineResult`만 소비한다.
- `timestamp_type`이 "segment"인 결과로 단어 단위 자막을 만들지 않는다.

### 4. 배포 안정성 (§5.4, 승인 후)

- `native/cohere-vulkan-x64/` 분리 — whisper.cpp의 ggml DLL과 동명 파일 충돌 방지.
- 모델 설치 안내(수동 설치 + SHA-256 자동 검증, 다운로드 없음).
- 깨끗한 Windows에서 오프라인 실행 검증(RX 7600 Vulkan).
- 라이선스 고지(transcribe.cpp MIT, Cohere Apache-2.0, FLEURS CC BY 4.0).

### 5. 회귀·판단

- 전체 테스트 통과 + 기존 Whisper 경로 무손대 확인.
- 기본 모델 변경·main 병합은 별도 승인 대상으로 유지.

## 미검증 구분

- 실방송 유형별 정확도(사투리·신조어·복수 화자·노래): 사용자 음원 필요.
- 하이브리드: 기대 미달 — Phase 2 범위에서 제외, 개선 설계는 별도 과제.
