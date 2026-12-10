# Stream Transcriber (방송 스크립트 변환기)

MP4 방송 녹화를 faster-whisper(large-v3)로 한글 타임스탬프 대화 스크립트 TXT로 변환하는 Windows 데스크톱 앱.

- 설계: `docs/superpowers/specs/2026-11-05-gui-transcriber-design.md`
- 구현 계획: `docs/superpowers/plans/2026-11-05-gui-transcriber.md`
- UI 리디자인(안3 스튜디오): `docs/superpowers/specs/2026-11-12-gui-redesign-design.md` / 계획 `docs/superpowers/plans/2026-11-12-gui-redesign.md`

## 사용법

1. `dist\StreamTranscriber.exe` 더블클릭 (Python 설치 불요)
2. **📁 파일 추가** 또는 **📂 폴더 추가**로 MP4를 목록에 등록 (폴더는 그 안의 mp4 전부) — **영상이나 폴더를 창으로 끌어다 놓아도 추가됩니다**
3. 모델 선택 — 기본 `large-v3 (빠름)`, 정확도 우선은 `large-v3 (고품질)`(다운로드 약 3GB), 경량은 `small (빠름)`
4. **자막: SRT / SMI** 체크박스를 켜면 변환 완료 시 같은 폴더에 `{영상이름}.srt` / `{영상이름}.smi` 자막을 함께 저장합니다. 이미 완료된 영상을 넣고 시작하면 기존 TXT에서 자막만 생성(이미 자막이 있으면 건너뜀). 둘 다 끄면 TXT만 저장(기본)
   - **📝 TXT 파일 / 🗂️ TXT 폴더** 버튼으로 영상 없이 남은 TXT도 자막으로 변환할 수 있습니다(파일 선택 / 폴더 일괄 — 이미 자막이 있으면 건너뜀)
5. 장치 선택 — 기본 `자동(기본)`: GPU 있으면 Vulkan으로, 없으면 CPU로 변환. `GPU(Vulkan)`은 강제, `CPU`는 CPU 고정
6. **▶ 변환 시작** — 파일마다 진행률·남은 시간이 표시되고, 끝난 파일부터 같은 폴더에 `{영상이름}.txt`로 저장
7. 완료된 파일은 자동으로 무결성 검증돼 상태에 **검증 OK / FAIL**이 표시됨

## UI — 스튜디오 테마

- 상단 **상태 카드(대기 / 변환중 / 완료 · OK)**가 실시간으로 집계됩니다. 검증 FAIL·실패·취소는 목록 행 색으로 확인하세요.
- 우측 상단 **테마 ▾** 버튼으로 라이트(latte)/다크(mocha)를 즉시 전환합니다 (선택은 저장되지 않으며 실행 시 다크로 시작).
- 하단 도크: 전체 진행률 + **선택 제거**(목록에서 파일 1개 제거) / **전체 삭제**(대기열만 비움 — 변환된 TXT/자막 파일은 삭제되지 않음, 확인 창 표시).
- 로그 영역은 접혀 있고 마지막 줄만 표시됩니다 — 클릭하면 펼쳐집니다.
- 창 전체 드래그 앤 드롭 지원 (mp4 / 폴더).

## GPU 가속 (whisper.cpp Vulkan)

- AMD·NVIDIA·Intel 그래픽카드를 Vulkan으로 사용 (AMD RX 7600 실측: 6시간 방송 약 2시간 30분 → **약 45분**)
- GPU 경로 첫 실행 시 기본 모델 large-v3 q5_0(약 1.08GB)을 `~\.cache\stream-transcriber\`에 자동 다운로드 — 이후 캐시 재사용. `large-v3 (고품질)` 선택 시 f16(약 3GB) 추가 다운로드
- `자동(기본)`은 GPU 실행이 실패하면 해당 파일부터 CPU로 조용히 계속합니다 (로그에 기록)
- `GPU(Vulkan)`을 강제 선택하면 GPU 오류 시 해당 파일만 실패 처리됩니다 — CPU로 돌리려면 장치를 바꾸세요
- 취소는 GPU 경로에서 즉시 강제 종료됩니다 (CPU 경로와 달리 세그먼트 경계 대기 없음, .txt는 생성되지 않음)

중간에 그만두려면 **■ 취소** (현재 파일의 세그먼트 경계에서 안전 중단). 창을 닫으면 확인 창이 뜹니다.

## 상태 표

| 상태 | 의미 |
|---|---|
| 대기 | 변환 전 |
| 변환 중… | 진행률·남은 시간 표시 |
| 완료 + 검증 OK | 전사 완료 + 무결성 검증 통과 |
| 검증 FAIL — (사유) | txt는 남지만 문제 발견. **다음 "변환 시작"에서 자동으로 덮어쓰기 재변환됨** |
| 완료(기존) | 이미 완성본이 있어 스킵됨 (앱을 다시 켜서 같은 파일을 넣어도 스킵) |
| 취소됨(.part 보존) | 중단됨 — **다음 실행 시 처음부터 재전사** |
| 실패(사유) | 해당 파일만 실패 처리, 나머지는 계속 진행 |

## 꼭 알아둘 것

- **이어하기는 없습니다.** 취소·중단된 파일은 다음 실행에서 처음부터 다시 변환됩니다 (품질 동일성 계약).
- txt는 항상 `.txt.part`에 쓰고 완료 시 원자적으로 `.txt`로 이름이 바뀌므로, `.txt`가 있다면 그 파일은 끝까지 쓰인 것입니다.
- 최초 실행 시 모델이 캐시에 없으면 다운로드됩니다 (기본 large-v3 q5_0 약 1.08GB — 이후 캐시 재사용. 고품질 f16은 약 3GB).
- CPU 변환 실측: 실시간의 약 2.2~2.4배 소요 (6시간 방송 ≈ 2시간 30분). Ryzen 5 5600X 기준.
- 검증 기준: UTF-8, 헤더/푸터 정합, 타임스탬프 오름차순(항상) + 시작·종료 커버리지·묵음 갭 검사(오디오 유실 가능성이 있을 때만 — 온전히 디코드됐으면 생략해 긴 무음 인트로·AFK를 오타견하지 않음).

## 빌드 (개발자)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

- venv(`.venv`)를 만들고 `requirements.txt`를 설치한 뒤 PyInstaller로 `dist\StreamTranscriber.exe`를 만듭니다.
- **사전 준비 (GPU 바이너리)**: `native\whisper-vulkan-x64\`에 whisper.cpp v1.9.5 Vulkan 빌드 산출물
  (whisper-cli.exe, whisper.dll, ggml.dll, ggml-base.dll, ggml-cpu.dll, ggml-vulkan.dll)이 있어야 합니다.
  빌드 방법: `docs/superpowers/plans/2026-11-08-gpu-vulkan.md` Task 1 참조.
- 고정 의존성: `faster-whisper==1.2.1`, `av==15.1.0` (PyAV 16+는 faster-whisper 1.2.1과 비호환 — 올리지 말 것), `ttkbootstrap==2.2.7` (스튜디오 테마 UI)
- 재현성: 빌드 시 `requirements-lock.txt`가 갱신됩니다.

## 개발

```powershell
.venv\Scripts\python.exe -m pytest tests/     # 핵심 로직 테스트
.venv\Scripts\python.exe gui_app.py           # 개발 모드 실행
```
