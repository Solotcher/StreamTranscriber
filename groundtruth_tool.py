"""로컬 정답 검수 도구(P16-09) — GUI 앱을 개편하지 않는 독립 CLI.

명령:
  samples <chunked-result.json> <out-samples.json> [--per-class N]
      전사 결과에서 층화 표본(무음·청크 경계·재분할 복구·짧은 발화·고밀도·대표)을
      뽑아 익명 구간 목록(id·시작·끝·클래스)을 만든다. 원문·모델 텍스트는 목록에
      넣지 않는다 — 사람이 원음을 듣고 정답을 별도 파일로 채운다.
  play <wav> <start-sec>
      기본 플레이어로 원음을 열고 구간 시작 시각을 안내한다.
  worksheet <samples.json> <out.csv>
      표본을 검수 워크시트(CSV, BOM)로 내보낸다 — text 열만 채운다.
      채운 CSV는 score 명령에 그대로 사용할 수 있다.
  score <answers.json> <chunked-result.json> <out-report.json>
      정답과 모델 세그먼트의 마이크로·구간별 CER, S/D/I, 발화 누락, 무음 구간
      텍스트(환각 후보), 반복을 산출한다. 정답이 비어 있으면 quality=NOT_TESTED.

정답 파일 형식(사람이 확인한 텍스트만 허용):
  [{"id": "seg-000123", "start": 123.4, "end": 125.6, "class": "short",
    "text": "사람이 확인한 정답"}]
"""
from __future__ import annotations

import json
import random
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

RATE = 16000
CLASSES = ("silence", "boundary", "recovery", "short", "dense", "representative")


def _segment_rows(result: dict) -> list[list]:
    """결과 JSON에서 세그먼트 행을 안전하게 꺼낸다 — segment_list 우선, 개수 필드 무시."""
    for key in ("segment_list", "segments"):
        rows = result.get(key)
        if isinstance(rows, list) and all(
                isinstance(row, (list, tuple)) and len(row) == 3 for row in rows):
            return [list(row) for row in rows]
    return []


def normalize(text: str) -> str:
    """CER용 정규화 — NFKC 후 한글·영문·숫자만 남기고 공백·문장부호를 제거한다."""
    out = []
    for ch in unicodedata.normalize("NFKC", text):
        cat = unicodedata.category(ch)
        if cat.startswith("L") or cat.startswith("N"):
            out.append(ch.lower())
    return "".join(out)


def cer_details(reference: str, hypothesis: str) -> dict:
    """정규화한 두 텍스트의 CER과 S/D/I를 반환한다. 기준 문자 수가 0이면 CER=None."""
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return {"cer": None, "sub": 0, "del": 0, "ins": len(hyp),
                "ref_chars": 0, "hyp_chars": len(hyp)}
    matcher = SequenceMatcher(None, ref, hyp, autojunk=False)
    sub = ins = dele = 0
    for _tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if _tag == "replace":
            sub += max(a2 - a1, b2 - b1)
        elif _tag == "delete":
            dele += a2 - a1
        elif _tag == "insert":
            ins += b2 - b1
    return {"cer": round((sub + dele + ins) / len(ref), 4), "sub": sub, "del": dele,
            "ins": ins, "ref_chars": len(ref), "hyp_chars": len(hyp)}


def wer_details(reference: str, hypothesis: str) -> dict:
    """단어 수준 WER과 S/D/I — 공백 분절 후 CER과 동일한 편집 거리 방식.

    기준 단어 수가 0이면 WER=None. 한국어 교착어 특성상 CER 보조 지표다.
    """
    ref_words = normalize(reference).split() or (
        [w for w in reference.split() if w.strip()])
    hyp_words = normalize(hypothesis).split() or (
        [w for w in hypothesis.split() if w.strip()])
    if not ref_words:
        return {"wer": None, "sub": 0, "del": 0, "ins": len(hyp_words),
                "ref_words": 0, "hyp_words": len(hyp_words)}
    matcher = SequenceMatcher(None, ref_words, hyp_words, autojunk=False)
    sub = ins = dele = 0
    for tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if tag == "replace":
            sub += max(a2 - a1, b2 - b1)
        elif tag == "delete":
            dele += a2 - a1
        elif tag == "insert":
            ins += b2 - b1
    return {"wer": round((sub + dele + ins) / len(ref_words), 4),
            "sub": sub, "del": dele, "ins": ins,
            "ref_words": len(ref_words), "hyp_words": len(hyp_words)}


def proper_noun_accuracy(reference: str, hypothesis: str,
                         proper_nouns: list[str] | None) -> float | None:
    """고유명사 정확도 — 사용자가 표기한 고유명사가 모델 출력에 보존된 비율.

    정답에 고유명사 표기가 없으면 None(미산출). 임의 개체명 추정을 하지 않는다.
    """
    if not proper_nouns:
        return None
    hyp = normalize(hypothesis)
    hits = sum(1 for noun in proper_nouns
               if normalize(noun) and normalize(noun) in hyp)
    return round(hits / len(proper_nouns), 4)


def _candidates(result: dict) -> dict[str, list[dict]]:
    """클래스별 후보 구간을 모은다 — 표본 선택 기준을 코드로 고정한다."""
    segments = _segment_rows(result)
    chunks = result.get("chunks", [])
    recovery_ranges = [(c["first"] / RATE, c["last"] / RATE)
                       for c in chunks if c.get("depth", 0) > 0 and c["status"] == "ok"]
    boundary_secs = sorted({round(c["first"] / RATE, 2) for c in chunks})
    picks: dict[str, list[dict]] = {name: [] for name in CLASSES}
    for index, (start, end, _text) in enumerate(segments):
        span = end - start
        near_boundary = any(abs(start - b) <= 2.0 or (start < b < end) for b in boundary_secs)
        in_recovery = any(a <= start and end <= b for a, b in recovery_ranges)
        seg = {"id": f"seg-{index:06d}", "start": round(start, 2),
               "end": round(end, 2), "class": "representative"}
        if in_recovery:
            seg["class"] = "recovery"
            picks["recovery"].append(seg)
        elif near_boundary:
            seg["class"] = "boundary"
            picks["boundary"].append(seg)
        elif span < 1.2:
            seg["class"] = "short"
            picks["short"].append(seg)
        elif span > 0 and len(_text) / span > 9:
            seg["class"] = "dense"
            picks["dense"].append(seg)
        else:
            picks["representative"].append(seg)
    # 무음: 인접 세그먼트 사이 5초 이상 갭
    cursor = 0.0
    for index, (start, end, _text) in enumerate(segments):
        if start - cursor >= 5.0:
            picks["silence"].append({"id": f"gap-{index:06d}", "start": round(cursor, 2),
                                     "end": round(start, 2), "class": "silence"})
        cursor = end
    return picks


def build_samples(result: dict, per_class: int = 4, seed: int = 20261217) -> dict:
    """층화 표본 목록 — 오류 집중(재분할·경계)과 대표 표본을 분리해 뽑는다."""
    picks = _candidates(result)
    rng = random.Random(seed)
    samples: list[dict] = []
    for name in CLASSES:
        pool = picks[name]
        rng.shuffle(pool)
        chosen = pool[:per_class]
        skipped = max(0, len(pool) - per_class)
        if skipped:
            print(f"표본 선택: {name} {len(chosen)}/{len(pool)} — 무작위(시드 {seed}), "
                  f"나머지 {skipped}개 미채택은 목록에 기록되지 않음")
        samples.extend(chosen)
    samples.sort(key=lambda s: (s["start"], s["end"]))
    return {"note": "원음을 들고 text 필드를 채워 answers.json 으로 저장하세요. "
                    "ASR 텍스트를 그대로 정답으로 쓰지 마세요.",
            "classes": list(CLASSES), "samples": samples}


def score_answers(answers: list[dict], result: dict, bootstraps: int = 1000,
                  seed: int = 20261217) -> dict:
    """정답 구간별 CER·S/D/I와 마이크로 CER, 누락·환각 후보·반복을 산출한다.

    confirmed=False(사람 미검수 초벌)는 확정 정답이 아니므로 계산에서 제외하고
    개수만 보고한다(P1.7). confirmed 필드가 없는 답안은 사람이 쓴 것으로 간주한다.
    """
    confirmed = [a for a in answers if a.get("confirmed", True)]
    unconfirmed = len(answers) - len(confirmed)
    if not confirmed:
        return {"quality": "NOT_TESTED",
                "note": "사람이 확정한 정답이 없다 — 수치 산출 불가(미검증).",
                "unconfirmed_drafts": unconfirmed}
    answers = confirmed
    segments = _segment_rows(result)

    def model_text(start: float, end: float) -> str:
        rows = [t for s, e, t in segments if s < end + 0.5 and e > start - 0.5]
        return " ".join(rows)

    details = []
    word_ops = {"sub": 0, "del": 0, "ins": 0, "ref_words": 0}
    for answer in answers:
        hyp = model_text(answer["start"], answer["end"])
        detail = cer_details(answer.get("text", ""), hyp)
        word = wer_details(answer.get("text", ""), hyp)
        if word["wer"] is not None:
            word_ops["sub"] += word["sub"]
            word_ops["del"] += word["del"]
            word_ops["ins"] += word["ins"]
            word_ops["ref_words"] += word["ref_words"]
        # 고유명사 — 정답의 proper_nouns 필드(목록 또는 쉼표 구분 문자열)
        pn = answer.get("proper_nouns") or []
        if isinstance(pn, str):
            pn = [p.strip() for p in pn.replace(",", " ").split() if p.strip()]
        pna = proper_noun_accuracy(answer.get("text", ""), hyp, pn)
        # 타임스탬프 평가 — 정답 구간과 겹치는 모델 세그먼트의 시작·종료 오차(초)
        overlaps = [(s, e) for s, e, _t in segments
                    if s < answer["end"] + 0.5 and e > answer["start"] - 0.5]
        start_err = round(overlaps[0][0] - answer["start"], 3) if overlaps else None
        end_err = round(overlaps[-1][1] - answer["end"], 3) if overlaps else None
        details.append({"id": answer["id"], "class": answer.get("class", "?"),
                        "start": answer["start"], "end": answer["end"],
                        "model": hyp, "start_err_sec": start_err,
                        "end_err_sec": end_err, "wer": word["wer"],
                        "proper_noun_accuracy": pna, **detail})
    scored = [d for d in details if d["cer"] is not None]
    ref_total = sum(d["ref_chars"] for d in scored)
    ops_total = sum(d["sub"] + d["del"] + d["ins"] for d in scored)
    micro_cer = round(ops_total / ref_total, 4) if ref_total else None
    rng = random.Random(seed)
    cers = [d["cer"] for d in scored]
    boots = []
    for _ in range(bootstraps):
        sample = [cers[rng.randrange(len(cers))] for _ in cers]
        boots.append(sum(sample) / len(sample))
    boots.sort()
    by_class: dict[str, list[float]] = {}
    for d in scored:
        by_class.setdefault(d["class"], []).append(d["cer"])
    missing = [d["id"] for d in details
               if d["cer"] is not None and d["ref_chars"] > 0 and d["hyp_chars"] == 0]
    # 환각 후보 — 무음 클래스 정답 구간에 모델 텍스트가 있으면 환각 의심(원음 대조 필요)
    silence_answers = {a["id"]: a for a in answers if a.get("class") == "silence"}
    hallucination = [d["id"] for d in details if d["id"] in silence_answers
                     and normalize(d["model"])]
    repeats = 0
    seen_norm: dict[str, int] = {}
    for _s, _e, t in segments:
        key = normalize(t)
        seen_norm[key] = seen_norm.get(key, 0) + 1
    repeats = sum(1 for _k, count in seen_norm.items() if count > 1)
    # P1.7 신규 지표 — 정의를 코드로 고정한다.
    boundary_scored = [d for d in details if d["class"] == "boundary"
                       and d["ref_chars"] > 0]
    boundary_rate = (round(sum(1 for d in boundary_scored if d["hyp_chars"] > 0)
                           / len(boundary_scored), 4) if boundary_scored else None)
    silence_total = sum(1 for a in answers if a.get("class") == "silence")
    pna_values = [d["proper_noun_accuracy"] for d in details
                  if d.get("proper_noun_accuracy") is not None]
    return {
        "quality": "SCORED",
        "answers": len(answers),
        "unconfirmed_drafts": unconfirmed,
        "micro_cer": micro_cer,
        "micro_wer": (round((word_ops["sub"] + word_ops["del"] + word_ops["ins"])
                            / word_ops["ref_words"], 4)
                      if word_ops["ref_words"] else None),
        "proper_noun_accuracy": (round(sum(pna_values) / len(pna_values), 4)
                                 if pna_values else None),
        "boundary_preservation_rate": boundary_rate,
        "hallucination_rate": (round(len(hallucination) / silence_total, 4)
                               if silence_total else None),
        "repeat_error_rate": (round(repeats / max(1, len(segments)), 4)
                              if segments else None),
        "sub_del_ins": {"sub": sum(d["sub"] for d in scored),
                        "del": sum(d["del"] for d in scored),
                        "ins": sum(d["ins"] for d in scored)},
        "cer_by_class": {k: round(sum(v) / len(v), 4) for k, v in sorted(by_class.items())},
        "cer_ci95": [round(boots[len(boots) // 20], 4), round(boots[-len(boots) // 20 - 1], 4)]
        if len(boots) >= 20 else None,
        "missing_utterances": missing,
        "hallucination_candidates": hallucination,
        "repeated_texts": repeats,
        "per_segment": details,
    }


TIE_PRIORITY = ("whisper_f16", "cohere", "whisper_q5_0", "qwen_1_7b")


def build_drafts(samples: dict, models: dict) -> list[dict]:
    """모델 교차 투표로 초벌 정답 후보를 만든다 — confirmed=False(사람 미검수).

    사용 가능한 모델 출력을 정규화해 투표하고, 최다 득표 안을 초벌로 둔다.
    동률 시 whisper_f16(기존 고품질 기준)을 우선한다. 초벌은 확정 정답이 아니며,
    사람이 확인·수정해 confirmed=True가 되어야 채점에 계산된다.
    """
    rows = samples.get("samples", []) if isinstance(samples, dict) else samples
    drafts = []
    for row in rows:
        mid = row["id"]
        model_out = models.get(mid, {})
        votes: dict[str, list[tuple[str, str]]] = {}
        for mname in ("cohere", "whisper_q5_0", "whisper_f16", "qwen_1_7b"):
            text = (model_out.get(mname) or {}).get("text", "")
            if normalize(text):
                votes.setdefault(normalize(text), []).append((mname, text.strip()))
        if not votes:
            drafts.append({**row, "draft_text": "", "agreement": "전체 무출력",
                           "confirmed": False, "models": model_out})
            continue
        best_norm = max(votes, key=lambda k: len(votes[k]))
        top = len(votes[best_norm])
        total = sum(len(v) for v in votes.values())
        best_text = votes[best_norm][0][1]
        tied_groups = sorted((len(v) for v in votes.values()), reverse=True)
        if top == total:
            agreement = f"전체 일치({total}/{total})"
        elif len(tied_groups) > 1 and tied_groups[1] == top:
            agreement = f"분열({top}/{tied_groups[1]})"
            for pri in TIE_PRIORITY:
                hit = [pair for pair in votes[best_norm] if pair[0] == pri]
                if hit:
                    best_text = hit[0][1]
                    break
        else:
            agreement = f"다수 일치({top}/{total})"
        drafts.append({**row, "draft_text": best_text, "agreement": agreement,
                       "confirmed": False, "models": model_out})
    return drafts


def read_answers(path: Path) -> list[dict]:
    """정답 파일 로드 — JSON 또는 worksheet CSV(빈 text 행 제외)."""
    if path.suffix.lower() == ".csv":
        import csv
        with path.open(encoding="utf-8-sig", newline="") as fh:
            return [{"id": row["id"], "start": float(row["start_sec"]),
                     "end": float(row["end_sec"]), "class": row["class"],
                     "text": row["text"].strip()}
                    for row in csv.DictReader(fh) if row["text"].strip()]
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_worksheet(samples: dict, out_csv: Path) -> int:
    """검수 워크시트(CSV) — id·시작·끝·클래스·재생 안내·빈 정답 열.

    사용자가 엑셀 등에서 text 열만 채워 answers.json 변환 없이 score에 쓸 수 있게
    UTF-8 BOM CSV로 저장한다. 반환값은 행 수.
    """
    rows = samples.get("samples", []) if isinstance(samples, dict) else samples
    lines = ["id,start_sec,end_sec,class,play,text"]
    for row in rows:
        play = f"python groundtruth_tool.py play <wav> {row['start']}"
        fields = [row["id"], str(row["start"]), str(row["end"]), row["class"], play, ""]
        lines.append(",".join(fields))
    # BOM — Excel의 UTF-8 CSV 인식용
    out_csv.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return len(rows)


def main(argv: list[str]) -> int:
    # Windows 콘솔(cp949)에서 한글·특수문자 출력이 깨지지 않게 한다.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(argv) < 3:
        print(__doc__)
        return 2
    command = argv[1]
    if command == "samples":
        result = json.loads(Path(argv[2]).read_text(encoding="utf-8-sig"))
        per_class = int(argv[4]) if len(argv) > 4 and argv[3] == "--per-class" else 4
        payload = build_samples(result, per_class=per_class)
        Path(argv[3] if len(argv) > 3 else "groundtruth-samples.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"표본 {len(payload['samples'])}개 저장")
        return 0
    if command == "worksheet":
        samples = json.loads(Path(argv[2]).read_text(encoding="utf-8-sig"))
        rows = write_worksheet(samples, Path(argv[3]))
        print(f"워크시트 {rows}행 저장: {argv[3]} — text 열만 채워 score에 사용")
        return 0
    if command == "play":
        import os
        os.startfile(argv[2])  # noqa: S606 — 기본 플레이어, 로컬 전용
        print(f"플레이어에서 {float(argv[3]):.2f}초로 이동하세요.")
        return 0
    if command == "score":
        # worksheet로 채운 CSV도 곧바로 채점 — 별도 변환 단계 없이 검수 완결.
        answers = read_answers(Path(argv[2]))
        result = json.loads(Path(argv[3]).read_text(encoding="utf-8-sig"))
        report = score_answers(answers, result)
        Path(argv[4]).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in report.items() if k != "per_segment"},
                         ensure_ascii=False, indent=2))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
