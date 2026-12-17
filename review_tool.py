"""로컬 검수 도구(P1.7) — 음성 재생 + 초벌 정답 확인·수정 + 확정.

부담 최소화 흐름: 모델 교차 전사 → 초벌 정답 자동 작성 → 사용자는 클립을 들고
틀린 부분만 수정 → 구간별 "확정" → 저장. 사람이 확정하지 않은 초벌은 채점에서
정답으로 취급되지 않는다(groundtruth_tool.score_answers 계약).

사용:
  python review_tool.py <패키지-디렉터리>
  예: python review_tool.py C:\\Users\\User\\st-exp\\review-package-2h05m
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))
import groundtruth_tool as gt  # noqa: E402

MODEL_ORDER = ("cohere", "whisper_q5_0", "whisper_f16", "qwen_1_7b")
MODEL_LABELS = {"cohere": "Cohere 2 Q8_0", "whisper_q5_0": "Whisper Q5_0",
                "whisper_f16": "Whisper FP16", "qwen_1_7b": "Qwen3-ASR 1.7B"}


def load_state(package_dir: Path) -> dict:
    """초벌 답안 상태를 로드한다 — 없으면 model-comparison에서 즉석 생성."""
    state_path = package_dir / "review-state.json"
    if state_path.exists():
        return json.loads(state_path.read_text(encoding="utf-8-sig"))
    comparison = json.loads((package_dir / "model-comparison.json").read_text(
        encoding="utf-8-sig"))
    # 비교 JSON의 표본 행(id·시각·클래스)이 곧 samples다 — 별도 파일 불필요.
    samples = {"samples": [{"id": s["id"], "start": s["start_sec"],
                            "end": s["end_sec"], "class": s["class"]}
                           for s in comparison["samples"]]}
    models = {s["id"]: s for s in comparison["samples"]}
    drafts = gt.build_drafts(samples, models)
    return {"package": str(package_dir), "drafts": drafts}


def save_state(package_dir: Path, state: dict) -> Path:
    path = package_dir / "review-state.json"
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    # 확정 답안을 채점용 JSON으로도 내보낸다 — score 명령에 바로 사용.
    answers = [{"id": d["id"], "start": d["start"], "end": d["end"],
                "class": d["class"], "text": d["draft_text"],
                "confirmed": d["confirmed"],
                "proper_nouns": d.get("proper_nouns", "")}
               for d in state["drafts"]]
    (package_dir / "verified-answers.json").write_text(
        json.dumps(answers, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def run_app(package_dir: Path) -> None:  # pragma: no cover - GUI 수동 검수용
    import tkinter as tk
    import winsound
    from tkinter import ttk

    state = load_state(package_dir)
    drafts = state["drafts"]

    root = tk.Tk()
    root.title(f"검수 도구 — 확정 0/{len(drafts)}")
    root.geometry("1000x640")

    listbox = tk.Listbox(root, width=52, font=("맑은 고딕", 10))
    listbox.pack(side="left", fill="y", padx=4, pady=4)

    right = ttk.Frame(root)
    right.pack(side="left", fill="both", expand=True)

    play_frame = ttk.Frame(right)
    play_frame.pack(fill="x", padx=4, pady=2)
    info_var = tk.StringVar()
    ttk.Label(play_frame, textvariable=info_var).pack(side="left")
    current = {"index": 0}

    def refresh_list():
        listbox.delete(0, tk.END)
        for i, d in enumerate(drafts):
            mark = "✔" if d["confirmed"] else "□"
            listbox.insert(i, f"{mark} {d['id']}  [{d['class']}]  {d['agreement']}")
        confirmed = sum(1 for d in drafts if d["confirmed"])
        root.title(f"검수 도구 — 확정 {confirmed}/{len(drafts)}")

    def play_clip():
        d = drafts[current["index"]]
        clip = package_dir / "clips" / f"{d['id']}.wav"
        if clip.exists():
            winsound.PlaySound(str(clip), winsound.SND_FILENAME | winsound.SND_ASYNC)

    def stop_clip():
        winsound.PlaySound(None, winsound.SND_PURGE)

    ttk.Button(play_frame, text="▶ 재생", command=play_clip).pack(side="left", padx=2)
    ttk.Button(play_frame, text="■ 정지", command=stop_clip).pack(side="left", padx=2)

    ttk.Label(right, text="초벌 정답(수정 가능) — 들은 내용과 다르면 고치세요").pack(
        anchor="w", padx=4)
    draft_box = tk.Text(right, height=6, font=("맑은 고딕", 11))
    draft_box.pack(fill="x", padx=4)

    ttk.Label(right, text="모델 참고(초벌 근거) — 정답 작성 후 대조용").pack(
        anchor="w", padx=4, pady=(6, 0))
    model_box = tk.Text(right, height=10, font=("맑은 고딕", 9),
                        state="disabled", background="#f4f4f4")
    model_box.pack(fill="both", expand=True, padx=4)

    def show(index: int):
        current["index"] = index
        d = drafts[index]
        info_var.set(f"{d['id']}  {d['start']}~{d['end']}초  [{d['class']}]  "
                     f"{d['agreement']}")
        draft_box.delete("1.0", "end")
        draft_box.insert("1.0", d["draft_text"])
        model_box.config(state="normal")
        model_box.delete("1.0", "end")
        for name in MODEL_ORDER:
            out = (d.get("models") or {}).get(name) or {}
            label = MODEL_LABELS[name]
            model_box.insert("end", f"[{label}]\n{out.get('text', out.get('error', '(없음)'))}\n\n")
        model_box.config(state="disabled")
        listbox.selection_clear(0, tk.END)
        listbox.selection_set(index)

    def confirm():
        d = drafts[current["index"]]
        d["draft_text"] = draft_box.get("1.0", "end").strip()
        d["confirmed"] = True
        save_state(package_dir, state)
        refresh_list()
        listbox.selection_set(current["index"])

    def unconfirm():
        d = drafts[current["index"]]
        d["draft_text"] = draft_box.get("1.0", "end").strip()
        d["confirmed"] = False
        save_state(package_dir, state)
        refresh_list()

    btns = ttk.Frame(right)
    btns.pack(fill="x", padx=4, pady=4)
    ttk.Button(btns, text="✔ 이 구간 확정", command=confirm).pack(side="left", padx=2)
    ttk.Button(btns, text="확정 취소", command=unconfirm).pack(side="left", padx=2)
    ttk.Button(btns, text="저장", command=lambda: save_state(package_dir, state)).pack(
        side="left", padx=2)

    listbox.bind("<<ListboxSelect>>", lambda _e: show(listbox.curselection()[0])
                 if listbox.curselection() else None)

    refresh_list()
    show(0)
    root.mainloop()


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    package = Path(argv[1])
    if len(argv) > 2 and argv[2] == "--export":
        state = load_state(package)
        print(json.dumps(save_state(package, state), ensure_ascii=False))
        return 0
    run_app(package)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
