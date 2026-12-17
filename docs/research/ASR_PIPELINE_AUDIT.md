# ASR 파이프라인 감사 — 문서·코드 불일치 (P16-00)

검증 시각: 2026-12-17 · HEAD: `30e6e3a` (기준 일치) · merge-base(main): `87b49b9` · main: PR #1만 병합 확인
테스트 재실행: `python -m pytest -q` → **254 passed, 2 skipped** (Phase 1.5 보고서의 253은 재귀 테스트 추가 전 값 — 현재 값 기준으로 갱신)

## 문서·코드 불일치 표 (지시서 P0 주장의 코드 검증)

| # | 지시서 주장 | 코드 검증 | 판정 |
|---|---|---|---|
| P16-01 | `child_segments.extend(sub.segments)`가 자식 상대 시간을 부모 기준으로 환산하지 않음 | `cohere_chunked_engine.py:198` — 오프셋 없이 extend. 최상위에서 `offset = first/RATE`를 한 번만 적용하므로 **재분할 자식의 후반부 세그먼트 시간이 잘못됨** | ✅ 결함 확인 (P0) |
| P16-02 | `transcribe_chunked()`가 `sorted(final_segments)`를 직접 반환, `merge_chunk_segments()` 미호출 | `cohere_chunked_engine.py:133/146` — extend 후 sorted 직접 반환. `merge_chunk_segments`(229행)은 **제품 경로에서 호출되지 않는 죽은 코드** | ✅ 결함 확인 (P0) |
| P16-03 | `audio_complete`가 status==ok만 확인, `input_range_verified` 동일 조건 | `asr_engine_interface.from_chunked_result` — `input_range_verified=result.status == "ok"` 단일 조건. read_chunk 프레임 수 검증 없음 | ✅ 결함 확인 (P0) |
| P16-04 | `chunk_manifest.py`가 `transcribe_chunked`에서 사용되지 않음 | `cohere_chunked_engine.py`에 chunk_manifest 임포트/호출 없음 — 저장 구조만 존재 | ✅ 결함 확인 (P0) |
| P16-05 | "비정상 종료" 문자열만으로 nonzero exit를 truncated 처리 | `transcribe_chunk_wav` — message에 "비정상 종료" 또는 "output truncated" 포함 시 truncated. 일반 rc=1·OOM·DLL 오류도 재분할 대상이 될 위험 | ✅ 결함 확인 (P1) |
| P16-06 | 제품 `transcribe_chunked`는 청크마다 단일 파일 CLI 호출 (배치 미사용) | 루프에서 `_transcribe_range_with_retry` → 어댑터 단일 파일 경로. 배치 runner 없음 | ✅ 결함 확인 (P1) |
| P16-07 | `extract_audio_to_wav(video,wav)`에 cancel_event 미전달 | `cohere_cpp_engine.py` transcribe_video_cohere 내부 호출 — cancel_event 인자 없음 | ✅ 결함 확인 (P1) |

## 기존 결과 보존 해시 기준

- Phase 1.5 실측 원본: `C:\Users\User\st-exp\{p1507-ext-224053,p1507-recovery,p1509-vad,p1508-diff}\*.json`
- 실방송 원본: 사용자 H: 드라이브 (읽기 전용 접근, 변경 없음)
- 기존 전사 산출물: 앱 계약상 무손대 (이번 작업에서도 게시 경로 없음)

## 로컬 실험 스크립트와 제품 API 분리

- `.tmp/p1507-run.py` 등: 실험용 직접 호출 (제품 경로 아님)
- 제품 경로: `cohere_chunked_engine.transcribe_chunked` — 이번 카드에서 이 경로만 기준으로 삼는다

## 수정 증거 (P16-01~07 완료 후 추가, 2026-12-17)

| # | 수정 커밋 | 재현/회귀 테스트 |
|---|---|---|
| P16-01 | `367cc39` | `test_recursive_children_times_offset_to_parent_range` — 부모 기준 10~12초/70~72초 단언 |
| P16-02 | `87a5701` | `test_transcribe_chunked_dedups_boundary_overlap_in_product_path` + 구조 오류 게시 차단 테스트 |
| P16-03 | `1ecfe93` + `9282e89` | 무결성 필드 테스트 + `_covers_full_range` 갭 검출(`test_cancel_preserves_planned_and_attempted_counts`가 갭을 잡는다) |
| P16-04 | `1f3a4bb` | 재개 0건 재전사(`calls2 == [("batch", ["chunk-0001.wav"])]`), 손상 청크만 재처리, 즉시 취소 manifest 저장 |
| P16-05 | `1b013b8` | `CohereEngineError.kind` 단위 테스트, 일반 오류 재분할 금지(`test_generic_error_not_resplit` — spawn 1회 단언) |
| P16-06 | `9282e89` | 모델 로딩 1회(spawn 1회), 행 누락 개별 재시도, 배치 구조 손상 전체 error, 실패 청크만 재시도 배치 |
| P16-07 | `476bf5b` | 추출기 cancel_event 전달 단언, taskkill 실패 마스킹 제거(caplog 경고), rc≠0·128 경고 구분 |

P16-06 과정에서 추가 발견·수정한 결함: ① `_covers_full_range` 중간 갭 미검출(성공 범위 [0,120]∪[230,300]을 True로 통과) ② `truncated_count` 미갱신(항상 0) ③ `import subprocess`·`_kill_process_tree` 누락(타임아웃·KeyboardInterrupt 경로 NameError) ④ 배치 타임아웃이 총 오디오에 비례하지 않음 ⑤ 무음 행 `segments=[]` 거부(단일 경로 계약과 불일치) ⑥ 드랍된 테스트 15개 복원.
