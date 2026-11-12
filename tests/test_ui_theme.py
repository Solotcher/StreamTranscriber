"""ui_theme 계약 — 스펙 §7 토큰, 상태 분류, 카드 카운트(기존 포함)."""

import ui_theme
from gui_app import (
    STATUS_CANCELLED,
    STATUS_DONE_EXISTING,
    STATUS_DONE_EXISTING_FAIL,
    STATUS_DONE_OK,
    STATUS_PENDING,
    STATUS_RUNNING,
)


def test_studio_tokens_match_spec():
    assert ui_theme.STUDIO_TOKENS["dark"]["primary"] == "#89B4FA"
    assert ui_theme.STUDIO_TOKENS["dark"]["bg"] == "#1E1E2E"
    assert ui_theme.STUDIO_TOKENS["light"]["bg"] == "#EFF1F5"
    assert ui_theme.STUDIO_TOKENS["light"]["primaryFg"] == "#FFFFFF"
    assert set(ui_theme.STUDIO_TOKENS["dark"]) == set(ui_theme.STUDIO_TOKENS["light"])


def test_classify_status_maps_all_row_states():
    assert ui_theme.classify_status(STATUS_RUNNING) == "running"
    assert ui_theme.classify_status(STATUS_PENDING) == "pending"
    assert ui_theme.classify_status(STATUS_DONE_EXISTING) == "done"
    assert ui_theme.classify_status(STATUS_DONE_OK) == "done"
    assert ui_theme.classify_status("검증 FAIL — 세그먼트 수 불일치") == "fail"
    assert ui_theme.classify_status(STATUS_DONE_EXISTING_FAIL) == "fail"
    assert ui_theme.classify_status("실패(GPU 오류: x)") == "fail"
    assert ui_theme.classify_status(STATUS_CANCELLED) == "cancelled"


def test_card_counts_includes_existing_done():
    statuses = [
        STATUS_PENDING,
        STATUS_RUNNING,
        STATUS_DONE_EXISTING,
        STATUS_DONE_OK,
        "검증 FAIL — x",
    ]
    assert ui_theme.card_counts(statuses) == (1, 1, 2)
