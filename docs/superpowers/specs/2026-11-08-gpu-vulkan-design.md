# Stream Transcriber GPU 가속 설계 문서 (whisper.cpp Vulkan)

- 날짜: 2026-11-08
- 작성: GLM-5.3-Flash (Sisyphus 오케스트레이터) — 사용자와 브레인스토밍 + 스파이크 실측으로 확정
- 상태: 설계 확정 (2026-11-08 사용자 확정 완료 → 구현 계획 단계)
- 선행 문서: `2026-11-05-gui-transcriber-design.md` (v1 CPU 설계 — 본 문서는 그 위에 쌓는 확장)

## 1. 의도와 배경 (Why)

v1 설계 때 비목표였던 GPU 가속을 이제 만든다. 배경 변화 2가지:

1. **속도 병목 체감**: CPU(Ryzen 5 5600X)로 6시간 방송 ≈ 2시간 30분. 사용자 머신에
   **AMD Radeon RX 7600 (8GB VRAM)**이 있고 CPU 작업과 병행 가능한 여유 자원이다.
2. **스파이크 실측으로 리스크 제거 완료** (2026-11-08, `.tmp/spike/`):
   - faster-whisper(CTranslate2)는 Windows에서 NVIDIA CUDA만 지원 → AMD는 불가 (엔진 교체 필수)
   - whisper.cpp Vulkan 백엔드로 RX 7600 실측: **180초 오디오를 21.7초 처리 = 실시간 8.3배**
     (기존 CPU 실시간 2.2~2.4배 대비 **약 3.5~3.9배 향상**) — 6시간 방송 2시간 30분 → **약 45분**
   - GPU 감지: `AMD Radeon RX 7600 (AMD proprietary driver)`, fp16 + KHR_coopmat 활성
   - VRAM 총 사용 약 1.5GB (모델 q5_0 1080MB + KV 343MB + 연산 버퍼) — 8GB에서 여유
   - 한국어 전사 품질 양호, 타임스탬프 오름차순·전체 커버리지 — 기존 검증 구조와 호환 확인

## 2. 목표 (Goals)

1. UI에 **장치 선택** 추가: `자동(기본)` / `GPU(Vulkan)` / `CPU` 드롭다운
2. `자동`은 GPU를 감지해 사용 — 감지 방법은 §6 (사전 추측 감지가 아니라 실사용 실패 기반)
3. GPU 경로 출력물은 **기존과 동일한 TXT 포맷** + 기존 무결성 검증 재사용 (§7항목 그대로)
4. GGUF 모델(large-v3 q5_0, 약 1.1GB) 첫 GPU 실행 시 자동 다운로드 + 진행률 표시
5. GPU 실행 실패 시 해당 파일만 **CPU로 자동 폴백** — 파일 손실 없음, 로그에 사유 명시
6. 취소 지원 (GPU 경로는 서브프로세스 kill 방식 — §6 계약 변경 명시)
7. 빌드된 exe에 whisper-cli + GPU DLL 번들 (설치 불요 유지)

## 3. 비목표 (Non-goals)

- **NVIDIA CUDA 전용 경로** — Vulkan이 NVIDIA에서도 동작하므로 별도 최적화 안 함 (향후 NVIDIA 머신에서
  Vulkan 속도가 부족하면 그때 faster-whisper CUDA 경로 추가 검토)
- **turbo 모델 옵션** — 사용자 결정(2026-11-08): "A단독" — large-v3/small 2종 유지, turbo는 넣지 않음
- DirectML / ROCm / WebGPU 등 다른 GPU API
- 이어하기(재개) — 기존 계약 유지: 중단 시 처음부터 재전사
- GPU 파라미터 세부 UI (beam/context 등은 §6 고정값)
- 음악 구간 가사 오인 개선 (whisper 공통 특성, VAD로 완화)

## 4. 반목표 (Anti-goals — 동작해도 실패)

- **기존 CPU 경로의 회귀** — faster-whisper 파라미터·품질 동일성 계약 무손대 (테스트 전부 유지)
- **완성되지 않은 파일이 `.txt`로 존재** — GPU 경로도 `.txt.part` → rename 원자적 계약 준수
- GPU 실패가 파일 실패로 고착 — 폴백 없이 "실패"로 남기는 것은 이 설계의 실패
- GPU 없는 PC에서 GPU 모드 선택 시 크래시 — 명확한 오류 안내로 종료
- 한글/이모지 경로에서 서브프로세스 인자 인코딩 깨짐 (Windows 서브프로세스 UTF-8 주의)

## 5. 사용자가 결정한 것

| 항목 | 결정 |
|---|---|
| 대상 GPU | AMD RX 7600 (NVIDIA 머신은 당분간 없음 — Vulkan으로 자연 커버) |
| 계획 선택 | A단독 — whisper.cpp Vulkan (turbo 모델 옵션 제외) |
| 선택 방식 | "엔비디아랑 amd 둘다 선택가능하게 혹은 자동인식" → 장치 드롭다운 + 자동(기본) |
| 진행 순서 | 스파이크 먼저 → 설계 문서 → (검토) → 구현 |

## 6. 작성자 결정 (작성자 판단 — 검토자가 타당성 확인)

- **호출 방식**: `whisper-cli` **서브프로세스**. 이유: PyInstaller 번들이 가장 견고(Python DLL 로딩 이슈 회피),
  취소=kill, 타임아웃·비정상 종료 처리가 프로세스 경계에서 깔끔함. whisper.dll ctypes 래핑은 하지 않는다.
- **오디오 입력**: 공식/커뮤니티 빌드 모두 libav 미포함(스파이크에서 ZIP 내용물로 실증) → **MP4를 PyAV로
  16kHz 모노 s16 WAV로 추출**한 임시 파일을 whisper-cli에 입력. 변환 스크립트는 스파이크의
  `extract_sample.py` 로직을 그대로 재사용 가능. 임시 WAV는 변환 후 즉시 삭제 (6시간 ≈ 690MB).
- **whisper-cli 파라미터** (faster-whisper 설정과의 대응):
  - `-l ko` (language 고정), `-bs 5` (beam_size=5 대응)
  - `--max-context 0` — condition_on_previous_text=False 대응 (롱스트림 반복 루프 방지)
  - `--vad --vad-model <silero ggml>` — vad_filter=True 대응 (반복 환각 억제; silero 모델 약 2MB,
    GGUF와 함께 다운로드. 스파이크 음악 구간에서 VAD 없이 반복 세그먼트 관측됨)
  - `-oj -of <prefix>` — JSON 결과로 세그먼트 파싱, `-pp` — stderr 진행률 라인 파싱
- **진행률/ETA**: `-pp`의 퍼센트 라인을 기존 `progress` 이벤트(cur, total, count)로 변환.
  세그먼트 수는 완료 시 JSON에서 확정되므로 진행 중 count는 0으로 두고 % + ETA만 표시.
- **자동 감정(자동 감지)**: 사전 감지(WMI/레지스트리 조회)를 하지 않는다 — Vulkan 드라이버 상태는
  실제 실행이 유일한 신뢰 신호. `자동`은 "GPU 바이너리+모델 준비 → 실행 → 실패 시 세션 플래그로 CPU 전환".
  GPU 실패 1회 후 같은 배치의 나머지 파일도 CPU로 진행(로그 1회 명시).
- **출력 변환**: JSON `{transcription: [{offsets:{from,to}(ms), text}]}` → 빈 텍스트 스킵 →
  기존 `format_segment`로 기록. 헤더 2행: `# 모델: large-v3 (whisper.cpp Vulkan) / 언어: ko`.
  검증기는 1~2행만 검사하므로 안전(실증).
- **모델 매핑**: `large-v3` → `ggml-large-v3-q5_0.bin` (1.08GB, 실측 검증) /
  `small` → `ggml-small-q5_0.bin` (구현 시 HF 파일 존재 확인, 없으면 `ggml-small.bin`).
- **모델 캐시 위치**: `%USERPROFILE%\.cache\stream-transcriber\` (HF 캐시와 분리 — 형식이 다른 별도 자산).
  다운로드는 `.part` + 진행률 이벤트 + 완료 후 크기 검증(실패 시 재시도).
- **취소 계약 변경(명시)**: CPU 경로는 세그먼트 경계 취소를 유지하되, GPU 경로는 **kill 즉시 중단**.
  .part에는 헤더만 남을 수 있음 — "완성 .txt 없음" 반목표는 여전히 준수.
- **장치 모드별 실패 정책** (빌더 체크 Q2 — 작성자 결정):
  - `자동`: 실행 실패(기동 불가·비정상 종료) → 해당 파일 CPU 폴백 1회 + 세션 내 GPU 비활성화, 배치 계속
  - `GPU(강제)`: GPU 사용 불가(바이너리·Vulkan 로더 부재, 기동 실패) → **오류 안내 후 배치 미시작**
    (CPU로 조용히 진행하지 않는다 — 사용자가 명시적으로 GPU를 골랐기 때문. 예상 45분이 2시간 30분으로
    늘어나는 것을 로그만으로 통과시키지 않음). 실행 중 오류(드라이버 복구 불가·OOM) → 해당 파일
    "실패(GPU 오류: 사유)"로 남기고 배치 계속, 로그에 "CPU로 시도하려면 장치를 CPU로 변경" 안내.
  - `CPU`: 기존 경로 그대로 (GPU 로직 미개입).
- **GPU 성공 후 검증 FAIL 정책** (빌더 체크 Q3 — 작성자 결정): 기존 FAIL 정책을 그대로 따른다 —
  txt 보존 + "검증 FAIL" 표시 + 다음 "변환 시작"에서 재변환. **검증 FAIL을 GPU 실패로 간주해 CPU 폴백하지
  않는다** — 검증 FAIL은 내용 기반(음악·묵음 커버리지)일 수 있어 CPU 재시도가 2.5시간 낭비가 될 수 있음.
  VAD 적용 시 타임스탬프 커버리지 동작은 DoD 5(실제 방송 30분+) 실측으로 확인.
- **정지 감시(watchdog)** (빌더 체크 Q4 — 작성자 결정): `-pp` 진행 라인이 **10분간** 없으면 stall로
  간주 → 프로세스 kill → "GPU 실패"로 분류(자동=CPU 폴백, GPU 강제=파일 실패). 6시간 파일에서
  Vulkan 데드락·드라이버 TDR로 무한 대기하는 것을 방지. 임계값은 상수로 추출(구현 시 조정 가능).
- **바이너리 태그 핀 + 재벤치마크** (빌더 체크 Q1 후속 — 작성자 결정): (a) 자체 빌드 채택 시 whisper.cpp
  **최신 안정 태그(v1.9.5) 핀**, 빌드 직후 스파이크의 3분 대화 샘플로 **재벤치마크**하여 스파이크 수치
  (8.3배 실시간)와 큰 차이(±30% 이상)가 있으면 플래그 기본값 차이를 점검 후 진행.
- **폴백 상태 표시**: 폴백으로 완료된 파일은 기존 "완료 + 검증 OK"와 동일 표시(사용자 관점 결과물 동일),
  로그에 "GPU 실패 → CPU 폴백" 기록만 남김. 상태 셀을 복잡하게 하지 않는다.
- **절전 방지/큐/스킵/재변환/종료 확인**: 기존 로직 전부 무변경 (transcriber_core·gui_app의 계약 유지).
- **코드 구조**: 신규 `whisper_cpp_engine.py` (CLI 조립·WAV 추출·실행·JSON 파싱·다운로드 — GPU 관련
  것은 전부 여기. transcriber_core는 오리 타이핑 경계 유지). gui_app.py는 장치 콤보 + 이벤트 전달만 추가.

## 7. GPU 바이너리 소스 — 결정: 자체 빌드 (사용자 확정 2026-11-08)

공식 whisper.cpp 릴리스에는 Windows Vulkan 빌드가 없다 (v1.9.5·나이틀리 전수 조사 + 요청 이슈 #3673
"not planned" 마감 확인). 스파이크는 커뮤니티 빌드로 수행했다. 검토한 3옵션:

| 옵션 | 신뢰성 | 비용 | 판정 |
|---|---|---|---|
| **(a) 자체 빌드** | 최고 — 소스 고정 + 직접 검증 | VS Build Tools + CMake + Vulkan SDK 설치(수 GB, 1회 약 40분) | **✅ 채택 (사용자 확정)** |
| (b) Whisper.net.Runtime.Vulkan (NuGet) | 높음 | CLI exe 없음 → ctypes 구조 변경 필요 | 기각 — 설계·구현 과대 |
| (c) jerryshell 커뮤니티 빌드 | 낮음 — 개인 빌드 | 없음 | 기각 — 스파이크 검증용으로만 사용 |

- **채택 세부**: whisper.cpp **v1.9.5 태그 핀** → 이 개발 머신에 빌드 도구 설치(VS Build Tools C++ 워크로드 +
  CMake + Vulkan SDK) → `whisper-cli.exe` + `whisper.dll` + `ggml*.dll`(Vulkan 포함)를 Release x64로 빌드
  → `build.ps1`에 바이너리 스테이징 단계 추가 (venv/PyInstaller 단계 앞에 빌드 산출물을
  `native/whisper-vulkan-x64/` 같은 고정 경로로 확보).
- **빌드 직후 재벤치마크(§6)**: 스파이크의 3분 대화 샘플로 실측 — 8.3배 실시간 대비 ±30% 이상 차이 시
  플래그 기본값 차이 점검 후 진행.
- **커뮤니티 빌드의 잔무**: 스파이크 결과물(`.tmp/spike/`)은 구현 중 플래그 동작·VAD 확인 등의
  참조용으로 유지하되, **번들 대상에서 제외**하고 자체 빌드 산출물로만 exe에 포함한다.

## 8. 테스트 전략

- **신규 순수 로직 테스트**: JSON→세그먼트 변환(빈 텍스트 스킵·ms 변환), 장치 판정(자동/수동/폴백 플래그),
  모델 매핑, 헤더 생성(엔진 표기), WAV 추출기(PyAV mock 또는 짧은 실측 샘플), 다운로드 파트 파일 계약
- **기존 테스트 전부 유지 통과** — CPU 경로 회귀 방지 (verify/plan/format 계약)
- **CLI 어댑터 경계**: subprocess 호출부는 주입형 runner로 만들어 가짜 stdout/stderr로 테스트
- **수동 E2E**: 스파이크의 3분 대화 샘플 — GPU 변환 → txt → "검증 OK" → 기존 CPU 출력과 육안 비교

## 9. 제약 (Constraints)

- Windows 10/11 전용 (v1과 동일)
- `vulkan-1.dll`(Vulkan 로더)은 번들하지 않는다 — GPU 드라이버가 설치하는 시스템 구성요소.
  로더가 없으면 GPU가 없다는 뜻 → 자동은 CPU로, GPU 강제는 오류 안내로.
- PyInstaller onefile 크기 증가 예상 +60~70MB (whisper-cli + ggml*.dll + ggml-vulkan.dll 55MB)
- GPU 실행 중 게임 등 다른 GPU 작업과 병행 가능(VRAM 1.5GB) — 단 성능 상호 간섭은 사용자 환경 몫
- 바이너리는 whisper-cli.exe + whisper.dll + ggml*.dll 세트로, exe와 같은 디렉터리(번들)에서 탐색

## 10. 완료 판정 (Definition of Done)

1. `pytest` 전부 통과 (기존 + 신규)
2. 3분 대화 샘플 GPU 변환: 추가 → 변환 → txt 생성 → "검증 OK" (자동 모드에서 GPU 사용 로그 확인)
3. GPU 비활성 시뮬레이션(바이너리 제거 등) → 자동 모드가 CPU로 폴백해 동일 결과
4. 빌드된 exe가 venv 없이 동일 동작 (GPU 경로 포함)
5. 실제 방송 녹화 1건(30분 이상) GPU 실측 — 검증 OK + 소요 시간 기록
6. 사용자 직접 사용 수용

## 11. 빌더에게 남긴 것

- whisper-cli stderr 진행률 라인의 정확한 파싱 정규식과 예외 케이스(진행 라인 부재 시 처리)
- 임시 WAV 위치(TEMP)와 정리 타이밍(취소·크래시 시에도 남기지 않기)
- 모델 다운로드 재개/재시도 정책 세부
- silero VAD 모델 파일명·URL 확정 (HF ggml-org/whisper.cpp)
- small 모델 GGUF 파일명 확정
- 오류 문구(한글, 사용자 친화적) 세부
- build.ps1의 바이너리 스테이징 순서 (§7 결정에 따름)
