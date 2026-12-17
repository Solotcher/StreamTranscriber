# Cohere 재개·배치·원자 게시 설계 (P16-06/P16-04 구현 기록)

작성일: 2026-12-17 · 구현 커밋 `1f3a4bb`(재개)·`9282e89`(배치). 테스트: `tests/test_cohere_chunked_engine.py`, `tests/test_cohere_chunked_batch.py`.

## 1. 실행 구조

```
transcribe_chunked(wav, model, cli, job_dir=?)
 ├─ plan_file → 청크 계획(120초/겹침 5초)
 ├─ verify_model (세션당 1회, SHA-256 청크 해시)
 ├─ job_dir 지정 시: identity.json + manifest.json + results/*.json
 ├─ 미완료 청크 WAV 기록 → --batch <절대경로 목록> --batch-jsonl 1회 실행
 ├─ _parse_batch_strict: 헤더 1개 강제, 행↔청크 엄격 매핑,
 │   rc=0이어도 개별 error 필드는 실패, 누락·중복 행 → 개별 재시도
 ├─ 잘림(truncated) 청크 → 동일 크기 1회 재시도 → 재분할 재귀(최소 10초, depth 3)
 │   자식 세그먼트는 부모 시작 기준 (a-first)/RATE 오프셋(P16-01)
 └─ merge_chunk_segments → 구조 오류 시 게시 비움 + raw_segments 보존(P16-02)
```

## 2. 재개 계약 (P16-04)

- job key = SHA-256(입력·모델·CLI 해시 + 전체 청킹 설정). 설정이 다르면 별도 작업.
- 청크 결과는 results/<chunk_id>.json에 원자 저장(fsync→replace)하고 manifest에 SHA-256을 기록.
- 재호출 시 해시 검증을 통과한 완료 청크는 재전사 0건; 손상 파일은 해당 청크만 pending 복귀.
- 취소(이벤트·KeyboardInterrupt) 즉시에도 manifest를 저장해 재개 가능.

## 3. 배치 매핑 계약 (P16-06)

- 목록 파일의 각 행은 절대 경로(Windows CLI 실측: 상대명 미해석).
- 성공 판정은 rc가 아니라 행별 error 부재 + 시각 구조 검증(1ms 허용)으로 한다.
- 무음 행(text="")은 segments 부재·빈 배열 모두 정상.
- 배치 헤더가 0개 또는 2개면 전체 구조 손상 → 모든 pending을 error로 기록(재개가 재시도).
- 배치 timeout은 총 오디오 길이 × 12초(상한 7200초) — 청크당 timeout이 아니다.

## 4. 원자 게시

- 구조 오류(유한성·범위·역행)가 하나라도 있으면 status=incomplete, segments=(), raw_segments 보존.
- audio_complete = status ok AND 구조 오류 0. GUI는 이 값만 게시 게이트로 사용한다.
