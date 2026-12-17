# 실방송 품질 검증 보고 (P1.7 §4)

작성일: 2026-12-17 · **품질 판정: NOT_TESTED** — 사람이 확인한 정답이 없다.
아래는 정답을 받기 위한 검수 패키지가 완성되었음을 기록한다.

## 1. 검수 패키지 (2h05m 실방송, `st-exp\review-package-2h05m\`)

| 구성물 | 내용 |
|---|---|
| `clips\seg-*.wav` 15개 | 표본별 원본 음성 클립(원본 방송 기준 시작·종료 시각 포함) |
| `worksheet.csv` | 검수 워크시트 — id·시작·종료·클래스·재생 명령·**빈 정답 열(text)**·고유명사 열 |
| `model-comparison.json` | **별도 파일**(편향 방지) — Cohere 2 Q8_0 / Whisper Q5_0 / Whisper FP16 클립별 결과, 모델별 불일치, 누락·환각 의심 |

편향 방지 원칙: 정답 작성 시 **원본 음성 클립을 먼저** 청취하고, 모델 비교 파일은
정답 작성 후 대조용으로만 연다. 기존 Whisper 결과도 정답으로 사용하지 않는다.

## 2. 클립별 3모델 비교 실측 요약

- 15/15 표본에서 **세 모델의 출력이 서로 상이**(models_disagree 15/15) — 정답 검수의
  판별 가치를 확인한다.
- 누락 의심 0건, 환각 의심 2건(Cohere 기준 무음 클래스 구간), Whisper 오류 0건.
- 표본 구성: recovery 4 · representative 4 · boundary 4 · silence 2 · dense 1.

## 3. 정답 확보 후 산출 지표 (도구 구현 완료)

CER · WER(micro) · 발화 누락률 · 환각 발생률(무음 표본 대비) · 반복 오류율 ·
고유명사 정확도(정답의 proper_nouns 표기 기반 — 임의 개체명 추정 없음) ·
청크 경계 발화 보존율(boundary 클래스 보존 비율) · 타임스탬프 시작·종료 오차.

사용 절차: `worksheet.csv`의 text(및 필요 시 proper_nouns) 열 기입 →
`python groundtruth_tool.py score worksheet.csv <chunked-result.json> quality-report.json`.

## 4. 현재 판정

CER·WER 등 모든 품질 지표는 **NOT_TESTED**. 문자 수·타임스탬프 점유율을 정확도로
해석하지 않는다. 정답 15구간 확보 시 본 문서를 갱신한다.
