"""스튜디오 테마 — 토큰·상태 분류·카드 카운트 (스펙 §7 값의 단일 소스).

UI 코드는 색상 hex를 하드코딩하지 않고 이 모듈의 토큰을 경유한다.
ttkbootstrap 관련 임포트는 Tk 루트가 필요한 함수 내부로 한정한다(순수 로직 테스트 호환).
"""

from __future__ import annotations

THEME_DARK = "studio-dark"
THEME_LIGHT = "studio-light"

# 스펙 §7 토큰 표 — dark(mocha) / light(latte)
STUDIO_TOKENS: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#1E1E2E",
        "surface": "#181825",
        "surface2": "#313244",
        "border": "#45475A",
        "fg": "#CDD6F4",
        "muted": "#A6ADC8",
        "dim": "#6C7086",
        "primary": "#89B4FA",
        "primaryFg": "#1E1E2E",
        "success": "#A6E3A1",
        "warning": "#F9E2AF",
        "danger": "#F38BA8",
    },
    "light": {
        "bg": "#EFF1F5",
        "surface": "#E6E9EF",
        "surface2": "#CCD0DA",
        "border": "#BCC0CC",
        "fg": "#4C4F69",
        "muted": "#6C6F85",
        "dim": "#9CA0B0",
        "primary": "#1E66F5",
        "primaryFg": "#FFFFFF",
        "success": "#40A02B",
        "warning": "#DF8E1D",
        "danger": "#D20F39",
    },
}

# 큐 행 상태 → 태그 클래스 (스펙 §8: 행 배경은 surface 유지, 전경색만 상태색)


def classify_status(status: str) -> str:
    """gui_app 행 상태 문자열을 5개 태그 클래스로 분류한다.

    규칙(순서 중요): `완료(기존·검증FAIL)` 접두를 `완료(기존)`보다 먼저 검사한다.
    """
    if status.startswith("완료(기존·검증FAIL") or status.startswith("검증 FAIL") or status.startswith("실패"):
        return "fail"
    if status == "대기":
        return "pending"
    if status.startswith("변환 중"):
        return "running"
    if status.startswith("취소"):
        return "cancelled"
    if status.startswith("완료"):
        return "done"
    return "pending"


def card_counts(statuses: list[str]) -> tuple[int, int, int]:
    """상태 요약 카드 3개 카운트 — (대기, 변환중, 완료·OK).

    완료·OK = `완료(기존)` + `완료 + 검증 OK` (스펙 §5 사용자 결정 — 과거 완료
    폴더를 열어도 카드가 0으로 보이지 않는다). FAIL·실패·취소는 카드에 세지 않는다.
    """
    pending = sum(1 for s in statuses if s == "대기")
    running = sum(1 for s in statuses if s.startswith("변환 중"))
    done_ok = sum(1 for s in statuses if s in ("완료(기존)", "완료 + 검증 OK"))
    return (pending, running, done_ok)
