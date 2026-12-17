"""P16-09 정답 검수 도구 계약 — CER·S/D/I, 층화 표본, 미검증 상태를 고정한다."""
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
