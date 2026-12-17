# Cohere 512토큰 출력 제한 원인 분석 (P15-01)

기준 소스: transcribe.cpp `fcdf11ce393741db1bf7a84c9d3b6d74c6684866` (기존 빌드 유지, 재빌드 없음)

## 1. 소스코드 수준 확인

### 512의 정의 위치

512는 소스코드에 상수로 박혀 있지 않다. GGUF 메타데이터에서 읽힌다:

- `src/arch/cohere_v2/weights.cpp:188` — `stt.cohere_v2.generation.max_length` 키를 u32로 읽어 `hp.gen_max_length`에 저장 (주석: "generation_config.max_length, prompt included")
- `src/arch/cohere_v2/model.cpp:577` — `rc.cap = hp.gen_max_length;` (세션 `n_ctx`가 더 작으면 낮추기만 한다 — "lowered, never raised")
- `src/arch/cohere_v2/model.cpp:575-582` — 시퀀스 상한은 프롬프트(6토큰)를 포함한 전체 디코드 시퀀스에 적용

### 적용 범위

**개별 디코딩 시퀀스(=piece) 단위**다. 전체 오디오가 아니다:

- `model.cpp:386-389`: "The decoder context (generation max_length, prompt included; lowered, never raised, by the session n_ctx) bounds each piece's transcript; reaching it is reported as OUTPUT_TRUNCATED."
- 내부 오디오 청킹: `long form: N samples -> M piece(s)` 로그에서 확인 — 에너지 분할 청커가 30~35초 단위로 piece를 만들고 각 piece가 독립 디코드된다.
- 오디오 길이 자체는 무제한(`caps.max_audio_ms = 0`).

### 종료 코드와 경고

- 종료 코드: `TRANSCRIBE_ERR_OUTPUT_TRUNCATED = 18` (`include/transcribe.h:296`) — CLI에서는 rc=1로 노출
- 경고: `[warn] cohere_v2: output truncated at the 512-token sequence cap before end-of-text; transcript may be incomplete`
- 부분 출력: result-bearing — 잘린 transcript가 `text`/`segments`로 읽힌다(실측: 191세그먼트 반환)

### CLI 옵션

- 상한 변경 옵션 없음: `--n-ctx`는 낮추기만 가능(높이기 불가), 512 이상 확장 불가
- 반복 정지 옵션 없음: `model.cpp:852-854` — "No repetition stop (transcribe::stop_on_repetition): the reference generate() has none, and parity comes first; a looping transcript runs to the cap and is reported as truncated."

### 배치 재사용

가능 — 모델은 배치 실행에서 한 번 로드되고 여러 파일이 재사용된다(Phase 1 실측: 100클립×8모델 배치에서 파일당 로드 비용 없음). 청킹에 활용 가능.

### 상한 임의 증가의 영향

512를 소스에서 올리는 방식은 채택하지 않았다(지시서 요구). 근거:
- 512는 업스트림 `generation_config.max_length`로, 모델 학습 시 max_length이며 KV 캐시 크기(`KvCache::init`의 `n_ctx`)도 이 값에 연동된다.
- 디코더 구조상 캐시를 키우는 것은 재빌드+정합성 재검증이 필요하고, 근본 원인(반복 루프)을 해결하지 못한다.

## 2. 실측

### 밀도 높은 합성 음원(한국어 TTS 연결) — 상한 미도달

| 길이 | 종료 코드 | truncated 경고 | 출력 문자 수 |
|---|---|---|---|
| 15초 | 0 | 없음 | 95 |
| 30초 | 0 | 없음 | 192 |
| 60초 | 0 | 없음 | 389 |
| 90초 | 0 | 없음 | 579 |
| 120초 | 0 | 없음 | 781 |
| 180초 | 0 | 없음 | 1161 |
| 300초 | 0 | 없음 | 1946 |

**정상 발화는 piece(≤35초)당 토큰이 512에 훨씬 못 미친다** — 발화 밀도만으로는 상한에 도달하지 않는다.

### 실제 방송(실패했던 6175.6초 파일) — 실패 지점 분석

부분 출력의 마지막 세그먼트(6148.2~6175.6초, 31.9초) 텍스트가 극도로 반복적("방송입니다" 구문 루프). 마지막 piece의 디코딩이 **반복 루프에 빠져 512토큰을 소진**해 truncated가 됐다.

## 3. 결론

| 질문 | 답 |
|---|---|
| 512의 정의 위치 | GGUF 메타데이터 `stt.cohere_v2.generation.max_length` (weights.cpp:188에서 읽음) |
| 적용 범위 | **piece별 디코드 시퀀스** (전체 오디오 아님) |
| 도달 조건 | 정상 발화 밀도로는 도달 불가(300초 실험). **반복 디코딩 루프**가 원인 |
| 한국어 특성 | 정상 발화 밀도로는 영향 없음 — 루프가 지배 변수 |
| CLI 회피 옵션 | 없음 (n-ctx는 축소만 가능, 반복 정지 옵션 없음 — parity 우선 정책) |
| 배치 모델 재사용 | 가능 |
| 512 임의 증가 | 채택하지 않음 — KV 캐시 연동·재빌드 필요·근본 해결 아님 |

## 4. 청킹 설계에 대한 시사점 (P15-02)

1. 상한은 piece당 발화 밀도가 아니라 **반복 루프 발생**으로 도달한다 → 청크 길이를 30초로 짧게 하는 것만으로는 재발을 막지 못한다.
2. **적응형 분할(재시도)이 핵심 방어**: 상한 도달 청크만 감지해 더 짧게 재분할하면, 루프가 발생한 piece를 새 디코딩 컨텍스트로 다시 시도해 회수할 가능성이 있다.
3. 종료 코드 1 + stderr의 truncated 경고를 함께 검사해야 상한 도달을 확실히 구분한다(지시서 §9 "출력 상한 검증"과 일치).
4. 반복 루프는 마지막 piece에서 관찰됐으나 어느 piece에서든 발생 가능 — 전 청크 검증이 필요하다.

## 원본 로그

- 밀도 실험: `C:\Users\User\st-exp\token-limit-20261216\{dense-*.wav,err-*.log,out-*.txt}`
- 실패 지점 분석: `C:\Users\User\st-exp\private-broadcast-20261215-225057\cohere2-full-184437\runs\cohere2-q8\{stdout.log,stderr.log}`
