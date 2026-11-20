"""홍보물 검사 규칙(docs/stage4-design.md 6장) — 코드가 센 것만 Finding으로 낸다.

- 6-1 사실 대조: 렌더 뒤 보이는 글자(`innerText`)를 기존 `check_document`에 넣는다(3단계 서명부 머리와 같은 방식).
  끼운 표식 값이 그대로 보이는지, 남은 `{{…}}`, 영문 교명, 문의처 형태, 금액.
- 6-2·6-3·6-4·6-5 렌더 측정: `render.py`가 낸 `PromoIssue`(check·where·수치)를 판형 이름과 블록 이름으로
  읽기 쉬운 Finding으로 바꾼다. **문구는 넣지 않는다**(위치는 'A4 세로 · 제목 블록').
- 6-3 바탕색(교외 게시 품목 적·흑), 6-4 시그니처 대체·QR 주소, 6-5 정제·차단 수.
- 6-6 발주 지시서(게시 기간·철거·빈칸·일정 순서·지주 규격·교외 안내 줄).

오류가 있어도 출력은 막지 않는다(6장 머리 — 사람이 확인하면 출력).
"""
from __future__ import annotations

import colorsys
import re
from datetime import date
from typing import Iterable

from app.contracts import (
    BannerItem, CheckOptions, CheckProfile, Finding, OrderSheet, PromoFormat, PromoIssue, PromoSignature,
)
from app.events.schema import Event

# ---- 위치 이름 ---------------------------------------------------------------------------------

ROLE_LABEL = {
    "eyebrow": "머리말", "title": "제목", "subtitle": "부제", "facts": "사실 줄", "program": "식순", "cta": "행동 문구",
    "host": "주최", "deco": "장식", "poster": "판", "page": "판 전체", "body": "판", "head": "제목 묶음",
}
SLOT_LABEL = {"logo": "로고", "qr": "QR"}


def where_label(where: str) -> str:
    """'title' → '제목 블록', 'slot:qr' → 'QR 자리', 'fact:일시' → '일시 값', 'title/facts' → '제목 블록·사실 줄 블록'."""
    if not where:
        return "판"
    if "/" in where:
        return "·".join(where_label(w) for w in where.split("/", 1))
    if where.startswith("slot:"):
        return SLOT_LABEL.get(where[5:], where[5:]) + " 자리"
    if where.startswith("fact:"):
        return where[5:] + " 값"
    base, _, idx = where.partition("#")
    name = ROLE_LABEL.get(base, base)
    if base in ("page", "body", "poster"):
        return name
    return f"{name} 블록" + (f" {int(idx) + 1}번째" if idx.isdigit() else "")


# check → (종류, 수준, 설명)
ISSUE_RULES: dict[str, tuple[str, str, str]] = {
    "out_of_page": ("넘침", "오류", "글자가 판 밖으로 나갑니다"),
    "page_overflow": ("넘침", "오류", "내용이 한 쪽을 넘칩니다"),
    "clipped": ("넘침", "오류", "글자가 상자에 잘립니다"),
    "text_spills": ("넘침", "오류", "글자가 자기 상자 밖으로 넘칩니다"),
    "clipped_by_ancestor": ("넘침", "오류", "글자가 바깥 상자에 잘립니다"),
    "image_out_of_page": ("넘침", "오류", "그림이 판 밖으로 나갑니다"),
    "svg_text_outside": ("넘침", "오류", "그림 속 글자가 그림 밖으로 나갑니다"),
    "fit_failed": ("넘침", "오류", "글자를 줄여도(맞춤 고리) 넘침·겹침이 남았습니다"),
    "overlap": ("겹침", "오류", "블록끼리 글자·그림이 겹칩니다"),
    "occluded": ("겹침", "오류", "글자가 다른 요소에 가립니다"),
    "invisible": ("겹침", "오류", "글자가 투명해 보이지 않습니다"),
    "pixel_no_text": ("겹침", "오류", "글자색 화소가 보이지 않습니다(가림·투명)"),
    "safe_area": ("안전 여백", "주의", "글자가 안전 여백 안으로 들어왔습니다"),
    "image_safe_area": ("안전 여백", "주의", "그림이 안전 여백 안으로 들어왔습니다"),
    "keepout": ("안전 여백", "주의", "아일렛 등 금지 구역과 겹칩니다"),
    "font_small": ("글자 크기", "주의", "글자가 판형 하한보다 작습니다"),
    "midword_break": ("줄바꿈", "주의", "어절 중간에서 줄이 바뀝니다"),
    "slot_missing": ("슬롯", "오류", "자리가 없습니다"),
    "slot_count": ("슬롯", "오류", "자리가 두 개 이상입니다"),
    "slot_hidden": ("슬롯", "오류", "자리가 그려지지 않습니다(숨은 슬롯)"),
    "pseudo_text": ("슬롯", "정보", "의사 요소(::before·::after) 글자가 있어 넘침을 잴 수 없습니다"),
    "empty_area": ("빈 공간", "정보", "판에 크게 빈 곳이 있습니다"),
    "contrast_css": ("대비", "주의", "글자와 바탕의 대비가 낮습니다"),
    "contrast_pixel": ("대비", "주의", "글자와 바탕의 대비가 낮습니다(화소 측정)"),
    "filter": ("금지 요소", "주의", "글자에 filter·backdrop-filter가 걸려 PDF에서 그림이 됩니다"),
    "logo_small": ("로고", "주의", "로고 높이가 하한보다 작습니다(앱 기본값, CIS 규정 아님)"),
    "qr_small": ("QR", "주의", "QR 한 변이 판형 하한보다 작습니다"),
    "qr_module": ("QR", "주의", "QR 모듈이 하한(화면 6px)보다 작습니다"),
    "glyph_fallback": ("글꼴 대체", "주의", "글꼴에 없는 글자가 다른 글꼴로 그려집니다"),
    "blocked_requests": ("외부 자원", "주의", "렌더 중 외부 요청을 막았습니다"),
    "png_capped": ("화소", "정보", "PNG 화소 상한으로 해상도를 낮췄습니다"),
    "png_retry": ("화소", "정보", "빈 PNG를 잡아 해상도를 낮춰 다시 찍었습니다"),
    "png_blank": ("화소", "주의", "PNG가 끝까지 비어 축소 표본 해상도로 냈습니다"),
}
_UNIT = {"font_small": "px", "qr_small": "px", "qr_module": "px", "logo_small": "px", "contrast_css": ":1",
         "contrast_pixel": ":1"}


def issue_findings(issues: Iterable[PromoIssue], fmt: PromoFormat | None = None, *, prefix: str = "") -> list[Finding]:
    """렌더 측정 → Finding. 같은 (종류, 위치)는 하나로."""
    out: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    head = prefix or (fmt.label if fmt else "")
    for i in issues:
        rule = ISSUE_RULES.get(i.check)
        if rule is None:
            continue
        key = (i.check, i.where)
        if key in seen:
            continue
        seen.add(key)
        kind, level, msg = rule
        loc = where_label(i.where)
        u = _UNIT.get(i.check, "")
        detail = ""
        if i.check in ("blocked_requests",) and i.value is not None:
            detail = f" ({i.value:g}건)"
        elif i.check == "png_capped" and i.value is not None:
            detail = f" (약 {i.value:g}dpi)"
        elif i.value is not None and i.limit is not None and u:
            detail = f" ({i.value:g}{u}, 기준 {i.limit:g}{u})"
        text = f"{head} · {loc}: {msg}{detail}" if head else f"{loc}: {msg}{detail}"
        out.append(Finding(level=level, kind=kind, message=text, excerpt=i.where))
    return out


def counts(findings: Iterable[Finding]) -> dict[str, int]:
    """모듈 카드·시안 요약용 수(PromoMeta.finding_counts·PromoVariant.summary)."""
    c = {"오류": 0, "주의": 0, "정보": 0}
    for f in findings:
        c[f.level] = c.get(f.level, 0) + 1
    return c


# ---- 6-1 사실 대조(보이는 글자) -----------------------------------------------------------------

_HEAD_CHECK = CheckOptions(required_facts=["title", "date", "venue"], require_end_mark=False,
                           profile=CheckProfile(end_mark=False, numbering=False))
_HEAD_KINDS = {"필수 사실 누락", "요일", "날짜 표기", "시각 표기", "근거 없는 날짜", "사실 불일치"}
SCHOOL_EN = "University of Ulsan"
_SCHOOL_BAD = re.compile(r"(?i)\b(ulsan\s+(national\s+)?university|university\s+of\s+ulsan)\b")
_MOBILE = re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}")
_PERSONAL_MAIL = re.compile(r"(?i)[\w.+-]+@(gmail|naver|daum|hanmail|kakao|nate|hotmail|outlook|icloud|yahoo)\.")
_MONEY = re.compile(r"\d[\d,]*\s*(만|천|억)?\s*원(?![가-힣])")
_LEFT_MARKER = re.compile(r"\{\{\s*[^{}]{1,20}?\s*\}\}")


_HHMM = re.compile(r"(?<![\d:])([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?![\d:])")


def _times(text: str) -> list[str]:
    return [f"{int(m.group(1)):02d}:{m.group(2)}" for m in _HHMM.finditer(text or "")]


def fact_mismatch_findings(text: str, event: Event, *, inserted: Iterable[str] = (), prefix: str = "") -> list[Finding]:
    """6-1 '사실 불일치'(종류는 기존 '근거 없는 시각'·'확인 필요'): 표식으로 끼운 값 밖에 직접 쓴 시각·장소가 event.json과 다르다(검토 2026-11-17 — 덮어쓰기·
    자유 글·HTML 고치기로 쓴 '15:00 개막'·'가상관 2층 소강당'이 잡히지 않았다).

    - 시각: 행사 시작·끝, 식순 시각, 끼운 값(신청·문의 등)에 든 시각 밖이면 오류.
    - 장소: 장소 이름의 첫 낱말(건물명)이 끼운 값 밖에 나오면 다른 장소를 직접 쓴 것으로 보고 주의(휴리스틱)."""
    head = f"{prefix} · " if prefix else ""
    vals = [re.sub(r"\s+", " ", v).strip() for v in [*inserted, event.venue.name, event.title] if v and v.strip()]
    rest = re.sub(r"\s+", " ", text or "")
    for v in sorted(vals, key=len, reverse=True):
        rest = rest.replace(v, " ")
    allowed = {event.starts_at.strftime("%H:%M")}
    if event.ends_at is not None:
        allowed.add(event.ends_at.strftime("%H:%M"))
    for p in event.program:
        allowed.update(_times(p.start) + _times(p.end or ""))
    for v in vals:
        allowed.update(_times(v))
    out: list[Finding] = []
    bad = [t for t in dict.fromkeys(_times(rest)) if t not in allowed]
    if bad:
        out.append(Finding(level="오류", kind="근거 없는 시각",
                           message=f"{head}행사 시각·식순에 없는 시각을 직접 썼습니다({', '.join(bad[:3])}). 시각은 표식으로 쓰세요.",
                           excerpt=bad[0]))
    toks = [t for t in (event.venue.name or "").split() if len(t) >= 2]
    if len(toks) >= 2 and toks[0] in rest:
        out.append(Finding(level="주의", kind="확인 필요",
                           message=f"{head}장소를 행사 장소({event.venue.name.strip()})와 다르게 직접 쓴 곳이 있습니다. "
                                   "장소는 표식으로 쓰세요.", excerpt=toks[0]))
    return out


def visible_text_findings(text: str, event: Event | None = None, *, values: dict[str, str] | None = None,
                          prefix: str = "", inserted: Iterable[str] | None = None) -> list[Finding]:
    """6-1: 렌더 뒤 보이는 글자로 사실 대조.

    values: 끼운 표식 값({'행사명': …, '일시': …}). 표기가 정해진 값이라 그대로 보여야 한다.
    inserted: 끼운 값 전부(사실 불일치 검사에서 빼고 본다). 없으면 values."""
    out: list[Finding] = []
    head = f"{prefix} · " if prefix else ""
    norm = re.sub(r"\s+", " ", text or "")
    inserted = list(inserted) if inserted is not None else None
    if event is not None:
        from app.checks.facts import _resolve_year, check_document, find_dates
        # 끼운 값(신청 기한·문의 등 사용자가 입력한 사실)에 든 날짜는 근거가 있다 — 진행 슬라이드 표지에서
        # '12월 5일까지 신청'이 '근거 없는 날짜'로 걸렸다(E2E 2026-11-17). 시각 규칙(fact_mismatch_findings)과 같게 본다.
        extra = [_resolve_year(d, event.start_date) for v in (inserted if inserted is not None else (values or {}).values())
                 for d in find_dates(re.sub(r"\s+", " ", v or ""))]
        for f in check_document(norm, event, _HEAD_CHECK, extra_dates=extra):
            if f.kind in _HEAD_KINDS:
                out.append(f.model_copy(update={"message": head + f.message}))
        out += fact_mismatch_findings(norm, event, inserted=list(inserted if inserted is not None else
                                                               (values or {}).values()), prefix=prefix)
    for name, v in (values or {}).items():
        vv = re.sub(r"\s+", " ", v or "").strip()
        if vv and vv not in norm:
            out.append(Finding(level="오류", kind="필수 사실 누락", message=f"{head}{name} 값이 보이는 글자에 없습니다."))
    left = _LEFT_MARKER.findall(norm)
    if left:
        out.append(Finding(level="오류", kind="표식", message=f"{head}채우지 않은 표식이 {len(left)}개 남았습니다.",
                           excerpt=left[0][:80]))
    for m in _SCHOOL_BAD.finditer(norm):
        if m.group(0).lower() != SCHOOL_EN.lower():
            out.append(Finding(level="오류", kind="교명", message=f"{head}영문 교명은 {SCHOOL_EN}입니다.",
                               excerpt=m.group(0)[:80]))
            break
    if _MONEY.search(norm):
        out.append(Finding(level="주의", kind="보도자료 금액", message=f"{head}홍보물에 금액이 보입니다."))
    return out


def contact_findings(contact: str) -> list[Finding]:
    """6-1 문의처: 휴대전화(010-) 또는 개인 메일 도메인이면 주의(질문 23)."""
    out = []
    if _MOBILE.search(contact or ""):
        out.append(Finding(level="주의", kind="문의처", message="문의처가 휴대전화 형태입니다. 부서 대표 전화를 쓰세요."))
    if _PERSONAL_MAIL.search(contact or ""):
        out.append(Finding(level="주의", kind="문의처", message="문의처가 개인 메일 주소 형태입니다. 부서 메일을 쓰세요."))
    return out


# ---- 6-3 바탕색 ------------------------------------------------------------------------------

def _rgb(c: str | tuple) -> tuple[float, float, float]:
    if isinstance(c, (tuple, list)):
        return tuple(float(x) for x in c[:3])  # type: ignore[return-value]
    s = c.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return tuple(int(s[k:k + 2], 16) for k in (0, 2, 4))  # type: ignore[return-value]


def is_red_or_black(color) -> str | None:
    """적색류·흑색류 판정(색상·명도 범위, 조례 제12조①3호). → '적색'·'흑색'·None."""
    r, g, b = (x / 255 for x in _rgb(color))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if l <= 0.08 or (l <= 0.2 and s < 0.25):   # 짙은 초록(#004D2B, 채도 높음)은 흑색이 아니다
        return "흑색"
    deg = h * 360
    if s >= 0.35 and 0.2 <= l <= 0.75 and (deg <= 20 or deg >= 340):
        return "적색"
    return None


def background_findings(bg_color, *, outdoor: bool, prefix: str = "") -> list[Finding]:
    """교외 게시 품목만(질문 21)."""
    if not outdoor:
        return []
    what = is_red_or_black(bg_color)
    if not what:
        return []
    head = f"{prefix} · " if prefix else ""
    return [Finding(level="주의", kind="바탕색",
                    message=f"{head}교외 게시물 바탕이 {what} 계열입니다(울산광역시 옥외광고물 조례 제12조①3호).")]


# ---- 6-4 로고·QR(입력·정적) -----------------------------------------------------------------------

def signature_findings(sig: PromoSignature | None) -> list[Finding]:
    out = []
    if sig is None or sig.matched == "fallback" or sig.section == "기본":
        out.append(Finding(level="주의", kind="로고", message="부서 시그니처를 찾지 못해 학교 기본 시그니처를 씁니다."))
    if sig is not None and sig.white == "derived":
        out.append(Finding(level="오류", kind="로고",
                           message="앱이 색을 바꾼 흰색판 시그니처입니다. CIS 규정 확인 뒤 출력하세요."))
    return out


def signature_shape_findings(files: Iterable[str]) -> list[Finding]:
    """한 판에 시그니처 형이 둘 이상(가로·세로 혼용)."""
    shapes = set()
    for f in files:
        n = f.lower()
        shapes.add("세로" if "vertical" in n else "가로" if "horizontal" in n else "기타")
    shapes.discard("기타")
    if len(shapes) > 1:
        return [Finding(level="주의", kind="로고", message="한 판에 시그니처 형(가로·세로)이 섞였습니다.")]
    return []


def qr_findings(url: str | None, *, border_modules: int = 4) -> list[Finding]:
    """6-4 QR 주소·여백. 주소가 비면 '모집 QR 없음'(정보, 2-4)."""
    if not url:
        return [Finding(level="정보", kind="QR", message="모집 QR 주소가 없어 QR 자리를 뺐습니다.")]
    out = []
    if not re.match(r"(?i)^https?://", url.strip()):
        out.append(Finding(level="오류", kind="QR", message="QR 주소가 http(s) 주소가 아닙니다."))
    if len(url) > 100:
        out.append(Finding(level="정보", kind="QR", message="QR 주소가 100자를 넘습니다. forms.gle 같은 단축 주소를 쓰세요."))
    if border_modules < 2:
        out.append(Finding(level="오류", kind="QR", message="QR 흰 여백이 2모듈보다 좁습니다(여백 0은 판독 실패 실측)."))
    return out


# ---- 6-5 정제기 지운 수 -------------------------------------------------------------------------

def removed_findings(removed: dict[str, int], *, prefix: str = "") -> list[Finding]:
    head = f"{prefix} · " if prefix else ""
    out = []
    ext = removed.get("external", 0) + removed.get("script", 0)
    if ext:
        out.append(Finding(level="정보", kind="외부 자원", message=f"{head}외부 자원·스크립트 {ext}개를 지웠습니다."))
    forb = sum(removed.get(k, 0) for k in ("forbidden", "function", "page", "at_rule", "filter", "gradient"))
    if forb:
        out.append(Finding(level="정보", kind="금지 요소", message=f"{head}허용되지 않는 요소·규칙 {forb}개를 지웠습니다."))
    anim = removed.get("animation", 0) + removed.get("keyframes", 0)
    if anim:
        out.append(Finding(level="주의", kind="애니메이션", message=f"{head}애니메이션 {anim}개를 지웠습니다."))
    return out


def pdf_font_findings(type3_fonts: Iterable[str], *, prefix: str = "") -> list[Finding]:
    """업체로 나가는 PDF에 Type 3 글꼴(6-5). pdffonts 결과의 글꼴 이름 목록을 받는다(이름만, 문구 없음)."""
    names = list(type3_fonts)
    if not names:
        return []
    head = f"{prefix} · " if prefix else ""
    return [Finding(level="주의", kind="글꼴 대체",
                    message=f"{head}PDF에 Type 3 글꼴이 {len(names)}개 들어갔습니다(인쇄소 RIP에서 문제가 될 수 있음).")]


# ---- 6-6 발주 지시서 -----------------------------------------------------------------------------

def order_findings(order: OrderSheet, items: list[BannerItem], event_day: date | None, *,
                   post_approval: str = "") -> list[Finding]:
    out: list[Finding] = []
    if order.post_from and order.post_to and order.post_from > order.post_to:
        out.append(Finding(level="오류", kind="지시서 일정", message="게시 시작일이 게시 종료일보다 늦습니다."))
    if order.remove_on and order.post_to and order.remove_on < order.post_to:
        out.append(Finding(level="오류", kind="지시서 일정", message="철거일이 게시 종료일보다 앞섭니다."))
    if order.post_from and order.post_to and (order.post_to - order.post_from).days + 1 > 30:
        out.append(Finding(level="주의", kind="게시 기간",
                           message="게시 기간이 30일을 넘습니다(옥외광고물법 제8조①2호 — 30일 이내 학교행사만 허가·신고 배제)."))
    if not order.remove_on or not (order.remove_by or "").strip():
        out.append(Finding(level="주의", kind="게시 기간", message="철거일·철거 책임이 비었습니다(옥외광고물법 제8조②)."))
    for n, it in enumerate(items, 1):
        if not it.w_mm or not it.h_mm or not it.qty or not (it.place or "").strip():
            out.append(Finding(level="오류", kind="지시서 빈칸", message=f"{n}번 품목의 치수·수량·설치 위치 중 빈칸이 있습니다."))
        if it.outdoor and it.mount == "지주":
            if it.w_mm > it.h_mm / 2:
                out.append(Finding(level="정보", kind="규격",
                                   message=f"{n}번 품목: 지주 이용 현수막은 가로가 세로의 1/2 이내입니다(조례 제12조④)."))
            if it.h_mm > 2000:
                out.append(Finding(level="정보", kind="규격",
                                   message=f"{n}번 품목: 지주 이용 현수막의 세로는 2m 이하입니다(조례 제12조④)."))
    seq = [("시안 회신 희망일", order.draft_due), ("최종 확정일", order.confirm_due), ("설치일", order.install_on)]
    known = [(a, d) for a, d in seq if d]
    for (a, da), (b, db) in zip(known, known[1:]):
        if da > db:
            out.append(Finding(level="오류", kind="지시서 일정", message=f"{a}이 {b}보다 늦습니다."))
    if order.install_on and event_day and order.install_on > event_day:
        out.append(Finding(level="오류", kind="지시서 일정", message="설치일이 행사일보다 늦습니다."))
    # 행사 날짜를 옮긴 뒤 지시서 게시 기간을 그대로 두면 행사 전에 내려진다(E2E 2026-11-17 — 날짜 바꿈 뒤 지시서)
    if order.post_to and event_day and order.post_to < event_day:
        out.append(Finding(level="오류", kind="지시서 일정", message="게시 종료일이 행사일보다 앞섭니다."))
    if not (post_approval or "").strip():
        out.append(Finding(level="정보", kind="확인 필요", message="교내 게시 승인처 설정이 비어 [확인 필요]로 둡니다."))
    return out


def vendor_check_findings(item: BannerItem, n: int, required: Iterable[str]) -> list[Finding]:
    """품목 상태를 '확정'으로 바꾸는데 업체 시안 확인 4항목이 다 체크되지 않음(3-2-1)."""
    if item.status != "확정":
        return []
    miss = [k for k in required if not item.vendor_checks.get(k)]
    if not miss:
        return []
    return [Finding(level="주의", kind="지시서 빈칸",
                    message=f"{n}번 품목: 업체 시안 확인 항목({'·'.join(miss)})을 체크하지 않고 확정했습니다.")]


def outdoor_notice_findings(items: list[BannerItem], notice_lines: Iterable[str]) -> list[Finding]:
    """교외 게시 품목이 있는데 지정게시대·전기 사용 안내 줄이 빠짐(조례 제12조①6호)."""
    if not any(it.outdoor for it in items):
        return []
    text = " ".join(notice_lines)
    if "지정게시대" in text and "전기" in text:
        return []
    return [Finding(level="정보", kind="지시서 빈칸",
                    message="교외 게시 품목이 있는데 지정게시대·전기(조명) 사용 안내 줄이 빠졌습니다.")]
