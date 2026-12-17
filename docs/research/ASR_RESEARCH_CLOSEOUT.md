# ASR 신규 모델 연구 종료 보고 (Closeout)

작성일: 2026-12-17 · 판정 근거: 실방송 정답 15구간(사람 검수 확정) 기반 평가에서
**기존 Whisper large-v3가 최우수**(FP16 22.4% / Q5_0 22.9% vs Cohere 209%) — 신규 ASR
모델 통합 연구를 종료하고 기존 Whisper 기반 프로그램을 안정 버전으로 유지한다.

## 1. 연구 종료 상태

- Phase 1.8·Phase 2 신규 모델 통합: **중단** (GUI 구현은 애초 미착수).
- 실험 프로세스: 종료 확인(검수 앱·CLI 잔류 0건).
- 최종 Git: `experiment/asr-integration` `f13b485` 푸시 완료 — **브랜치 보존, main 미병합**.
- 기본 엔진: 기존 Whisper(Q5_0 기본 / FP16 고품질) 유지 확정.

## 2. 기존 Whisper에도 활용 가능한 기술·코드 목록

| 자산 | 활용 방식 |
|---|---|
| `audio_chunking.py`(청킹 계획·적응 재분할) | whisper long-form 한계 대비 장시간 분할 전사에 그대로 적용 가능 |
| `chunk_manifest.py`(job key·원자 저장·SHA 검증 재개) | 엔진 독립 — Whisper 장시간 작업 재개에 이식 |
| `merge_chunk_segments`(엄격 병합·구조 오류 차단) | 엔진 무관 — 어떤 청킹 전사에도 게시 게이트로 재사용 |
| `_covers_full_range`(갭 검출) | 무결성 검증 공용 |
| `transcribe_chunk_wav_whisper_fallback` | Whisper 호출 래퍼 — Whisper 경로의 단계별 실패 복구로 전용 가능 |
| `_run_taskkill`/`_kill_process_tree` 견고화 | whisper-cli 감시 경로 이식(종료 실패 마스킹 방지) |
| 취소 전파 계약(`_check_cancel`→CohereCancelled 패턴) | 전 경로 통일 취소 |
| `groundtruth_tool.py`(정답 검수·CER/WER·초벌 투표·확정 계약) | 모델 무관 — 향후 신모델 평가에 그대로 재사용 |
| `review_tool.py`(검수 앱: 재생·초벌 수정·확정) | 모델 무관 |
| `benchmark_tool.py`(장시간 벤치마크·익명 집계) | 모델 교체만으로 재사용 |
| 오프라인 검증 방법론(정적 임포트 분석+TCP 감시) | 배포 보안 검증 절차로 재사용 |
| 배치 스텁·스폰 카운트 테스트 인프라 | 엔진 테스트 패턴 재사용 |
| 대량 안정성 방법론(누수·고아·강제종료 재개 검증) | 정기 안정성 점검 절차로 재사용 |

## 3. 삭제 내역 (§3 승인 범위)

| 대상 | 용량 | 재획득 |
|---|---|---|
| Cohere Transcribe 2 (FP16/BF16/Q8_0/nano-F16/nano-Q8_0) 5모델 | 11.64GB | HF handy-computer 재다운로드 가능(SHA-256 문서화) |
| Qwen3-ASR 0.6B/1.7B | 2.82GB | HF 재다운로드 가능 |
| transcribe.cpp 빌드 산출물(build/) | 0.48GB | 소스(fcdf11c)에서 재빌드 가능 |
| 6h 합성 WAV + 실측용 source.wav 5개 + VAD 슬라이스 | 2.72GB | 생성·추출 스크립트 보존으로 재생성 가능 |
| 1h42m 방송 WAV 사본(shared.wav) | 0.19GB | H: 원본에서 재추출 가능 |
| .tmp 중복 q5_0·turbo 모델·torch/vulkan 빌드물·diag WAV | 2.1GB | 캐시본 존재 또는 재다운로드 가능 |
| TEMP st-* 고아 청크 WAV·빈 디렉터리 14개 | 1.25GB | 불필요(세션 임시) |
| __pycache__ 295개 | 0.09GB | 실행 시 재생성 |
| **합계** | **약 21.3GB** | |

## 4. 보존 확인 (20/20 PASS — .tmp/p17-verify.py)

- Whisper large-v3 Q5_0(1.08GB)·FP16(3.10GB)·silero VAD — 캐시 보존 ✅
- faster-whisper large-v3(HF blobs 4.29GB)·small — CPU 폴백 보존 ✅ (small ggml은
  원래 미다운로드 상태였음 — 삭제 이력 없음, 앱이 필요 시 자동 다운로드)
- whisper-cli Vulkan 바이너리 + **Vulkan 모델 로딩·추론 실측 rc=0** ✅
- StreamTranscriber: 전체 테스트 301 passed ✅
- 정답 15건·worksheet·클립 15개·quality-report.json ✅ (로컬 전용 — GitHub 미업로드)
- 4h00m/6h57m 벤치마크·오프라인 증거·대량 안정성 결과·work.log ✅
- 잔류 CLI 프로세스 0건 ✅

## 5. 불확실 — 삭제하지 않고 보고

- `.tmp\llamacpp\`(llama.cpp Vulkan 바이너리·zip, 약 80MB): 이 프로젝트 .tmp에 있으나
  용도 불명확(다른 실험 가능성) — 보존 후 사용자 확인 요망.
- `.tmp\spike\vulkan-bin\ggml-vulkan.dll`(55MB): 동일 사유 보존.
- `pip 캐시`(공유): 다른 프로젝트 공용 — 삭제하지 않음.

## 6. 향후 신규 모델 출시 시 재개 절차

1. `groundtruth_tool.py samples` → 새 방송 표본 추출(또는 기존 15표본 재사용).
2. 후보 모델을 클립 15개에 교차 전사(benchmark_tool.py 또는 review 패키지 스크립트).
3. `review_tool.py`로 사람 검수 → `score`로 CER·WER·누락·환각 산출.
4. 채택 기준: 기존 Whisper large-v3(FP16 22.4%) 대비 CER·누락·환각 비열화.
5. 통과 시 Phase 2 설계 문서(PHASE2_GUI_INTEGRATION_REVISION.md)의 모드에 추가.
6. 모델 출처·리비전·SHA-256을 COHERE_MODEL_SPEC 방식으로 문서화 후 통합.
