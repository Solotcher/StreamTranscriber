# CPU VAD 회귀 보고서 (§7)

## 배경과 목적

기존 `transcriber_core.py` CPU 경로는 `vad_filter=True`이고 GPU 경로는 VAD를 쓰지 않는다(2026-12-02, Silero VAD가 노래·비트 구간을 게이트해 대화 유실). 이 불일치를 독립 실험으로 검증하고, 발화 보존 정책에 맞는 통일 방향을 판단한다.

## 실험 설계

- 음원: Heami TTS(ko-KR) 한국어 문장 4개를 합성해 구성한 스트레스 WAV(16kHz 모노 PCM) — BGM 위 발화 8초, 노래 유사(멜로디+TTS) 8초, 작은 목소리(진폭 0.25배) 8초, 긴 무음 20초, 효과음+무음 14초.
- 실행: faster-whisper 1.2.1 small int8(CPU), `vad_filter=True/False` 각 2회. `transcriber_core.transcribe_video`와 동일한 호출 파라미터(language=ko, beam_size=5, condition_on_previous_text=False).
- 기존 코드는 수정하지 않았다 — 실험 스크립트가 faster-whisper를 직접 호출한다.

## 결과 (2회 반복 일관)

| 구간 | VAD 켬 | VAD 끔 |
|---|---|---|
| **작은 목소리** | **0세그먼트 (누락)** | **16자 회수** |
| BGM 위 발화 | 22자 (문장부호 포함) | 20자 (유실 없음) |
| 긴 무음 20초 | 오출력 없음 | 오출력 없음 |
| 효과음+무음 | 오출력 없음 | 오출력 없음 |
| 노래 유사(합성 멜로디) | 미검출 | 미검출 |
| 처리시간 | 2.7~2.8초 | 4.9~5.5초 |

## 판정

**발화 보존 정책("발화가 있는 구간을 임의 제거하지 않는다")과 정합하는 방향은 VAD 끔이다.** 작은 목소리 회수가 VAD 끔에서만 2회 모두 재현됐고, VAD 켬의 이점(처리시간 45% 단축)은 무음·효과음 구간의 오출력 차이로 나타나지 않았다.

다만 이 판정은 2회 반복 합성 음원에 근거한다. 지시서 §7의 "실험 없이 기본값을 변경하지 않는다" 요구에 따라 **`transcriber_core.py`의 기본값은 이 실험만으로 변경하지 않는다** — 실제 방송 회귀 검증(BGM·노래·환각 포함) 후 별도 승인으로 변경한다.

## 원본 로그

`C:\Users\User\st-exp\vad-exp-20261216\{stress2.wav,windows2.json,vad-report2.json,vad-run2.json}`
