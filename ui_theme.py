"""스튜디오 테마 — 토큰·상태 분류·카드 카운트 (스펙 §7 값의 단일 소스).

UI 코드는 색상 hex를 하드코딩하지 않고 이 모듈의 토큰을 경유한다.
ttkbootstrap 관련 임포트는 Tk 루트가 필요한 함수 내부로 한정한다(순수 로직 테스트 호환).
"""

from __future__ import annotations

THEME_DARK = "studio-dark"
THEME_LIGHT = "latte-light"  # family "latte"의 light 변형 — latte 앵커(§7 라이트 열)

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


# ---------- ttkbootstrap 테마 등록/전환 (Task 2) ----------
#
# Ruling(계획 대비 편차): ttkbootstrap Theme API는 앵커(primary 등)를 한 패밀리의
# 라이트/다크 모드가 공유하고 배경/전경만 모드별로 받는다(공식 문서 원문).
# mocha와 latte는 앵커 자체가 다르므로 패밀리 2개를 등록한다:
#   - family "studio" → studio-dark 사용 (mocha 앵커 + mocha 표면)
#   - family "latte"  → latte-light 사용 (latte 앵커 + latte 표면)
# 전환은 Style.theme_use로 교차 패밀리 전환 — 루트 클래스 무관(계획의
# "App.toggle_theme 우선"보다 보편적). 잘못되면: 테마명이 관례와 달라질 뿐
# 동작은 동일.

_families_registered = False


def _style_for(root):
    """현재 루트에 바인딩된 ttkbootstrap Style을 반환한다.

    Ruling: 2.x Style은 프로세스 싱글턴이지만 루트 파괴 시 None으로 초기화된다
    (실측: destroy 후 get_instance() → None). 루트가 교체되면 죽은 인터프리터
    참조를 막기 위해 리셋한다. 잘못되면: 다중 루트를 동시에 쓰는 시나리오에서
    마지막 루트 기준으로 동작.
    """
    import tkinter as tk

    import ttkbootstrap as ttkb

    instance = ttkb.Style.get_instance()
    if instance is not None and getattr(instance, "master", None) is not root:
        ttkb.Style.instance = None
    try:
        style = ttkb.Style()
    except tk.TclError:
        # 2026-11-19 실증 환경 결함 — 백신·인덱서가 Tk 라이브러리 파일을 일시적으로
        # 읽지 못해("couldn't read file ... no such file or directory") Style 초기화가
        # 실패한다. 곧 다시 읽히므로 1회 재시도로 흡수한다(정적 결함은 재시도로 안 낫는다).
        # engine.py는 인스턴스를 먼저 등록하고 초기화하므로, 독이 된 싱글턴을 비우지
        # 않으면 재시도가 조기 반환으로 무효화된다(리뷰 지적).
        ttkb.Style.instance = None
        style = ttkb.Style()
    _register_families(style)
    return style


def _register_families(style) -> None:
    """studio/latte 패밀리를 Style 인스턴스에 등록한다 (멱등).

    Ruling: 테마 정의는 Style 인스턴스별로 저장되고 싱글턴은 루트 수명을 따르므로,
    전역 플래그 대신 "현재 인스턴스에 두 테마가 존재하는가"로 검사한다.
    `Theme.register()`의 defer 큐잉을 우회해 업스트림 `Theme._register`와 동일한
    동기 경로(`to_definitions()` + `register_theme()`)를 쓴다. 잘못되면:
    테마 정의 누락 시 "not a valid theme" — 이 함수가 유일 등록점.
    """
    import ttkbootstrap as ttkb

    existing = set(style.theme_names())
    if {THEME_DARK, THEME_LIGHT} <= existing:
        return
    d = STUDIO_TOKENS["dark"]
    l = STUDIO_TOKENS["light"]
    families = (
        ttkb.Theme(
            name="studio",
            primary=d["primary"],
            success=d["success"],
            info=d["primary"],
            warning=d["warning"],
            danger=d["danger"],
            light=dict(background=l["bg"], foreground=l["fg"]),
            dark=dict(background=d["bg"], foreground=d["fg"]),
        ),
        ttkb.Theme(
            name="latte",
            primary=l["primary"],
            success=l["success"],
            info=l["primary"],
            warning=l["warning"],
            danger=l["danger"],
            light=dict(background=l["bg"], foreground=l["fg"]),
            dark=dict(background=l["bg"], foreground=l["fg"]),
        ),
    )
    for family in families:
        for definition in family.to_definitions():
            style.register_theme(definition)


def _current_theme(root) -> str:
    return str(root.tk.call("ttk::style", "theme", "use"))


def ensure_studio_style(root) -> str:
    """루트에 studio 테마를 보장한다 — 미등록 시 등록, 비-studio 테마면 dark 적용.

    임의 루트 클래스(plain tk.Tk·TkinterDnD.Tk 포함)에서도 작동한다.
    """
    style = _style_for(root)
    current = _current_theme(root)
    if current not in (THEME_DARK, THEME_LIGHT):
        style.theme_use(THEME_DARK)
        current = THEME_DARK
    apply_widget_tokens(root)
    return current


def current_tokens(root) -> dict[str, str]:
    """현재 적용 테마의 토큰 세트 — studio-dark면 dark(mocha), 아니면 light(latte)."""
    return STUDIO_TOKENS["light"] if _current_theme(root) == THEME_LIGHT else STUDIO_TOKENS["dark"]


def apply_widget_tokens(root) -> None:
    """Treeview·Heading·Progressbar를 현재 테마 토큰으로 강제 적용한다 — 감사 결함급.

    패밀리 등록만으로는 이 위젯들이 기본 스타일로 남아 다크에서 흰 본문·밝은 채움이 나온다.
    토글 후에도 반드시 다시 호출된다(호출 경로: ensure_studio_style·toggle_studio_theme).
    """
    t = current_tokens(root)
    style = _style_for(root)
    style.configure("Treeview", background=t["surface"], fieldbackground=t["surface"], foreground=t["fg"])
    style.configure("Treeview.Heading", background=t["bg"], foreground=t["fg"])
    style.configure(
        "Horizontal.TProgressbar",
        troughcolor=t["bg"],
        background=t["primary"],
        bordercolor=t["bg"],
        lightcolor=t["primary"],
        darkcolor=t["primary"],
    )


def toggle_studio_theme(root) -> str:
    """studio-dark ↔ latte-light 전환 — 새 테마명을 반환한다."""
    style = _style_for(root)
    new = THEME_LIGHT if _current_theme(root) == THEME_DARK else THEME_DARK
    style.theme_use(new)
    apply_widget_tokens(root)
    return new
