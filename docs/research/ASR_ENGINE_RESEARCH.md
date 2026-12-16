# 차세대 ASR 엔진 — Phase 0 조사

기준: 앱 `87b49b9`, 실험 브랜치 `phase0-asr-research`, transcribe.cpp `fcdf11ce393741db1bf7a84c9d3b6d74c6684866` (0.6.0). 앱 코드와 기존 테스트는 변경하지 않았다.

## 기존 엔진 계약

- `gui_app.py`가 큐·장치 선택·폴백을 관리한다. `transcriber_core.py`의 CPU 경로는 faster-whisper, `whisper_cpp_engine.py`의 GPU 경로는 별도 whisper.cpp 프로세스를 사용한다. `build.ps1` 및 `StreamTranscriber.spec`가 배포를 담당한다.
- GPU는 첫 번째 오디오 스트림을 16 kHz 모노 PCM WAV로 추출한다. 손상 패킷을 건너뛰면 `audio_complete=False`를 전파한다. `whisper-cli`는 `-l ko -bs 5 -mc 0 -pp -oj -of`로 실행하며, VAD를 켜지 않는다. 종료 코드 0과 출력 JSON이 모두 있어야 실행 성공이다. 세그먼트 오프셋은 ms에서 초로 변환하며 끝 시각을 자막에도 쓴다.
- CLI 감시는 stderr 진행률, 600초 무출력, 취소 이벤트를 처리한다. 취소 시 `.part`만 남기며 완료 TXT로 승격하지 않는다. 자동 장치는 GPU 실행 실패 시 CPU로 폴백할 수 있으나 검증 실패를 실행 실패로 취급하지 않는다.
- `tests/test_gpu_{cli,device,download,parse,paths,transcribe,wav}.py`가 인자·타임아웃·취소·출력·다운로드·장치·추출 계약을 고정한다. `test_core_engine.py`, `test_core_verify.py`, `test_core_subtitle.py`가 CPU 호출·출력 검증·자막 계약을 보완한다.
- CPU는 `vad_filter=True`로 발화 선택 후 디코딩한다. GPU에서 Silero를 제거한 이유는 BGM이 있는 구간의 대화 유실이었다. 자동 폴백은 따라서 장치뿐 아니라 오디오 처리 정책도 바꾼다. Phase 0에서는 보존을 위해 CPU 기본값을 바꾸지 않는다. 이후 CPU VAD 끄기 실험은 BGM·작은 발화 회수와 무음 환각을 함께 비교해야 한다.

## 재현: Windows Vulkan 빌드

기존 MSVC Build Tools 2022 및 Vulkan SDK를 사용했다. 빌드·모델은 앱의 네이티브 폴더나 캐시와 섞지 않는다. [공식 Windows 가이드](https://github.com/handy-computer/transcribe.cpp/blob/fcdf11ce393741db1bf7a84c9d3b6d74c6684866/docs/build-windows.md)

```powershell
$root = "$HOME\st-exp"
git clone https://github.com/handy-computer/transcribe.cpp "$root\transcribe.cpp"
git -C "$root\transcribe.cpp" checkout --detach fcdf11ce393741db1bf7a84c9d3b6d74c6684866
cmake -S "$root\transcribe.cpp" -B "$root\transcribe.cpp\build" -DTRANSCRIBE_VULKAN=ON
cmake --build "$root\transcribe.cpp\build" --target transcribe-cli --config Release
$cli = "$root\transcribe.cpp\build\bin\Release\transcribe-cli.exe"
& $cli --list-devices
```

구성 로그에는 `vulkan;cpu`, `shared=OFF`가 표시됐다. MSVC C4819(코드페이지) 경고가 있었고 한국어는 콘솔 표시와 별도로 UTF-8 출력 파일로 확인했다. `ggml*.dll`을 기존 whisper.cpp 폴더와 공유하지 않는다. 향후 DLL 배포 시 서로 다른 ggml 빌드의 동명 파일 충돌을 막도록 엔진별 디렉터리와 별도 프로세스를 유지하고, 깨끗한 Windows에서 로드 경로를 확인한다. 혼합 DLL 실행은 하지 않았다.

## 출처와 모델 검증

[transcribe.cpp](https://github.com/handy-computer/transcribe.cpp)는 MIT, [Cohere 2 계열 문서](https://github.com/handy-computer/transcribe.cpp/blob/fcdf11ce393741db1bf7a84c9d3b6d74c6684866/docs/models/cohere-v2.md)는 모델을 Apache-2.0으로 명시한다. 원본은 [CohereLabs 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0)와 [CohereLabs Nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano), 사용한 변환본은 Hugging Face `handy-computer`의 `$repo`다. 아래 값은 게시자 LFS 메타데이터와 로컬 해시가 일치한 값이다.

| 변형 | 바이트 | SHA-256 |
|---|---:|---|
| 2 Q8_0 | 2352361856 | `5541edf296d1c2eac72aa299d653ad750dc1161c8986e1a3df560c3f1507d9ca` |
| 2 F16 | 4343263616 | `f5a2c13d6c99ec4f86a9107c997b776bb025c934f4b517985b409b26e8bee3f2` |
| 2 BF16 | 4343263616 | `d8d3d340370814d4b1d0cf768cb3a7ea9aa47902b978f9108d413a1714e5cd96` |
| Nano Q8_0 | 527797280 | `2afb16bce03e75f2c25aefc3dbc0eaba8734a98a6ddb3bba50147d6b6fcbcd89` |
| Nano F16 | 941902880 | `05349ae07c7278173f733ee443a6f8e094e13ed2172c63ff4ec7e652696011aa` |

```powershell
$variant = 'cohere-transcribe-2.0-nano'
$quant = 'Q8_0'
$repo = "$variant-gguf"
$file = "$variant-$quant.gguf"
$sha = '2afb16bce03e75f2c25aefc3dbc0eaba8734a98a6ddb3bba50147d6b6fcbcd89'
New-Item -ItemType Directory -Force "$root\models" | Out-Null
$dest = "$root\models\$file"
if (Test-Path $dest) { throw "기존 파일이 있습니다: $dest" }
curl.exe -fLsS --retry 3 -o "$dest.part" "https://huggingface.co/handy-computer/$repo/resolve/main/$file"
if ($LASTEXITCODE -ne 0) { throw '다운로드 실패' }
if ((Get-FileHash "$dest.part" -Algorithm SHA256).Hash -ne $sha) { throw 'SHA-256 불일치' }
Move-Item "$dest.part" $dest
& $cli --backend vulkan -m $dest -l ko --style verbatim --timestamps word C:\path\to\ko-16k-mono.wav
```

## Qwen3-ASR 1.7B

[transcribe.cpp 포트](https://github.com/handy-computer/transcribe.cpp/blob/fcdf11ce393741db1bf7a84c9d3b6d74c6684866/docs/models/qwen3-asr.md)에는 Vulkan CLI에 전달할 GGUF 경로가 있지만 포트 자체는 타임스탬프를 제공하지 않는다. RX 7600에서 이 모델을 실행하지 않았다. [Qwen 업스트림](https://github.com/QwenLM/Qwen3-ASR)은 별도 ForcedAligner에서 한국어를 지원한다. 문서의 CUDA 예제는 Windows AMD Vulkan 호환 증거가 아니며, 해당 aligner의 동일 Vulkan 경로는 확인하지 못했다. 따라서 현재 확인된 포트만으로는 한국어 자막 요구를 충족하지 못한다.
