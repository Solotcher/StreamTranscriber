# 실방송 품질 검증 상태 (P16-09)

작성일: 2026-12-17 · **판정: CER NOT_TESTED** — 사람이 확인한 정답 구간이 없다.

## 1. 현재 상태

| 항목 | 상태 |
|---|---|
| 정답 20~30분 확보 | ❌ 미확보(BLOCKED — 사용자 기입 필요) |
| 마이크로/구간별 CER, S/D/I | 미산출(도구 준비 완료) |
| 발화 누락·환각·반복 | 미산출 |
| 문자 수·세그먼트 수·타임스탬프 점유율(97.93%) | 정확도·회수율 근거로 **사용 금지** |
| FLEURS 100클립(Cohere 4.68% vs Whisper 5.68%) | 낭독 표본 — 실방송 일반화 금지(참고만) |
| CPU large-v3 int8 VAD on/off 재검증 | 미착수(small int8 이전 실측과 구분) |

## 2. 검수 절차(사용자 작업)

1. 실방송 전사 결과 파일 확보: `python .tmp/p1608-run.py st-exp/p1608-batch-20261217` 산출물 또는 동일 실행.
2. 표본 추출: `python groundtruth_tool.py samples <chunked-result.json> groundtruth-samples.json` — 무음·청크 경계·재분할 복구·짧은 발화·고밀도·대표 6층화, 시드 고정.
3. 각 구간 청취 후 `text` 필드에 정답 기입(ASR 출력 복사 금지) → `groundtruth-answers.json`.
4. 채점: `python groundtruth_tool.py score groundtruth-answers.json <chunked-result.json> quality-report.json`.
5. 층화 기준·미채택 표본 수는 도구 출력에 기록된다 — 표본 부족 시 판정은 CONDITIONAL로 유지.

## 3. 채택 기준(결과 보기 전 고정 — 지시서 §P16-09)

기존 Whisper 대비 ① CER 비열화 ② 중요 발화 누락·환각 비열화 ③ 시간축 구조 오류 0 ④ 기존 파일 손실 0. 허용 마진은 표본 확보 후 통계와 함께 별도 승인 안건으로 제출한다.
