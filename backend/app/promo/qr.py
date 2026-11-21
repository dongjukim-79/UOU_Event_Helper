"""모집 QR(docs/stage4-design.md 2-4, 6-4 — 자산(S) 갈래).

- segno 1.6.6, 오류 정정 M, `boost_error=False`(주소 길이로 판·모듈 수가 정해지게), 흰 여백 4모듈.
- 결과는 인라인 SVG 하나: 흰 바탕 사각형 1개 + 어두운 모듈을 가로 줄 단위 사각형으로 모은 경로 1개.
  `width/height` 없이 viewBox만 둬서 틀 CSS가 크기를 정한다. 흰 여백까지 SVG 안에 그려 초록 바탕에서도
  여백이 사라지지 않는다(실측: 초록 바탕 여백 0은 한 번도 읽히지 않음, render-probe.md 5-3).
- `data-qr-modules`·`data-qr-border`를 달아 측정 스크립트가 모듈 화소를 셀 수 있게 한다.

크기 하한(2-4, 모두 추정·설정값): 판형 qr_min(여백 제외 한 변) — A4 30mm·A3 35mm·X배너 100mm·현수막 300mm·
화면 짧은 변의 30%. 화면 판형(px)은 모듈 6px(PromoSettings.qr_min_module_px)도 함께 하한이다.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

import segno

from app.contracts import Finding, PromoFormat, PromoSettings

ERROR_LEVEL = "M"
DEFAULT_BORDER = 4
MIN_BORDER = 2           # 여백 2모듈 미만은 오류(6-4)
LONG_URL = 100           # 이보다 길면 '단축 주소를 쓰세요'(정보)
# 5단계(docs/stage5-design.md 질문 30): 이 앱 웹 앱 주소는 단축 주소를 권하지 않고 QR 한 변을 모듈 크기 하한으로
# 키운다. 하한 = 판형 최소 한 변 ÷ 4단계 기준 모듈 수(긴 구글폼 주소 v6-M 41모듈) — A4 30/41 ≈ 0.73mm,
# A3 35/41 ≈ 0.85mm. 판독 거리 실측 전이라 (추정)이다
BASE_MODULES = 41
# 이 앱 웹 앱 주소의 p 값 중 홍보물에 실으면 안 되는 것(R12): 서명·현장 토큰. 관리 열쇠·개인 링크 서명도
TOKEN_ACCESS = frozenset({"s", "k"})


class QrError(ValueError):
    """QR을 만들 수 없는 주소(http(s) 아님·빈 값·너무 김)."""


class QrTokenError(QrError):
    """홍보물 QR에 서명·현장 토큰(또는 관리 열쇠·개인 링크) 주소(422 qr_token, R12)."""


def app_webapp_access(url: str | None) -> str | None:
    """이 앱의 Apps Script 웹 앱 주소면 그 종류를 돌려준다: 'a'·'s'·'k'·'v'·'i'(공개 토큰 p — i는 행사 소개,
    docs/event-page-design.md 6-4), 'personal'(개인 링크 r·s),
    'key'(주소에 key), 'bare'(매개변수 없음·그 밖). 웹 앱 주소가 아니면 None."""
    from urllib.parse import parse_qs

    from app.attendee.webapp import classify_url   # promo → attendee는 이 함수만 늦게 부른다
    u = (url or "").strip()
    if not u:
        return None
    try:
        parts = urlsplit(u)
        base = f"{parts.scheme}://{parts.netloc}{parts.path}"
        q = parse_qs(parts.query, keep_blank_values=True)
    except ValueError:
        return None
    if classify_url(base) not in ("exec", "workspace"):
        return None
    if "key" in q:
        return "key"
    if "r" in q or "s" in q:
        return "personal"
    p = (q.get("p") or [""])[0]
    return p if p in ("a", "s", "k", "v", "i") else "bare"


def check_token_url(url: str | None) -> None:
    """서명·현장 토큰·관리 열쇠·개인 링크가 든 이 앱 주소면 QrTokenError(포스터·슬라이드 QR 저장 때, R12)."""
    kind = app_webapp_access(url)
    if kind in TOKEN_ACCESS or kind in ("key", "personal"):
        raise QrTokenError("서명·현장 접수 주소(또는 관리 열쇠·개인 서명 링크)는 홍보물 QR에 넣을 수 없습니다. "
                           "모집 페이지 주소를 쓰세요.")


@dataclass(frozen=True)
class QrSvg:
    url: str
    svg: str
    version: int
    modules: int          # 여백 제외 한 변 모듈 수
    border: int

    @property
    def total(self) -> int:
        """여백 포함 한 변 모듈 수(SVG viewBox 한 변)."""
        return self.modules + 2 * self.border


def check_url(url: str | None) -> str:
    """http(s) 절대 주소만(6-4 '주소가 http(s)가 아님' 오류). 앞뒤 공백은 지운다."""
    u = (url or "").strip()
    if not u:
        raise QrError("모집 QR 주소가 비어 있습니다.")
    if any(ch.isspace() for ch in u):
        raise QrError("모집 QR 주소에 공백이 있습니다.")
    parts = urlsplit(u)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise QrError("모집 QR 주소는 http:// 또는 https://로 시작해야 합니다.")
    return u


def make_qr(url: str, *, border: int = DEFAULT_BORDER) -> QrSvg:
    """주소 → QR SVG. 같은 주소는 언제나 같은 판·같은 SVG(boost_error=False, 마스크는 segno 자동 — 결정적)."""
    u = check_url(url)
    if border < 0:
        raise QrError("QR 여백은 0 이상이어야 합니다.")
    try:
        q = segno.make_qr(u, error=ERROR_LEVEL.lower(), boost_error=False)
    except segno.DataOverflowError as e:   # pragma: no cover - 수천 자 주소
        raise QrError("모집 QR 주소가 너무 깁니다. 단축 주소를 쓰세요.") from e
    n = q.symbol_size(border=0)[0]
    total = n + 2 * border
    parts: list[str] = []
    for y, row in enumerate(q.matrix):
        x = 0
        while x < n:
            if row[x]:
                s = x
                while x < n and row[x]:
                    x += 1
                parts.append(f"M{s + border} {y + border}h{x - s}v1h-{x - s}z")
            else:
                x += 1
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
           f'shape-rendering="crispEdges" role="img" aria-label="모집 QR" '
           f'data-qr-version="{q.version}" data-qr-modules="{n}" data-qr-border="{border}">'
           f'<rect width="{total}" height="{total}" fill="#FFFFFF"/>'
           f'<path fill="#000000" d="{"".join(parts)}"/></svg>')
    return QrSvg(url=u, svg=svg, version=int(q.version), modules=n, border=border)


# ---- 크기 하한 ---------------------------------------------------------------------------

def module_min(fmt: PromoFormat) -> float:
    """이 앱 웹 앱 주소 QR의 모듈 크기 하한(판형 단위, 질문 30)."""
    return float(fmt.qr_min) / BASE_MODULES


def min_side(fmt: PromoFormat, modules: int, settings: PromoSettings | None = None, url: str | None = None) -> float:
    """여백 제외 최소 한 변(판형 단위). 화면 판형은 모듈 하한(qr_min_module_px)과 큰 쪽.
    url이 이 앱 웹 앱 주소면 mm 판형도 모듈 크기 하한(module_min)과 큰 쪽(5단계 질문 30)."""
    side = float(fmt.qr_min)
    if fmt.unit == "px":
        mod_px = (settings or PromoSettings()).qr_min_module_px
        side = max(side, modules * mod_px)
    elif url is not None and app_webapp_access(url) is not None:
        side = max(side, modules * module_min(fmt))
    return side


def box_side(fmt: PromoFormat, qr: QrSvg, settings: PromoSettings | None = None) -> float:
    """틀이 잡을 QR 상자 한 변(흰 여백 포함, 판형 단위) — 여백 제외 한 변이 min_side가 되게."""
    return min_side(fmt, qr.modules, settings, qr.url) * qr.total / qr.modules


def box_side_css(fmt: PromoFormat, qr: QrSvg, settings: PromoSettings | None = None) -> str:
    v = box_side(fmt, qr, settings)
    # 반올림으로 하한 밑으로 내려가지 않게 올림(0.01 단위)
    v = int(v * 100 + 0.999) / 100
    return f"{v:g}{fmt.unit}"


# ---- 검사(6-4 'QR') ----------------------------------------------------------------------

def _f(level: str, message: str, excerpt: str = "") -> Finding:
    return Finding(level=level, kind="QR", message=message, excerpt=excerpt[:80])  # type: ignore[arg-type]


def url_findings(url: str | None) -> list[Finding]:
    """주소만 보고 내는 알림: 비면 '모집 QR 없음'(정보), http(s) 아님(오류), 100자 초과(정보)."""
    if not (url or "").strip():
        return [_f("정보", "모집 QR 주소가 없어 QR 자리를 빼고 신청 방법 줄만 남깁니다.")]
    try:
        u = check_url(url)
    except QrError as e:
        return [_f("오류", str(e), (url or "").strip())]
    access = app_webapp_access(u)
    if access is not None:
        # 5단계: 이 앱 웹 앱 주소 — 토큰 든 주소는 오류(R12, 값은 발췌에 넣지 않음), 모집 주소는 모듈 크기 하한 안내
        if access in TOKEN_ACCESS or access in ("key", "personal"):
            return [Finding(level="오류", kind="QR 토큰",
                            message="서명·현장 접수 주소(또는 관리 열쇠·개인 서명 링크)는 홍보물 QR에 넣을 수 없습니다.")]
        q = make_qr(u)
        what = "소개 페이지" if access == "i" else "모집 페이지"
        return [_f("정보", f"이 앱 {what} 주소({len(u)}자, {q.modules}모듈)입니다. QR 한 변을 "
                         f"모듈 크기 하한(A4 {30 / BASE_MODULES:.2f}mm·A3 {35 / BASE_MODULES:.2f}mm 기준)으로 키웁니다.")]
    if len(u) > LONG_URL:
        return [_f("정보", f"주소가 {len(u)}자라 QR이 촘촘해집니다. forms.gle 같은 단축 주소를 쓰세요.", u)]
    return []


def measure_findings(fmt: PromoFormat, *, modules: int, border: int, side: float | None,
                     settings: PromoSettings | None = None) -> list[Finding]:
    """렌더에서 잰 QR(여백 제외 한 변 side, 판형 단위)을 하한과 견준다.

    - 흰 여백 < 2모듈: 오류(여백 0은 실측 판독 실패)
    - 한 변 < 판형 최소, 화면 판형 모듈 < 6px: 주의
    """
    out: list[Finding] = []
    if border < MIN_BORDER:
        out.append(_f("오류", f"QR 흰 여백이 {border}모듈입니다. {MIN_BORDER}모듈 이상이어야 읽힙니다."))
    if side is None:
        return out
    need = float(fmt.qr_min)
    if side + 1e-6 < need:
        out.append(_f("주의", f"QR 한 변이 {side:.1f}{fmt.unit}로 이 판형 최소 {need:g}{fmt.unit}보다 작습니다."))
    if fmt.unit == "px" and modules > 0:
        mod_min = (settings or PromoSettings()).qr_min_module_px
        mod = side / modules
        if mod + 1e-6 < mod_min:
            out.append(_f("주의", f"QR 모듈이 {mod:.1f}px로 화면 판형 하한 {mod_min:g}px보다 작습니다."))
    return out
