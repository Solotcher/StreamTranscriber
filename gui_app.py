"""방송 스크립트 변환기 — 영상·오디오 → 한글 타임스탬프 대화 스크립트 TXT (tkinter GUI, A안 심플 큐형).

모든 판정 로직은 transcriber_core가 담당하고, 이 모듈은 UI 갱신만 한다.
워커 스레드에서 위젯에 직접 접근하지 않는다 — 전부 큐 이벤트 → 메인 스레드 폴링으로 반영한다.
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import ttkbootstrap

import ui_theme
from transcriber_core import (
    MEDIA_SUFFIXES,
    MODEL_CHOICES,
    PLAN_RETRANSCRIBE,
    PLAN_SKIP,
    TranscribeConfig,
    allow_sleep,
    collect_videos,
    collect_txts,
    format_eta,
    generate_subtitles_from_txt,
    is_complete,
    load_model,
    model_id_for,
    output_conflict,
    plan_drop,
    prevent_sleep,
    probe_duration,
    plan_for,
    transcribe_video,
    transcript_path_for,
    verify_transcript,
    write_subtitles,
)
from whisper_cpp_engine import (
    DEVICE_CHOICES,
    VulkanTranscribeError,
    append_app_log,
    device_id_for,
    find_whisper_cli,
    install_crash_logging,
    resolve_device,
    transcribe_video_gpu,
)

POLL_MS = 100
LOAD_TIMEOUT_SEC = 10


def install_callback_exception_logging(root) -> None:
    """Tkinter 콜백 예외를 app.log에 기록 — windowed exe는 stderr가 없어 조용히 사라진다."""

    def _report_callback_exception(exc, val, tb) -> None:
        import sys
        import traceback

        sys.last_exc = val
        sys.last_type = exc
        sys.last_value = val
        sys.last_traceback = tb
        if sys.stderr is not None:  # 콘솔 실행 시 표준 tkinter 동작 유지
            print("Exception in Tkinter callback", file=sys.stderr)
            traceback.print_exception(exc, val, tb)
        detail = "".join(traceback.format_exception(exc, val, tb)).strip()
        append_app_log(f"Tkinter 콜백 예외: {type(val).__name__}: {val}\n{detail}")

    root.report_callback_exception = _report_callback_exception


def create_root(prefer_dnd: bool = True):
    """앱 루트 창 생성 — ttkbootstrap studio 테마 + tkinterdnd2 사용 가능 시 DnD 지원.

    폴백 계약은 v1과 동일: DnD 초기화 실패 시 드래그만 비활성(tk._dnd_enabled=False)
    하고 앱은 정상 기동한다. 테마 적용은 ui_theme.ensure_studio_style 단일 경로.
    """
    root = None
    if prefer_dnd:
        try:
            from tkinterdnd2 import TkinterDnD

            class StudioRoot(TkinterDnD.DnDWrapper, ttkbootstrap.App):
                """ttkbootstrap App 루트에 tkdnd DnD 믹스인을 얹은 창."""

            root = StudioRoot()
            root.TkdndVersion = TkinterDnD._require(root)  # 믹스인만으론 tkdnd 패키지 미로드
            root._dnd_enabled = True
        except Exception as exc:  # noqa: BLE001 — TclError·임포트 부재 모두 폴백 대상(스펙 §설계)
            append_app_log(f"tkinterdnd2 초기화 실패 — 드래그 추가 비활성 상태로 폴백: {type(exc).__name__}: {exc}")
            root = None
    if root is None:
        root = ttkbootstrap.App()
        root._dnd_enabled = False
    install_callback_exception_logging(root)
    ui_theme.ensure_studio_style(root)
    return root


def _dnd_bind_is_tkdnd_aware(root) -> bool:
    """바인딩 스크립트가 tkdnd 치환 코드를 담는지 확인 — 표준 tkinter bind 판별용.

    tkdnd 치환 코드 %e( 이벤트명 )는 dnd_bind 스크립트에만 있고,
    표준 tkinter bind 스크립트에는 Tk 전용 코드( %# %f %h %k %s %w %E %K %N )가 있다.
    """
    script = root.tk.call("bind", root._w, "<<Drop>>")
    return "%e" in script


def register_drop_target(root, handler) -> bool:
    """창 전체에 파일 드롭을 등록한다 — 성공 여부를 반환(자가검증 실패 시 False).

    tkdnd는 <<Drop>> 를 event generate 하지 않고 bind 스크립트를 치환·평가한다.
    표준 tkinter bind 를 쓰면 콜백이 실행조차 되지 않고 조용히 실패한다.
    """
    if not getattr(root, "_dnd_enabled", False):
        return False
    from tkinterdnd2 import DND_FILES

    dnd_bind = getattr(root, "dnd_bind", None)
    if dnd_bind is None:
        append_app_log("드래그 등록 실패 — tkinterdnd2 dnd_bind 없음 (표준 bind는 tkdnd와 호환되지 않음)")
        return False

    try:
        root.drop_target_register(DND_FILES)

        def _on_drop_event(event) -> str:
            handler(event.data)
            return "copy"  # tkdnd는 drop action 반환을 요구한다

        dnd_bind("<<Drop>>", _on_drop_event)
    except Exception as exc:  # noqa: BLE001 — tkdnd Tcl 명령이 깨져도 앱은 죽지 않는다
        append_app_log(f"드래그 등록 실패 — tkdnd 초기화 오류: {type(exc).__name__}: {exc}")
        return False

    if not _dnd_bind_is_tkdnd_aware(root):
        root.drop_target_unregister()
        append_app_log("드래그 등록 실패 — 바인딩 스크립트에 tkdnd 치환 코드(%e)가 없음")
        return False
    return True


def _dnd_unavailable_message(root) -> str:
    """드롭 등록 실패 사유를 사용자 문구로 반환 — GUI 로그 표시용."""
    if getattr(root, "_dnd_enabled", False):
        return "드래그 추가 등록에 실패했습니다 — 파일 추가 버튼을 사용하세요 ((app.log) 참고)"
    return "드래그 추가를 사용할 수 없습니다 — 파일 추가 버튼을 사용하세요"

STATUS_PENDING = "대기"
STATUS_RUNNING = "변환 중…"
STATUS_DONE_EXISTING = "완료(기존)"
STATUS_DONE_EXISTING_FAIL = "완료(기존·검증FAIL)"
STATUS_DONE_OK = "완료 + 검증 OK"
STATUS_CANCELLED = "취소됨(.part 보존)"
TERMINAL_PREFIXES = ("완료", "검증", "취소", "실패")


@dataclass
class FileRow:
    """목록 1행 — 영상 경로, 길이(초), 현재 상태, 진행 셀 텍스트."""

    video: Path
    duration: float | None
    status: str = STATUS_PENDING
    progress_text: str = ""


def format_duration_display(seconds: float | None) -> str:
    """초를 '2시간 1분'/'3분 5초'/'17초'로 표시한다 (None은 '길이 알 수 없음')."""
    if seconds is None:
        return "길이 알 수 없음"
    total = int(seconds)
    if total < 60:
        return f"{total}초"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}시간 {minutes}분"
    if secs:
        return f"{minutes}분 {secs}초"
    return f"{minutes}분"


class TranscriberApp:
    """A안 심플 큐형 — 상단 버튼+모델, 중앙 목록, 하단 전체 진행+시작/취소+로그."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        install_callback_exception_logging(root)  # 어떤 루트로 만들어도 콜백 예외를 기록한다
        self.rows: list[FileRow] = []
        self.failed_videos: set[Path] = set()
        self.ui_queue: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.model = None
        self.active_model_id: str | None = None
        self.gpu_disabled = False
        root.title("방송 스크립트 변환기")
        root.geometry("900x640")
        root.minsize(800, 560)
        self._build_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        if not register_drop_target(self.root, self._on_drop):
            self._log(_dnd_unavailable_message(self.root))
        self.root.after(POLL_MS, self._poll_ui_queue)

    # ---------- 위젯 구성 ----------

    def _build_widgets(self) -> None:
        """안3 스튜디오 레이아웃 — 헤더/상태 카드/툴바 2행/큐/도크/접이식 로그."""
        self._build_header()
        self._build_status_cards()
        self._build_toolbar()
        self._build_queue()
        self._build_dock()
        self._build_log()
        self._apply_status_colors()  # 위젯 전부 준비된 뒤 토큰색 적용(로그 Text 포함)

    def _build_header(self) -> None:
        header = ttk.Frame(self.root, padding=(12, 8))
        header.pack(fill="x")
        ttk.Label(header, text="방송 스크립트 변환기", font=("", 13, "bold")).pack(side="left")
        self.theme_btn = ttk.Button(header, text="테마 ▾", width=8, command=self._on_toggle_theme)
        self.theme_btn.pack(side="right")

    def _build_status_cards(self) -> None:
        cards = ttk.Frame(self.root, padding=(12, 0))
        cards.pack(fill="x")
        self.card_count_labels = {}
        for key, label in (("pending", "대기"), ("running", "변환중"), ("done", "완료 · OK")):
            card = ttk.Frame(cards, padding=8)
            card.pack(side="left", fill="x", expand=True, padx=(0, 8))
            ttk.Label(card, text=label).pack(anchor="w")
            count = ttk.Label(card, text="0", font=("", 13, "bold"))
            count.pack(anchor="w")
            self.card_count_labels[key] = count

    def _build_toolbar(self) -> None:
        row1 = ttk.Frame(self.root, padding=(12, 8))
        row1.pack(fill="x")
        self.add_files_btn = ttk.Button(row1, text="파일 추가", command=self._on_add_files)
        self.add_files_btn.pack(side="left")
        self.add_folder_btn = ttk.Button(row1, text="폴더 추가", command=self._on_add_folder)
        self.add_folder_btn.pack(side="left", padx=(8, 0))
        self.txt_file_btn = ttk.Button(row1, text="TXT 파일", command=self._on_convert_txt_files)
        self.txt_file_btn.pack(side="left", padx=(16, 0))
        self.txt_folder_btn = ttk.Button(row1, text="TXT 폴더", command=self._on_convert_txt_folder)
        self.txt_folder_btn.pack(side="left", padx=(8, 0))
        ttk.Label(row1, text="모델:").pack(side="left", padx=(16, 4))
        self.model_combo = ttk.Combobox(
            row1, values=[display for display, _ in MODEL_CHOICES], state="readonly", width=16
        )
        self.model_combo.current(0)
        self.model_combo.pack(side="left")
        ttk.Label(row1, text="장치:").pack(side="left", padx=(12, 4))
        self.device_combo = ttk.Combobox(
            row1, values=[display for display, _ in DEVICE_CHOICES], state="readonly", width=12
        )
        self.device_combo.current(0)
        self.device_combo.pack(side="left")

        row2 = ttk.Frame(self.root, padding=(12, 0))
        row2.pack(fill="x")
        ttk.Label(row2, text="자막:").pack(side="left")
        self.srt_var = tk.BooleanVar(value=False)
        self.srt_check = ttk.Checkbutton(row2, text="SRT", variable=self.srt_var)
        self.srt_check.pack(side="left", padx=(8, 0))
        self.smi_var = tk.BooleanVar(value=False)
        self.smi_check = ttk.Checkbutton(row2, text="SMI", variable=self.smi_var)
        self.smi_check.pack(side="left", padx=(8, 0))
        self.hint_label = ttk.Label(
            row2, text="드래그 앤 드롭 지원 · 모델 캐시: large-v3 (빠름/고품질) · small"
        )
        self.hint_label.pack(side="right")

    def _build_queue(self) -> None:
        frame = ttk.Frame(self.root, padding=(12, 8))
        frame.pack(fill="both", expand=True)
        columns = ("name", "status", "progress")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=10)
        for key, text, width in (
            ("name", "파일명", 420),
            ("status", "상태", 200),
            ("progress", "진행률", 170),
        ):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor="w")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _build_dock(self) -> None:
        frame = ttk.Frame(self.root, padding=(12, 8))
        frame.pack(fill="x")
        self.overall_bar = ttk.Progressbar(frame, maximum=100.0)
        self.overall_bar.pack(fill="x")
        self.dock_label = ttk.Label(frame, text="")
        self.dock_label.pack(anchor="w", pady=(4, 0))
        control = ttk.Frame(frame)
        control.pack(fill="x", pady=(4, 0))
        self.start_btn = ttk.Button(control, text="변환 시작", command=self._on_start)
        self.start_btn.pack(side="left")
        self.remove_btn = ttk.Button(control, text="선택 제거", command=self._on_remove_selected)
        self.remove_btn.pack(side="right")
        self.clear_btn = ttk.Button(control, text="전체 삭제", command=self._on_clear_all)
        self.clear_btn.pack(side="right", padx=(0, 8))

    def _build_log(self) -> None:
        wrapper = ttk.Frame(self.root, padding=(12, 0))
        wrapper.pack(fill="x")
        self._last_log_line = ""
        self._log_expanded = False
        self.log_summary_label = ttk.Label(wrapper, text="로그: (펼치기 ▾)", cursor="hand2")
        self.log_summary_label.pack(fill="x")
        self.log_summary_label.bind("<Button-1>", lambda event: self._toggle_log())
        self.log_frame = ttk.Frame(wrapper, padding=(0, 4))
        self.log_text = tk.Text(self.log_frame, height=6, state="disabled", wrap="none")
        self.log_text.pack(fill="both", expand=True)

    def _toggle_log(self) -> None:
        """로그 영역 접기/펼치기 — 접힌 상태에선 마지막 줄만 요약 표시."""
        self._log_expanded = not self._log_expanded
        if self._log_expanded:
            self.log_frame.pack(fill="both", expand=True)
            self.log_summary_label.configure(text=f"로그: {self._last_log_line} (접기 ▴)")
        else:
            self.log_frame.pack_forget()
            self.log_summary_label.configure(text=f"로그: {self._last_log_line} (펼치기 ▾)")

    # ---------- 파일 추가 ----------

    def _on_add_files(self) -> None:
        media_types = ("영상·오디오", " ".join(f"*{suffix}" for suffix in MEDIA_SUFFIXES))
        paths = filedialog.askopenfilenames(
            title="영상·오디오 파일 선택", filetypes=[media_types, ("모든 파일", "*.*")]
        )
        if paths:
            self._add_files([Path(p) for p in paths])

    def _on_add_folder(self) -> None:
        folder = filedialog.askdirectory(title="영상·오디오 폴더 선택")
        if not folder:
            return
        try:
            videos = collect_videos(Path(folder))
        except FileNotFoundError:
            messagebox.showerror("오류", f"폴더가 없습니다: {folder}")
            return
        if not videos:
            messagebox.showinfo("알림", "그 폴더에 지원하는 영상·오디오 파일이 없습니다.")
            return
        self._add_files(videos)

    def _on_remove_selected(self) -> None:
        selected = set(self.tree.selection())
        if not selected:
            return
        self.rows = [row for i, row in enumerate(self.rows) if str(i) not in selected]
        self.failed_videos &= {row.video for row in self.rows}
        self._refresh_tree()

    def _on_clear_all(self) -> None:
        """대기열 전체 제거 — 산출 파일(TXT/자막)은 절대 건드리지 않는다(스펙 §7)."""
        if self.worker is not None:
            self._log("다른 작업 진행 중 — 종료 후 다시 시도하세요")
            return
        if not self.rows:
            return
        if not messagebox.askyesno(
            "전체 삭제",
            "대기열의 모든 파일을 제거할까요?\n(변환된 TXT/자막 파일은 삭제되지 않습니다)",
        ):
            return
        self.rows = []
        self.failed_videos.clear()
        self._refresh_tree()
        self._log("대기열 전체 제거")

    def _on_toggle_theme(self) -> None:
        """라이트(latte)/다크(mocha) 전환 — 행 색·카드 액센트를 즉시 재적용한다."""
        ui_theme.toggle_studio_theme(self.root)
        self._apply_status_colors()

    def _apply_status_colors(self) -> None:
        """큐 행 태그색·카드 액센트를 현재 테마 토큰으로 재적용한다 (스펙 §8)."""
        tokens = ui_theme.current_tokens(self.root)
        for tag, color in (
            ("running", tokens["primary"]),
            ("pending", tokens["muted"]),
            ("done", tokens["success"]),
            ("fail", tokens["danger"]),
            ("cancelled", tokens["dim"]),
        ):
            self.tree.tag_configure(tag, foreground=color)
        for key, color in (
            ("pending", tokens["warning"]),
            ("running", tokens["primary"]),
            ("done", tokens["success"]),
        ):
            self.card_count_labels[key].configure(foreground=color)
        # 로그 tk.Text는 ttk 스타일 밖 — 토큰색 직접 적용(리뷰 I2)
        self.log_text.configure(
            background=tokens["surface"],
            foreground=tokens["fg"],
            insertbackground=tokens["fg"],
        )

    def _update_status_cards(self) -> None:
        """상태 요약 카드 3개를 현재 rows 기준으로 갱신한다 (스펙 §5 카운트 공식)."""
        pending, running, done = ui_theme.card_counts([row.status for row in self.rows])
        for key, count in (("pending", pending), ("running", running), ("done", done)):
            self.card_count_labels[key].configure(text=str(count))

    def _add_files(self, videos: list[Path]) -> None:
        """파일을 큐에 등록한다 — 중복 무시, 기존 완성본은 즉시 검증해 상태를 확정한다."""
        added = 0
        for video in videos:
            if video.suffix.lower() not in MEDIA_SUFFIXES:
                self._log(f"지원하지 않는 형식으로 추가 제외: {video.name}")
                continue
            if any(row.video == video for row in self.rows):
                continue
            if output_conflict(video):
                self._log(f"결과 충돌로 추가 제외: {video.name} — 동명 파일이나 기존 TXT·PART를 확인하세요.")
                continue
            duration = probe_duration(video)
            status = STATUS_PENDING
            if is_complete(video):
                status = self._status_for_existing(video, duration)
            self.rows.append(FileRow(video=video, duration=duration, status=status))
            added += 1
        if added:
            self._refresh_tree()
            self._log(f"{added}개 파일 추가")

    def _status_for_existing(self, video: Path, duration: float | None) -> str:
        """이미 완성본이 있는 파일의 상태 — 즉시 검증해 OK/FAIL을 가린다."""
        result = verify_transcript(transcript_path_for(video), video.stem, duration)
        if result.ok:
            return STATUS_DONE_EXISTING
        self.failed_videos.add(video)
        self._log(f"기존 완성본 검증 FAIL: {video.name} — {'; '.join(result.issues)}")
        return STATUS_DONE_EXISTING_FAIL

    # ---------- 목록 렌더링 ----------

    def _refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(self.rows):
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                values=(row.video.name, row.status, row.progress_text),
                tags=(ui_theme.classify_status(row.status),),
            )
        self._update_status_cards()

    def _set_row(self, index: int, column: str, text: str) -> None:
        if column == "progress":
            self.rows[index].progress_text = text
        else:
            self.rows[index].status = text
        self.tree.set(str(index), column, text)
        if column == "status":
            self.tree.item(str(index), tags=(ui_theme.classify_status(text),))
        self._update_status_cards()

    # ---------- 실행 ----------

    def _selected_model_id(self) -> str:
        return model_id_for(self.model_combo.get())

    def _on_start(self) -> None:
        if self.worker is not None:
            return
        if not self.rows:
            messagebox.showinfo("알림", "먼저 영상이나 오디오 파일을 추가하세요.")
            return
        model_id = self._selected_model_id()  # 위젯 읽기는 메인 스레드에서만 — 워커엔 값으로 전달
        device_selection = device_id_for(self.device_combo.get())
        subtitle_formats = self._subtitle_formats()  # 시작 시 한 번만 읽는다(스레드 안전)
        if device_selection == "gpu" and find_whisper_cli() is None:
            messagebox.showerror(
                "GPU 사용 불가",
                "GPU 바이너리(whisper-cli)를 찾을 수 없습니다.\n"
                "빌드되지 않았거나 손상되었습니다 — 장치를 자동 또는 CPU로 바꾸세요.",
            )
            return
        self.cancel_event = threading.Event()
        self._set_editing_enabled(False)
        self.start_btn.configure(text="■ 취소", command=self._on_cancel)
        self.worker = threading.Thread(
            target=self._run_batch, args=(model_id, device_selection, subtitle_formats), daemon=True
        )
        self.worker.start()

    def _subtitle_formats(self) -> tuple[str, ...]:
        """체크박스에서 선택된 자막 형식 — 시작 시 메인 스레드에서 한 번만 읽는다."""
        formats: list[str] = []
        if self.srt_var.get():
            formats.append("srt")
        if self.smi_var.get():
            formats.append("smi")
        return tuple(formats)

    def _on_cancel(self) -> None:
        self.cancel_event.set()
        self._log("취소 요청 — 현재 세그먼트 경계에서 중단합니다…")

    def _set_editing_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for btn in (self.add_files_btn, self.add_folder_btn, self.remove_btn, self.clear_btn):
            btn.configure(state=state)
        for combo in (self.model_combo, self.device_combo):
            combo.configure(state="readonly" if enabled else "disabled")
        for check in (self.srt_check, self.smi_check):
            check.configure(state=state)
        for btn in (self.txt_file_btn, self.txt_folder_btn):
            btn.configure(state=state)

    def _ensure_cpu_model(self, config: TranscribeConfig) -> None:
        """CPU 모델 지연 로드 — 기존 배치 시작 로직을 GPU 폴백 시점에도 재사용하기 위해 분리."""
        if self.active_model_id != config.model_id:
            self._emit(("log", f"모델 로드 중… ({config.model_id} — 캐시 없으면 다운로드)"))
            self.model = load_model(config)
            self.active_model_id = config.model_id

    def _run_batch(self, model_id: str, device_selection: str, subtitle_formats: tuple[str, ...]) -> None:
        """워커 스레드 본체 — 위젯 접근 금지(모델 id·장치는 시작 시 메인 스레드에서 전달받는다)."""
        try:
            config = TranscribeConfig(model_id=model_id)
            gpu_cli_present = find_whisper_cli() is not None
            self.gpu_disabled = False
            if resolve_device(device_selection, gpu_cli_present, self.gpu_disabled) == "cpu":
                self._ensure_cpu_model(config)
            prevent_sleep()
            for index, row in enumerate(self.rows):
                if self.cancel_event.is_set():
                    break
                device = resolve_device(device_selection, gpu_cli_present, self.gpu_disabled)
                self._process_row(index, row, config, device, device_selection, subtitle_formats)
        except Exception as exc:
            self._emit(("log", f"배치 오류: {type(exc).__name__}: {exc}"))
        finally:
            allow_sleep()
            self._emit(("batch_done",))

    def _process_row(
        self,
        index: int,
        row: FileRow,
        config: TranscribeConfig,
        device: str,
        device_selection: str,
        subtitle_formats: tuple[str, ...],
    ) -> None:
        """큐 1건 처리 — 장치별 엔진 분기 + 자동 폴백 정책(스펙 §6)."""
        if output_conflict(row.video):
            self._emit(("status", index, "실패(결과 충돌)"))
            self._emit(("log", f"결과 충돌로 건너뜀: {row.video.name} — 동명 파일이나 기존 TXT·PART를 확인하세요."))
            return
        action = plan_for(row.video, frozenset(self.failed_videos))
        if action == PLAN_SKIP:
            self._finish_skip_subtitles(row, subtitle_formats)
            return
        if action == PLAN_RETRANSCRIBE:
            self._emit(("log", f"검증 FAIL 이력 — 덮어쓰기 재변환: {row.video.name}"))
        self._emit(("status", index, STATUS_RUNNING))
        started = time.monotonic()
        try:
            if device == "gpu":
                outcome = self._transcribe_row_gpu(index, row, config, started)
            else:
                outcome = self._transcribe_row_cpu(index, row, config, started)
        except VulkanTranscribeError as exc:
            if device_selection != "auto":
                self._emit(("status", index, f"실패(GPU 오류: {exc})"))
                self._emit(("log", f"GPU 오류: {row.video.name} — {type(exc).__name__}: {exc}"))
                self._emit(("log", "CPU로 시도하려면 장치를 CPU로 변경하세요."))
                return
            self.gpu_disabled = True
            self._emit(("log", f"GPU 실패({exc}) — 이 배치는 CPU로 계속합니다"))
            try:
                outcome = self._transcribe_row_cpu(index, row, config, started)
            except Exception as cpu_exc:
                reason = f"{type(cpu_exc).__name__}: {cpu_exc}"
                self._emit(("status", index, f"실패({reason})"))
                self._emit(("log", f"변환 실패: {row.video.name} — {reason}"))
                return
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            self._emit(("status", index, f"실패({reason})"))
            self._emit(("log", f"변환 실패: {row.video.name} — {reason}"))
            return
        self._finish_row(index, row, outcome, subtitle_formats)

    def _transcribe_row_gpu(
        self,
        index: int,
        row: FileRow,
        config: TranscribeConfig,
        started: float,
    ):
        cli_path = find_whisper_cli()
        assert cli_path is not None  # resolve_device("gpu")는 CLI 존재를 전제한다
        return transcribe_video_gpu(
            row.video,
            config.model_id,
            config.language,
            cli_path,
            on_progress=lambda cur, total, n, i=index, t0=started: self._emit(
                ("progress", i, cur, total, time.monotonic() - t0)
            ),
            cancel_event=self.cancel_event,
            log=lambda message: self._emit(("log", message)),
        )

    def _transcribe_row_cpu(
        self,
        index: int,
        row: FileRow,
        config: TranscribeConfig,
        started: float,
    ):
        self._ensure_cpu_model(config)
        return transcribe_video(
            self.model,
            row.video,
            config,
            on_progress=lambda cur, total, n, i=index, t0=started: self._emit(
                ("progress", i, cur, total, time.monotonic() - t0)
            ),
            cancel_event=self.cancel_event,
        )

    def _finish_row(self, index: int, row: FileRow, outcome: object, subtitle_formats: tuple[str, ...]) -> None:
        """전사 결과를 검증해 상태를 확정한다 — OK면 실패 이력을 해제한다."""
        if outcome.cancelled:
            self._emit(("status", index, STATUS_CANCELLED))
            self._emit(("log", f"취소됨: {row.video.name} — .part 보존, 다음 실행 시 처음부터 재전사"))
            return
        result = verify_transcript(
            transcript_path_for(row.video), row.video.stem, outcome.duration_sec,
            audio_complete=outcome.audio_complete,
        )
        if result.ok:
            self._write_outcome_subtitles(row, outcome, subtitle_formats)
            self.failed_videos.discard(row.video)
            self._emit(("status", index, STATUS_DONE_OK))
            self._emit(
                ("log", f"완료: {row.video.name} — 세그먼트 {outcome.segment_count}개, 검증 OK")
            )
        else:
            self.failed_videos.add(row.video)
            summary = "; ".join(result.issues)
            self._emit(("status", index, f"검증 FAIL — {summary}"))
            self._emit(("log", f"검증 FAIL: {row.video.name} — {summary}"))

    def _write_outcome_subtitles(self, row: FileRow, outcome: object, subtitle_formats: tuple[str, ...]) -> None:
        """변환 성공 행 — 엔진이 준 정확한 종료 시각으로 없는 자막만 기록한다.

        자막 저장 실패는 행을 실패로 만들지 않는다 — TXT가 성공 계약의 본체다(스펙 §실패 처리).
        """
        if not subtitle_formats or not outcome.subtitle_rows:
            return
        try:
            paths = write_subtitles(row.video, outcome.subtitle_rows, subtitle_formats)
        except OSError as exc:
            self._emit(("log", f"자막 저장 실패: {row.video.name} — {exc}"))
            return
        saved = ", ".join(p.name for p in paths)
        self._emit(("log", f"자막 저장: {row.video.name} — {saved or '기존 자막 유지'}"))

    def _finish_skip_subtitles(self, row: FileRow, subtitle_formats: tuple[str, ...]) -> None:
        """완료(기존) 행 — 기존 TXT에서 자막을 생성한다(이미 있으면 건너뜀). 상태 표는 변화 없다."""
        if not subtitle_formats:
            return
        try:
            paths = generate_subtitles_from_txt(
                transcript_path_for(row.video),
                row.video,
                subtitle_formats,
                probe_duration(row.video),
            )
        except OSError as exc:
            self._emit(("log", f"자막 저장 실패: {row.video.name} — {exc}"))
            return
        if paths:
            self._emit(("log", f"자막 저장: {row.video.name} — {', '.join(p.name for p in paths)}"))
        else:
            self._emit(("log", f"자막 건너뜀(이미 존재): {row.video.name}"))

    def _on_convert_txt_files(self) -> None:
        """TXT 파일 다중 선택 — 선택한 파일만 자막으로 변환한다."""
        formats = self._subtitle_formats()
        if not formats:
            messagebox.showinfo("알림", "자막 형식(SRT/SMI)을 먼저 선택하세요.")
            return
        paths = filedialog.askopenfilenames(
            title="TXT 파일 선택", filetypes=[("TXT", "*.txt"), ("모든 파일", "*.*")]
        )
        self._start_txt_conversion([Path(p) for p in paths], formats)

    def _on_convert_txt_folder(self) -> None:
        """TXT 폴더 선택 — 폴더 안의 모든 txt를 일괄 변환한다."""
        formats = self._subtitle_formats()
        if not formats:
            messagebox.showinfo("알림", "자막 형식(SRT/SMI)을 먼저 선택하세요.")
            return
        folder = filedialog.askdirectory(title="TXT 폴더 선택")
        if not folder:
            return
        try:
            txts = collect_txts(Path(folder))
        except FileNotFoundError:
            messagebox.showerror("오류", f"폴더가 없습니다: {folder}")
            return
        if not txts:
            messagebox.showinfo("알림", "그 폴더에 txt 파일이 없습니다.")
            return
        self._start_txt_conversion(txts, formats)

    def _start_txt_conversion(self, txts: list[Path], formats: tuple[str, ...]) -> None:
        """TXT 자막 변환 기동 — 실행 중이면 로그로 안내하고 중단한다(무음 no-op 금지)."""
        if self.worker is not None:
            self._log("다른 작업 진행 중 — 종료 후 다시 시도하세요")
            return
        if not txts:
            return
        self._set_editing_enabled(False)
        for btn in (self.start_btn, self.txt_file_btn, self.txt_folder_btn):
            btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_txt_conversion, args=(txts, formats), daemon=True
        )
        self.worker.start()

    def _run_txt_conversion(self, txts: list[Path], formats: tuple[str, ...]) -> None:
        """TXT 일괄 자막 변환 — 파일별 실패는 집계만 하고 계속 진행한다(워커 스레드).

        어떤 예외가 나도 txt_done은 반드시 발행한다 — 워커 사망 시 UI가 영구 잠긴다
        (windowed exe는 stderr가 없어 조용히 사라진다 — 드롭 무반응 사고와 동일 패턴).
        """
        written = skipped = failed = 0
        try:
            for txt in txts:
                try:
                    paths = generate_subtitles_from_txt(txt, txt, formats, None)
                except OSError as exc:
                    failed += 1
                    self._emit(("log", f"자막 변환 실패: {txt.name} — {exc}"))
                    continue
                if paths:
                    written += 1
                    self._emit(("log", f"자막 변환: {txt.name} — {', '.join(p.name for p in paths)}"))
                else:
                    skipped += 1
                    self._emit(("log", f"자막 건너뜀(이미 존재 또는 세그먼트 없음): {txt.name}"))
        except Exception as exc:  # noqa: BLE001 — 비UTF-8 등 예외가 스레드를 탈출하면 안 된다
            failed += 1
            self._emit(("log", f"자막 변환 실패: {type(exc).__name__}: {exc}"))
        finally:
            self._emit(("txt_done", written, skipped, failed))

    def _finish_txt_conversion(self, written: int, skipped: int, failed: int) -> None:
        """TXT 변환 종료 — 잠금 해제 + 요약 로그(전사 배치 상태·진행 막대는 무손대)."""
        self.worker = None
        self._set_editing_enabled(True)
        for btn in (self.start_btn, self.txt_file_btn, self.txt_folder_btn):
            btn.configure(state="normal")
        self._log(f"TXT 자막 변환 완료 — 저장 {written} / 건너뜀 {skipped} / 실패 {failed}")

    # ---------- 이벤트 폴링(메인 스레드) ----------

    def _emit(self, event: tuple) -> None:
        self.ui_queue.put(event)

    def _poll_ui_queue(self) -> None:
        try:
            while True:
                self._handle_event(self.ui_queue.get_nowait())
        except queue.Empty:
            pass
        finally:
            self.root.after(POLL_MS, self._poll_ui_queue)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "status":
            _, index, text = event
            self._set_row(index, "status", text)
        elif kind == "progress":
            _, index, cur, total, elapsed = event
            self._set_progress(index, cur, total, elapsed)
        elif kind == "log":
            self._log(event[1])
        elif kind == "batch_done":
            self._finish_batch()
        elif kind == "txt_done":
            _, written, skipped, failed = event
            self._finish_txt_conversion(written, skipped, failed)

    def _set_progress(self, index: int, cur: float, total: float, elapsed: float) -> None:
        """파일별 진행 셀(% + 처리율 외삽 ETA), 전체 진행 막대, 도크 라벨을 갱신한다."""
        frac = (cur / total) if total > 0 and cur > 0 else 0.0
        eta = (elapsed / cur * (total - cur)) if cur > 0 and total > cur else 0.0
        text = f"{frac * 100:.0f}% · {format_eta(eta)}" if eta >= 1 else f"{frac * 100:.0f}%"
        self.rows[index].progress_text = text
        self.tree.set(str(index), "progress", text)
        overall = self._overall_percent(index, frac)
        self.overall_bar["value"] = overall
        overall_text = f"전체 {overall:.0f}%"
        if f"{frac * 100:.0f}%" == f"{overall:.0f}%":  # 현재 == 전체 → 중복 표기 제거
            self.dock_label.configure(text=overall_text)
        else:
            self.dock_label.configure(text=f"{overall_text} · 현재 {text}")

    def _overall_percent(self, cur_index: int, cur_frac: float) -> float:
        """전체 진행률 — 파일 수 가중(건당 1/N), 현재 파일은 진행 분수만큼 기여."""
        if not self.rows:
            return 0.0
        finished = sum(
            1
            for i, row in enumerate(self.rows)
            if i != cur_index and row.status.startswith(TERMINAL_PREFIXES)
        )
        return (finished + cur_frac) / len(self.rows) * 100.0

    def _finish_batch(self) -> None:
        self.worker = None
        self._set_editing_enabled(True)
        self.start_btn.configure(text="변환 시작", command=self._on_start)
        statuses = [row.status for row in self.rows]
        _, _, done = ui_theme.card_counts(statuses)
        failed = sum(s.startswith("실패") for s in statuses)
        invalid = sum(s.startswith(("검증 FAIL", STATUS_DONE_EXISTING_FAIL)) for s in statuses)
        if done == len(statuses):
            self.overall_bar["value"] = 100.0
        summary = f"배치 종료 — 완료 {done} / 실패 {failed} / 검증 FAIL {invalid}"
        self.dock_label.configure(text=summary)
        self._log(f"{summary} / 전체 {len(self.rows)}")

    def _on_drop(self, drop_data: str) -> None:
        """드롭 이벤트 처리 — 파싱은 tk.splitlist, 분류는 plan_drop, 추가는 기존 _add_files 계약.

        배치 실행 중에는 버튼과 동일하게 추가를 거부한다(_set_editing_enabled 계약 동일).
        추가 알림은 _add_files 로그에 일임하고, 제외가 있을 때만 별도 로그를 남긴다.
        처리 중 예외는 로그로 남기고 앱 생존을 최우선한다(스펙 §설계 실패 처리).
        """
        if self.worker is not None:
            self._log("변환 중에는 드래그 추가가 불가합니다 — 현재 배치 종료 후 다시 시도하세요")
            return
        try:
            raw_paths = self.root.tk.splitlist(drop_data)
            plan = plan_drop([Path(p) for p in raw_paths])
        except Exception as exc:  # noqa: BLE001 — 드롭 데이터는 외부 입력, 앱 생존 우선
            self._log(f"드롭 처리 오류: {type(exc).__name__}: {exc}")
            return
        self._add_files(plan.videos)
        if plan.excluded:
            self._log(f"드래그 제외: 지원하지 않는 파일 또는 빈 폴더 {len(plan.excluded)}개")

    def _log(self, message: str) -> None:
        append_app_log(message)
        self._last_log_line = message
        state_text = "접기 ▴" if self._log_expanded else "펼치기 ▾"
        self.log_summary_label.configure(text=f"로그: {message} ({state_text})")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _on_close(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            if not messagebox.askyesno("종료 확인", "변환 중입니다. 취소하고 종료할까요?"):
                return
            self.cancel_event.set()
            self.worker.join(timeout=LOAD_TIMEOUT_SEC)
        self.root.destroy()


def main() -> None:
    """GUI 진입점 — 크래시 로깅 설치 후 Tk 루프 진입."""
    install_crash_logging()
    append_app_log("앱 시작")
    root = create_root()
    TranscriberApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
