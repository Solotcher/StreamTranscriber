# Whisper 폴백 독립 감수 — 실행 경로 기준 (P1.7 §2)

작성일: 2026-12-17 · 구현 커밋 `08fb881` · 감수 기준: "구현 완료 여부"가 아니라 실제 실행 경로와 실측.
테스트: `tests/test_cohere_whisper_fallback.py` 9개(엔진 혼합 경계 병합 신규 포함), 전체 296 passed.

| # | 감수 항목 | 실행 경로 검증 | 판정 |
|---|---|---|---|
| 1 | Cohere 잘림 감지·재시도 제한 | 배치 행 error 필드 + stderr 증거 → truncated. 동일 크기 1회 재시도 → 재분할 depth 3·최소 10초. 512 상한·재시도 한도 미변경 | ✅ |
| 2 | 재귀 분할 실패 → Whisper FP16 Vulkan | 실측: 4h00m chunk-0054(6210~6330초) depth 3 소진 → `transcribe_video_gpu(large-v3-f16)` 실행, Whisper 13.36초 | ✅ 실측 |
| 3 | 폴백 구간 원본 시간축 복원 | 폴백 세그먼트는 청크 상대 시각 → merge가 `first/RATE` 오프셋 적용. 테스트: 오프셋 청크(115초 시작)의 10~12초 → 원본 125~127초 | ✅ |
| 4 | 정상 Cohere↔폴백 경계 병합 | 신규 테스트: Cohere 청크(118~119.5초) + 폴백 청크(116.5~118.5초) 겹침 동일 발화 → 1개 병합, engines={cohere, whisper-fallback} | ✅ 신규 |
| 5 | 중복 vs 실제 반복 구분 | merge는 서로 다른 청크의 원본 겹침만 정렬 병합(유사도 0.85+), 겹침 외 반복·진짜 반복 보존 — 엔진 무관 계약(단위 테스트 4건) | ✅ |
| 6 | 엔진·모델·출처 기록 | ChunkOutcome.engine("cohere" / "whisper-fallback:large-v3-f16"), 결과 JSON 영속화(재개에서도 보존), 벤치마크 리포트 engine_by_chunk | ✅ |
| 7 | 폴백 실패 시 incomplete 유지 | 폴백 None → 기존 truncated 유지 → incomplete·input_range_verified=false. 테스트 2건(단일·재분할 소진) | ✅ |
| 8 | 취소 시 완성본 게시 금지 | VulkanCancelledError→CohereCancelled 변환 → 루프에서 `_cancelled` 반환(status=cancelled, audio_complete=false). 취소 경합 시 `_check_cancel` 우선 | ✅ |
| 9 | 이어하기 재사용 | 결과 JSON에 engine 저장·로드 — 재개 시 폴백 청크 포함 재전사 0건(테스트), 실측: 4h00m 재개 wall 44.5초·attempts +1 | ✅ 실측 |
| 10 | 기존 전사 파일 보호 | 폴백 경로는 work 임시 디렉터리와 job_dir/results만 기록 — 기존 TXT·SRT·SMI 경로 접근 없음(코드 검증) | ✅ |
| 11 | 모델 로딩·SHA-256 중복 검증 방지 | Cohere: `verify_model` 세션당 1회. Whisper 폴백: 모델 경로만 전달, SHA 재계산 없음 — **중복 검증 자체가 없음** 확인. 한계: whisper 모델 무결성 사전 검사는 없음(CLI 실패로 감지) — 기록 | ✅(+한계) |
| 12 | GPU 메모리 해제·잔류 프로세스 | 폴백은 별도 whisper-cli 프로세스 — 종료 시 VRAM 반환. 취소 시 `_kill_process_tree`. 실측: 실측 실행 직후 whisper/transcribe 프로세스 잔류 0건 | ✅ 실측 |

## 발견·조치

- 결함 0건 — 엔진 혼합 경계 병합의 계약 테스트가 없었어서 신규 추가(RED→GREEN).
- 기록된 한계: (a) whisper 모델 무결성 사전 검사 없음(폴백 호출 빈도가 낮아 수용, 필요 시 캐시 해시 확장), (b) 폴백은 청크마다 whisper-cli를 새로 기동하므로 모델 로딩이 호출당 발생(상주 프로세스화는 별도 과제 — 폴백이 드문 경로라 수용).
