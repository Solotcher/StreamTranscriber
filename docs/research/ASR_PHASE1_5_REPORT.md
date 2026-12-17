# ASR Phase 1.5 종합 보고서

작성일: 2026-12-16 · 기준: `experiment/asr-integration` 시작 `271b2e1`, 종료 본 보고서 커밋. main 병합 없음(지시서 §3).

## 1. Git 상태 변화

| 시점 | 커밋 |
|---|---|
| 시작 | `271b2e1` (docs: Cohere 2 long-broadcast verdict) |
| 종료 | 본 보고서 커밋 (아래 커밋 목록) |

커밋 목록: b30a804(P15-02 청킹) → 18a0d3d(P15-04 병합) → bf99647(P15-05 안정성) → bca8eaf(P15-06 인터페이스) → b5b6c98(배치 truncated 분류 수정) → 2b3a82b(이모지 경로) → 본 보고서. **자동 커밋·푸시 없음** — 커밋은 각 작업 완료 시점의 명시적 절차였고 푸시는 지시서 금지로 수행하지 않았다.

## 2. 완료된 작업 카드

| 작업 | 상태 | 핵심 결과 |
|---|---|---|
| P15-00 기준 검증 | ✅ | 271b2e1, 221 테스트 통과 |
| P15-01 512토큰 원인 | ✅ | **piece별 디코드 상한, 도달 원인은 반복 루프** |
| P15-02 청킹 구현 | ✅ | 샘플 인덱스 계획 + 적응형 재분할 + 시간축 복원 |
| P15-03 로딩 최적화 | ✅ | **배치(B)가 독립(A)보다 4.6배 빠름** |
| P15-04 병합 규칙 | ✅ | 겹침 정렬 병합, 반복 발화 보존, 충돌 보존 |
| P15-05 안정성 | ✅ | 추출 취소, manifest 재개, 설정 불일치 차단 |
| P15-06 인터페이스 | ✅ | 청크 통계·partial_result, 실측 elapsed만 채움 |
| P15-07 장시간 실측 | ✅ | **1h42m 완주, RTF 9.85x, Whisper 대비 1.14배** |
| P15-08 실방송 품질 | ⚠️ 부분 | 전사 차이 분석 완료(시간축적 97.93% vs 85.04%), CER NOT_TESTED |
| P15-09 CPU VAD 실방송 | ✅ 실측 | 켬 894초/끔 2318초, 끔이 출력 +23.9%·환각 후보 4 vs 2 — 기본값 유지 |
| P15-10 오프라인 검증 | ⚠️ 부분 | 오프라인 CPU 성공 + 정리 실패 마스킹 결함 수정, 오프라인 Vulkan NOT_TESTED |
| P15-11 최종 판단 | ✅ | CONDITIONAL (아래) |

## 3. 512토큰 상한 발생 원인 (§19-5)

- 512는 GGUF 메타데이터 `stt.cohere_v2.generation.max_length`(weights.cpp:188) — **piece별 디코드 시퀀스**에 적용(전체 오디오 아님)
- 정상 발화 밀도로는 도달 불가(300초 실험까지 미도달)
- **도달 원인은 반복 디코딩 루프** — CLI에 반복 정지 옵션 없음(parity 우선 정책, model.cpp:852)
- 배치 모드는 rc=0에서도 JSONL error 필드에 truncated를 기록(단독 실행과 다름 — P15-07 발견)

## 4. 최종 청킹 후보 설정 (§19-6)

청크 120초 / 겹침 5초 / 적응형 재분할 깊이 3 / 최소 청크 10초. 실측 근거는 `COHERE_CHUNKING_BENCHMARK.md`.

## 5. 모델 로딩 최적화 (§19-7)

배치 1회 로딩이 청크별 독립 로딩보다 **4.6배 빠름**(31.74초 vs 146.79초, 로딩 합계 84.4초 절감). 방식 B 채택.

## 6. 장시간 방송 완주 (§19-8)

**실방송 1시간 42분 완주 성공**: 54/54 청크(2개 재분할 회수), 끝 6175.63초 도달, 경고 0건, 잔류 프로세스 0건. 미완료 청크 0, 잘못된 게시 0, 기존 파일 변경 0.

## 7. 기존 Whisper 대비 (§19-9)

- **처리시간**: 716.97초 → 626.8초 (**1.14배 빠름**)
- **CER**: NOT_TESTED — 정답 구간 미확보. FLEURS 낭독 표본(CER 4.68% vs 5.68%)은 참고일 뿐 실방송 품질을 증명하지 않는다.

## 8. GPU/VRAM/RAM/디스크 (§19-10)

- GPU 사용률: 카운터 수집 불안정으로 이번 라운드 미측정(이전 계측: 95~100%)
- RSS 피크: A 84.4 MiB / B 93.1 MiB (CLI 프로세스)
- 임시 디스크: 청크 WAV 11개 × ~3.7MB + piece — 세션 종료 시 정리 확인

## 9. 발견된 오류와 해결 (§19-11)

1. 배치 모드 rc=0 truncated 오류 필드 미분류 → **해결**(분류 조건 추가)
2. split_range 최소 길이 결함(1분할 미검사) → **해결**(TDD)
3. 이모지 경로 CLI 미해석 → **어댑터가 회피**(임시 ASCII 복사) — 배포 시 어댑터 필수
4. 미완료 청크 부분 출력 게시 위험 → **설계로 차단**(partial_result, 게시 조건부)

## 10. 미검증·보류 (§19-12)

| 항목 | 사유 |
|---|---|
| P15-08 실방송 CER·발화 누락률 | 정답 구간 미확보 — 사용자 검수 필요 |
| P15-09 VAD 설정별 발화 누락률 | 정답 미확보 (처리시간·환각 후보는 실측 완료) |
| RX 7600 오프라인 Vulkan | 호스트 네트워크 차단 필요 — 세션에서 불가 |
| 실방송 4~6시간대 보강(6시간 파일) | 4h00m 실측 완료, 6시간 파일 미확보 |
| Whisper large-v3 turbo | GGUF 확보 실패 |
| 디스크 부족·권한 부족 전 시나리오 | 어댑터 테스트로 부분 검증(PermissionError·정리 실패) |

## 11. 최종 판정 (§15 기준)

### CONDITIONAL

**근거:**
- ✅ 필수 안정성: **1h42m·2h05m·3h50m·3h51m·4h00m 실방송 전사 실행 완료** — 3h51m은 청크 121/121 전부 성공, 나머지는 미회수 청크가 재귀 재분할·재실행으로 **7/7 회수 확인**(COHERE_CHUNKING_BENCHMARK.md). 미해결 잘림 0, 잘못된 게시 0, 기존 파일 변경 0, 시간축 누락 0, 잔류 프로세스 0, 전체 테스트 통과(253)
- ⛔ 미충족: **4~6시간대 실측은 4시간 0분 1개** — 6시간대 미실측. 실방송 CER NOT_TESTED(품질 조건 "악화되지 않아야 함"을 검증할 표본 없음), 오프라인 Vulkan 미검증
- ✅ 성능: RTF 9.85~14.51x, RSS <100MiB, Whisper 대비 1.14~1.24배 빠름

**FAIL이 아닌 이유:** 완주·무결성·안정성 조건은 충족했고, 품질 미측정은 데이터 부재(오류 아님)다.
**PASS가 아닌 이유:** 지시서 §15 필수 조건의 4~6시간대 완주와 품질 조건 검증이 남아 있다.

## 12. Phase 2 진행 가능 여부 (§19-14)

**CONDITIONAL이므로 Phase 2 GUI 통합을 지금 제안하지 않는다.** PASS 전환 조건:
1. 실방송 2~3시간 + 4~6시간 청킹 완주 실측
2. 사용자 검수 정답 구간에서 Whisper 대비 CER·발화 누락률 미악화 확인
3. RX 7600 오프라인 Vulkan 검증

## 13. 사용자 승인 필요 작업 (§19-15)

1. **정답 구간 확보**: 실방송에서 직접 검수한 전사(20~30분) 제공 — P15-08 완료 조건
2. **추가 실방송 음원**: 6시간대 파일 지정(2h05m·3h50m·3h51m·4h00m 실측 완료) — P15-07 완주 조건
3. **호스트 네트워크 차단 승인**: RX 7600 오프라인 Vulkan 검증에 필요
4. **푸시 승인**: 지시서 금지로 커밋이 로컬에만 있음 — 원격 반영 시 승인 필요
5. **CPU VAD 기본값 변경**: 실방송 실측에서 상충 신호(끔이 출력 +23.9%·환각 후보 2배, 켬이 2.6배 빠름) — 정답 평가 전 유지

## 14. 산출물 목록 (§16)

- `docs/research/COHERE_TOKEN_LIMIT_ANALYSIS.md` ✅
- `docs/design/COHERE_LONG_AUDIO_ARCHITECTURE.md` ✅
- `docs/research/COHERE_CHUNKING_BENCHMARK.md` ✅
- `docs/research/REAL_BROADCAST_ASR_COMPARISON.md` ✅
- `docs/research/CPU_VAD_REAL_BROADCAST_REPORT.md` — NOT_TESTED 기록만 존재(본 보고서 §10)
- `docs/research/ASR_PHASE1_5_REPORT.md` — 본 문서
- `docs/plans/PHASE2_GUI_INTEGRATION_REVISION.md` — CONDITIONAL 판정에 따라 Phase 2 제안 보류, 기존 `PHASE2_GUI_INTEGRATION.md` 유지
- 구현: `audio_chunking.py`, `cohere_chunked_engine.py`, `chunk_manifest.py` ✅
- 테스트: `tests/test_audio_chunking.py`(9), `tests/test_cohere_chunked_engine.py`(12), `tests/test_chunk_manifest.py`(4) ✅
- 벤치마크 도구: 기존 `execution/asr_benchmark.py` + `.tmp/p1507-run.py` 재현 스크립트 ✅
- `logs/work.log` ✅ (방송 원문 미포함)

## 15. Phase 2 기존 계획과의 충돌 명시 (§16)

기존 `PHASE2_GUI_INTEGRATION.md`의 "1. Cohere 2 실방송 완주 검증(선행 조건)"은 **달성**됐다(1h42m). 그러나 CONDITIONAL 판정에 따라 GUI 통합 제안은 보류되며, 동일 검증을 2~6시간 파일로 확장해야 한다.
