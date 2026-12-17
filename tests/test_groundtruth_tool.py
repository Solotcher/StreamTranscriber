"""P16-09 정답 검수 도구 계약 — CER·S/D/I, 층화 표본, 미검증 상태를 고정한다."""
import json

import groundtruth_tool as gt


def test_normalize_strips_punct_and_case():
    assert gt.normalize("Hello, World! 안녕하세요.") == "helloworld안녕하세요"


def test_cer_counts_sub_del_ins():
    # 참조 "가나다라", 가설 "가자다" → 1 치환(나→자) + 1 삭제(라)
    d = gt.cer_details("가나다라", "가자다")
    assert d["ref_chars"] == 4 and d["sub"] == 1 and d["del"] == 1 and d["ins"] == 0
    assert d["cer"] == 0.5


def test_cer_empty_reference_counts_all_as_insert():
    d = gt.cer_details("", "환각 텍스트")
    assert d["cer"] is None and d["ins"] == len(gt.normalize("환각 텍스트"))


def test_worksheet_roundtrip_to_score(tmp_path):
    """P1.7 편의 — worksheet CSV를 채워 score에 곧바로 사용할 수 있다."""
    import csv
    samples = {"samples": [
        {"id": "seg-000000", "start": 0.0, "end": 2.0, "class": "representative"},
        {"id": "gap-000001", "start": 10.0, "end": 12.0, "class": "silence"},
    ]}
    out_csv = tmp_path / "worksheet.csv"
    assert gt.write_worksheet(samples, out_csv) == 2
    with out_csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["text"] == "" and rows[1]["class"] == "silence"
    # 사용자가 text를 채운 상태를 흉내 — score가 CSV를 읽는지 확인
    rows[0]["text"] = "가나다"
    filled = tmp_path / "filled.csv"
    with filled.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = {"segment_list": [[0.0, 2.0, "가나다"]]}
    report = gt.score_answers(gt.read_answers(filled), result)
    assert report["quality"] == "SCORED" and report["answers"] == 1
    assert report["per_segment"][0]["cer"] == 0.0


def test_score_new_metrics_wer_propernoun_boundary(tmp_path):
    """P1.7 — WER·고유명사 정확도·경계 보존율·환각률·반복 오류율을 산출한다."""
    result = {"segment_list": [[0.0, 2.0, "가나다"], [0.5, 2.0, "가나다"],
                               [10.2, 12.4, "노이즈 환각"]]}
    answers = [
        {"id": "seg-000000", "start": 0.0, "end": 2.0, "class": "boundary",
         "text": "가나다 라마바", "proper_nouns": "크라이언스, 스타라이트"},
        {"id": "gap-000001", "start": 10.0, "end": 12.0, "class": "silence",
         "text": ""},
    ]
    report = gt.score_answers(answers, result)
    assert report["quality"] == "SCORED"
    assert report["micro_wer"] is not None and report["micro_wer"] > 0
    assert report["proper_noun_accuracy"] == 0.0  # 모델 출력에 고유명사 없음
    assert report["boundary_preservation_rate"] == 1.0  # 경계 발화 보존됨
    assert report["hallucination_rate"] == 1.0  # 무음 1건 중 환각 후보 1건
    assert report["repeat_error_rate"] == round(1 / 3, 4)  # 3세그먼트 중 반복 1건


def test_build_drafts_votes_and_agreement():
    """P1.7 검수 부담 최소화 — 모델 투표로 초벌 정답을 만들고 일치도를 표시한다."""
    samples = {"samples": [{"id": "seg-000000", "start": 0.0, "end": 2.0,
                            "class": "representative"}]}
    models = {"seg-000000": {
        "cohere": {"text": "가나다"},
        "whisper_q5_0": {"text": "가나다"},
        "whisper_f16": {"text": "가나다"},
        "qwen_1_7b": {"text": "가나다라"},
    }}
    drafts = gt.build_drafts(samples, models)
    assert drafts[0]["draft_text"] == "가나다"  # 3/4 다수
    assert drafts[0]["agreement"] == "다수 일치(3/4)"
    assert drafts[0]["confirmed"] is False  # 초벌 — 확정 아님


def test_build_drafts_full_agreement_and_split(tmp_path):
    samples = {"samples": [
        {"id": "a", "start": 0.0, "end": 1.0, "class": "representative"},
        {"id": "b", "start": 2.0, "end": 3.0, "class": "representative"},
    ]}
    models = {
        "a": {m: {"text": "완전일치"} for m in
              ("cohere", "whisper_q5_0", "whisper_f16", "qwen_1_7b")},
        "b": {"cohere": {"text": "첫해석"}, "whisper_q5_0": {"text": "둘해석"},
              "whisper_f16": {"text": "첫해석"}, "qwen_1_7b": {"text": "둘해석"}},
    }
    drafts = gt.build_drafts(samples, models)
    assert drafts[0]["agreement"] == "전체 일치(4/4)"
    assert drafts[0]["draft_text"] == "완전일치"
    assert drafts[1]["agreement"] == "분열(2/2)"
    assert drafts[1]["draft_text"] == "첫해석"  # 동률 시 whisper_f16 우선(기존 고품질 기준)


def test_score_excludes_unconfirmed_drafts():
    """사람이 확정하지 않은 초벌은 정답으로 취급하지 않는다."""
    result = {"segment_list": [[0.0, 2.0, "가나다"]]}
    answers = [
        {"id": "a", "start": 0.0, "end": 2.0, "class": "representative",
         "text": "가나다", "confirmed": True},
        {"id": "b", "start": 3.0, "end": 4.0, "class": "representative",
         "text": "초벌미확인", "confirmed": False},
    ]
    report = gt.score_answers(answers, result)
    assert report["quality"] == "SCORED"
    assert report["answers"] == 1  # 확정 1건만 계산
    assert report["unconfirmed_drafts"] == 1
    assert [d["id"] for d in report["per_segment"]] == ["a"]


def test_score_without_confirmed_field_stays_compatible():
    """confirmed 필드가 없는 기존 JSON 답안은 사람이 쓴 것으로 간주(하위 호환)."""
    result = {"segment_list": [[0.0, 2.0, "가나다"]]}
    answers = [{"id": "a", "start": 0.0, "end": 2.0,
                "class": "representative", "text": "가나다"}]
    report = gt.score_answers(answers, result)
    assert report["quality"] == "SCORED" and report["answers"] == 1
    assert report["unconfirmed_drafts"] == 0


def test_review_state_roundtrip_and_export(tmp_path):
    """검수 앱 상태 — 초벌 로드(model-comparison에서 생성)·확정·export를 검증한다."""
    import review_tool as rt
    pkg = tmp_path
    (pkg / "model-comparison.json").write_text(json.dumps({"samples": [{
        "id": "seg-000000", "start_sec": 0.0, "end_sec": 2.0,
        "class": "representative", "cohere": {"text": "가나다"},
        "whisper_q5_0": {"text": "가나다"}, "whisper_f16": {"text": "가나다라"},
        "qwen_1_7b": {"text": "가나다"}}]}), encoding="utf-8")

    state = rt.load_state(pkg)
    assert state["drafts"][0]["confirmed"] is False  # 초벌 — 미검수
    assert state["drafts"][0]["start"] == 0.0  # 비교 JSON의 시각이 samples로 전달됨
    assert state["drafts"][0]["agreement"] == "다수 일치(3/4)"

    state["drafts"][0]["draft_text"] = "가나다"
    state["drafts"][0]["confirmed"] = True
    rt.save_state(pkg, state)
    saved = json.loads((pkg / "verified-answers.json").read_text(encoding="utf-8-sig"))
    assert saved[0]["confirmed"] is True and saved[0]["text"] == "가나다"
    # 확정 답안만 채점에 반영된다
    result = {"segment_list": [[0.0, 2.0, "가나다"]]}
    report = gt.score_answers(saved, result)
    assert report["quality"] == "SCORED" and report["answers"] == 1
    assert report["unconfirmed_drafts"] == 0


def test_score_reports_timestamp_errors_and_hallucination():
    """P1.7 보강 — 시작·종료 시각 오차와 무음 구간 환각 후보를 산출한다."""
    result = {"segment_list": [[0.0, 2.0, "가나다"], [10.2, 12.4, "노이즈에서 환각"]]}
    answers = [
        {"id": "seg-000000", "start": 0.0, "end": 2.0, "class": "representative",
         "text": "가나다"},
        {"id": "gap-000001", "start": 10.0, "end": 12.0, "class": "silence",
         "text": ""},  # 무음인데 모델 텍스트 존재 → 환각 후보
    ]
    report = gt.score_answers(answers, result)
    per = report["per_segment"]
    assert per[0]["start_err_sec"] == 0.0 and per[0]["end_err_sec"] == 0.0
    assert report["hallucination_candidates"] == ["gap-000001"]
    assert per[1]["start_err_sec"] == 0.2 and per[1]["end_err_sec"] == 0.4


def test_samples_are_anonymous_and_classified():
    result = {
        "segments": [[0.0, 1.0, "짧은"], [10.0, 20.0, "일반 발화"],
                     [21.0, 30.0, "빠른 발화" * 10]],
        "chunks": [{"first": 0, "last": int(31 * gt.RATE), "status": "ok", "depth": 1}],
    }
    payload = gt.build_samples(result, per_class=2)
    ids = [s["id"] for s in payload["samples"]]
    assert all("text" not in s for s in payload["samples"])  # 익명 — 모델 텍스트 미포함
    assert payload["samples"][0]["start"] <= payload["samples"][-1]["start"]
    classes = {s["class"] for s in payload["samples"]}
    assert "recovery" in classes  # depth=1 청크 → 재분할 복구 구간 표본


def test_score_without_answers_is_not_tested():
    report = gt.score_answers([], {"segments": []})
    assert report["quality"] == "NOT_TESTED"


def test_score_micro_cer_and_missing():
    result = {"segments": [[0.0, 2.0, "가나다"], [10.0, 12.0, "잘못된발화"]]}
    answers = [
        {"id": "seg-000000", "start": 0.0, "end": 2.0, "class": "representative",
         "text": "가나다"},  # 완전 일치 → CER 0
        {"id": "seg-000001", "start": 10.0, "end": 12.0, "class": "representative",
         "text": "가나다라"},  # 모델 텍스트 불일치 → CER > 0
        {"id": "gap-000002", "start": 20.0, "end": 25.0, "class": "silence",
         "text": "실제로는 발화가 있었음"},  # 모델 출력 없음 → 발화 누락
    ]
    report = gt.score_answers(answers, result)
    assert report["quality"] == "SCORED"
    per = report["per_segment"]
    assert per[0]["cer"] == 0.0
    assert per[1]["cer"] > 0
    assert "gap-000002" in report["missing_utterances"]
    # 마이크로 CER: 누락 구간도 전부 삭제로 집계한다(표준 정의)
    assert report["micro_cer"] == round(
        sum(d["sub"] + d["del"] + d["ins"] for d in per)
        / sum(d["ref_chars"] for d in per), 4)
    assert report["cer_ci95"] is not None
