# 한국어 정확도 보고서 (§4 상세)

## 실험 설계

- 음원: Google FLEURS `ko_kr/validation` 100클립(CC BY 4.0), 16kHz 모노 PCM s16, 총 1240.62초. 원본 float32 WAV를 자르거나 리샘플링하지 않고 정수화만 수행. 이전 8클립 실험(`ASR_BENCHMARK_REPORT.md`)과 별도 표본.
- 실행: `execution/asr_benchmark.py --require-vulkan` — 종료 0 + Vulkan0 로그 + 비어 있지 않은 출력 검증. 8모델×100클립=800회 + Qwen 2모델×100클립=200회.
- 채점: NFC 정규화·대소문자 통일 후 문자·숫자만 남기고 편집거리(치환 S/삭제 D/삽입 I) 합산을 정답 4684자로 나눈 마이크로 CER. Whisper는 세그먼트 JSON, Cohere/Qwen은 `-o` 텍스트 파일 사용.
- 정답: FLEURS `raw_transcription`(직접 검수된 공개 정답). Whisper 출력을 정답으로 쓰지 않았다.

## 결과 (10모델)

| 모델 | S / D / I | CER | 완전 일치 |
|---|---|---:|---:|
| Cohere Transcribe 2 Q8_0 | 66 / 147 / 6 | 4.68% | 63 |
| Cohere Transcribe 2 F16 | 66 / 147 / 6 | 4.68% | 63 |
| Cohere Transcribe 2 BF16 | 66 / 147 / 6 | 4.68% | 63 |
| Qwen3-ASR 1.7B Q8_0 | 95 / 151 / 13 | 5.53% | 56 |
| Whisper Large-v3 Q5_0 (기존 앱) | 99 / 162 / 5 | 5.68% | 53 |
| Whisper Large-v3 F16 (기존 앱) | 100 / 162 / 5 | 5.70% | 52 |
| Cohere Nano Q8_0 | 107 / 154 / 12 | 5.83% | 48 |
| Cohere Nano F16 | 107 / 154 / 12 | 5.83% | 48 |
| transcribe.cpp Whisper Q5_0 | 105 / 165 / 6 | 5.89% | 52 |
| Qwen3-ASR 0.6B Q8_0 | 129 / 154 / 8 | 6.21% | 44 |

## 관찰

- FP16/BF16이 Q8_0과 CER이 완전히 동일 — 이 표본 범위에서는 양자화가 한국어 정확도에 영향을 주지 않았다. VRAM 절감 목적의 Q8_0 선택이 정확도 손실 없이 가능하다는 근거.
- Qwen 1.7B는 기존 Whisper보다 CER이 낮지만 타임스탬프가 없어 자막 파이프라인에 직접 사용 불가.
- 이전 8클립 실험(Whisper 우위)과 결론이 뒤집혔다 — 표본 12.5배 확대로 순위가 바뀐 것이며, 작은 표본의 순위를 일반화하면 안 된다는 교훈.

## 미검증

- Whisper large-v3 turbo: GGUF 확보 실패.
- 실제 방송 유형별(사투리·신조어·복수 화자·노래·2~6시간): 사용자 허가 음원 필요 — 미검증.
- 단어 경계 오차: FLEURS 정답에 단어 시각이 없어 미측정.
- VRAM/RAM: 별도 표본 계측(`ASR_BENCHMARK_REPORT.md` 참조), 본 실험 미측정.
