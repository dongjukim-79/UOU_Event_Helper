"""홍보물 값 묶음(docs/stage4-design.md 2-5 계약 3, 2-6, 3-1 '코드', 질문 2·3).

두 갈래로 나눈다.

1. **코드가 끼우는 사실 값**(`fact_values`·`program_html`) — 표식 `{{행사명}}` 등에 렌더 직전 끼운다.
   날짜는 `2026. 12. 10.(목)`, 시각은 24시각제(decisions.md 5장 서식 규칙). 영문 교명은 `University of Ulsan`.
   AI에는 보내지 않는다.
2. **AI에 보내는 값**(`prompt_values`) — 행사 성격 한 줄(사용자가 확인한 것), 사용자 문구 초안·콘셉트,
   표식 이름과 **값 길이(글자 수)**, 판형 비율, 토큰·테마 허용 짝(규칙). 행사명·summary·대상 원문, 일시·장소·
   주최·문의·식순, 예산 합계·재원, 발표자 이름은 넣지 않는다(2-6 표).

그리고 보내기 전 **사실 원문 검사**(`check_fact_leak`): 보내는 자유 글(행사 성격·머리 문구·부제·콘셉트·말로 고치기
요청)에 날짜·시각 패턴, `venue.name`·`event.title` 원문, 전화·메일 형태가 있으면 보내지 않고 422
`promo_fact_leak`으로 멈춘다. 목적은 개인정보 가림이 아니라 품질이다 — 날짜·장소·행사명·문의처는 코드가 표식
(`{{일시}}`·`{{장소}}`·`{{문의}}` 등)으로 끼우므로, AI가 자유 글의 사실을 옮겨 쓰면 표식과 겹치거나 틀린 사실이
시안에 박힌다(docs/decisions.md 5장 '사실 원문 검사는 관문이 아니라 홍보물 규칙', 학내 공급자에서도 막던 규칙).
2026-11-20 D4로 가림·이름 후보 확인을 없앤 뒤에도 그대로 둔다.
"""
from __future__ import annotations

import html
import re
from collections.abc import Collection
from dataclasses import dataclass, field

from app.contracts import PROMO_FORMATS, PromoFormat, PromoInputs
from app.events.schema import Event, format_date_ko

SCHOOL_EN = "University of Ulsan"     # 영문 교명(3-1 '코드', 6-1 '교명')

# 표식(2-5 계약 3) — 이름 → AI에 보이는 설명. 값은 보내지 않고 길이만 보낸다
MARKER_HELP: dict[str, str] = {
    "행사명": "행사 이름",
    "일시": "날짜와 시각 전체(요일 포함)",
    "시간": "시각 범위만(일시에 이미 들어 있으므로 일시와 같은 줄에 함께 쓰지 않는다)",
    "장소": "행사 장소",
    "주최": "주최 부서",
    "대상": "참석 대상",
    "신청": "신청 방법·기한 한 줄",
    "문의": "문의처 한 줄",
    "식순표": "식순 표(코드가 표로 끼운다 — program 블록 안에 이 표식 하나만 둔다)",
    "교명": "학교 영문 이름(영문 교명이 필요할 때만)",
}
MARKER_ORDER = tuple(MARKER_HELP)

# 콘셉트 기본 3종(질문 7 — 단색 면 / 타이포 / 띠). 사용자 콘셉트가 있으면 맨 앞에 둔다
DEFAULT_CONCEPTS: tuple[tuple[str, str], ...] = (
    ("단색 면 강조", "테마 바탕색을 넓은 면으로 쓰고, 제목을 크고 굵게 둔다. 장식은 단순한 도형 한두 개."),
    ("타이포 중심", "글자 크기 대비로 위계를 만든다. 큰 제목과 넉넉한 여백, 장식은 가는 선 정도만."),
    ("띠 구성", "판을 가로 띠 몇 개로 나눠 제목·사실·식순·신청을 차례로 쌓는다. 띠 사이 간격을 고르게."),
)


# ---- 1. 코드가 끼우는 사실 값 ------------------------------------------------------------------

def _hm(dt) -> str:
    return dt.strftime("%H:%M")


def date_text(event: Event) -> str:
    """'2026. 12. 10.(목)'. 끝나는 날이 다르면 '~ 2026. 12. 11.(금)'."""
    s = format_date_ko(event.starts_at.date())
    e = event.ends_at
    if e is not None and e.date() != event.starts_at.date():
        return f"{s} ~ {format_date_ko(e.date())}"
    return s


def time_text(event: Event) -> str:
    """'14:00~17:00'(같은 날) / '14:00'(끝 없음·다른 날)."""
    s = _hm(event.starts_at)
    e = event.ends_at
    if e is None or e.date() != event.starts_at.date():
        return s
    return f"{s}~{_hm(e)}"


def datetime_text(event: Event) -> str:
    """'2026. 12. 10.(목) 14:00~17:00'. 여러 날이면 양쪽 날짜와 시각."""
    s = event.starts_at
    e = event.ends_at
    if e is not None and e.date() != s.date():
        return f"{format_date_ko(s.date())} {_hm(s)} ~ {format_date_ko(e.date())} {_hm(e)}"
    return f"{format_date_ko(s.date())} {time_text(event)}"


def host_text(event: Event) -> str:
    parts = [event.organizer.department.strip(), *(c.strip() for c in event.organizer.co_hosts)]
    return "·".join(p for p in parts if p)


def audience_text(event: Event) -> str:
    """대상 — 설명과 정원. 비면 ''(그 표식은 쓰지 말라고 지침에 길이 0으로 알린다)."""
    d = event.audience.description.strip()
    cap = event.audience.capacity
    if d and cap:
        return f"{d}({cap}명)"
    if cap:
        return f"{cap}명"
    return d


def fact_values(event: Event, inputs: PromoInputs | None = None) -> dict[str, str]:
    """표식 → 끼울 값(식순표 제외). 값이 빈 표식도 키는 둔다(길이 0)."""
    inp = inputs or PromoInputs()
    return {
        "행사명": event.title.strip(),
        "일시": datetime_text(event),
        "시간": time_text(event),
        "장소": event.venue.name.strip(),
        "주최": host_text(event),
        "대상": audience_text(event),
        "신청": (inp.apply_text or "").strip(),
        "문의": (inp.contact or "").strip(),
        "교명": SCHOOL_EN,
    }


def program_html(event: Event, inputs: PromoInputs | None = None) -> str:
    """식순표(3-1 '코드': program의 시각·순서명만. 발표자 이름은 기본 끔). 식순 끔이거나 없으면 ''.

    줄표 '—'(U+2014)는 윤고딕에 없어 '글꼴 대체'가 떴다(실측 갈래) — 쓰지 않는다."""
    inp = inputs or PromoInputs()
    if not inp.show_program or not event.program:
        return ""
    rows = []
    for p in event.program:
        t = p.start + (f"~{p.end}" if p.end else "")
        cells = [f'<td class="ueh-t">{html.escape(t)}</td>', f"<td>{html.escape(p.title)}</td>"]
        if inp.show_program_owner and p.owner.strip():
            cells.append(f"<td>{html.escape(p.owner.strip())}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return '<table class="ueh-program"><tbody>' + "".join(rows) + "</tbody></table>"


def program_lengths(event: Event, inputs: PromoInputs | None = None) -> tuple[int, int]:
    """(식순 줄 수, 가장 긴 줄 글자 수) — 값 대신 길이만 보낸다."""
    inp = inputs or PromoInputs()
    if not inp.show_program or not event.program:
        return 0, 0
    longest = max(len(p.start + (f"~{p.end}" if p.end else "") + " " + p.title) for p in event.program)
    return len(event.program), longest


# ---- 행사 성격 한 줄 제안값(2-6 '보냄' 첫 줄) ----------------------------------------------------

_SENT_END = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)|\n")
_DATEISH = [
    re.compile(r"\d{4}\s*[.년/-]\s*\d{1,2}\s*[.월/-]\s*\d{1,2}\s*[.일]?"),
    re.compile(r"\d{1,2}\s*월\s*\d{1,2}\s*일"),
    re.compile(r"\d{1,2}\s*[./]\s*\d{1,2}\s*\.?"),
    re.compile(r"\((월|화|수|목|금|토|일)\)"),
    re.compile(r"(월|화|수|목|금|토|일)요일"),
    re.compile(r"(오전|오후)\s*\d{1,2}\s*시(\s*\d{1,2}\s*분)?"),
    re.compile(r"\d{1,2}\s*:\s*\d{2}"),
    re.compile(r"\d{1,2}\s*시(\s*\d{1,2}\s*분)?"),
    re.compile(r"\d{4}\s*년"),
]


def brief_suggestion(event: Event) -> str:
    """비어 있는 '행사 성격 한 줄'의 제안값 — 행사 종류 + summary 첫 문장에서 날짜·시각·장소·행사명을 지운 것.

    사용자가 확인(brief_confirmed)하기 전에는 보내지 않는다."""
    first = ""
    for part in _SENT_END.split(event.summary or ""):
        if part and part.strip():
            first = part.strip()
            break
    s = first
    for name in (event.venue.name, event.title):
        if name and name.strip():
            s = s.replace(name.strip(), "")
    # 장소는 일부(건물 이름)만 써도 지운다 — '가상관에서'
    for tok in (event.venue.name or "").split():
        if len(tok) >= 2:
            s = re.sub(re.escape(tok) + r"(에서|에|의)?", "", s)
    for rx in _DATEISH:
        s = rx.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" ,.·-에서")
    kind = (event.kind or "").strip()
    if kind and kind != "기타":
        return f"{kind} — {s}" if s else kind
    return s


# ---- 보내기 전 사실 원문 검사(2-6) -------------------------------------------------------------

_LEAK_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("날짜", re.compile(r"\d{1,4}\s*[./월년]\s*\d{1,2}")),
    ("날짜", re.compile(r"\d{1,2}\s*일\s*\(")),
    ("요일", re.compile(r"\((월|화|수|목|금|토|일)\)|(월|화|수|목|금|토|일)요일")),
    ("시각", re.compile(r"\d{1,2}\s*:\s*\d{2}")),
    ("시각", re.compile(r"(오전|오후)\s*\d{1,2}\s*시|\d{1,2}\s*시\s*\d{1,2}\s*분|\d{1,2}\s*시\s*(부터|까지|~)")),
    ("전화", re.compile(r"\d{2,4}\s*[-)]\s*\d{3,4}\s*-\s*\d{4}")),
    ("메일", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
)


@dataclass
class FactLeak:
    """보내려는 자유 글에 사실 원문이 섞임(422 promo_fact_leak). 값은 담지 않는다(칸과 종류만)."""
    items: list[tuple[str, str]] = field(default_factory=list)   # (칸 이름, 종류)

    @property
    def message(self) -> str:
        listed = ", ".join(f"{f}({k})" for f, k in self.items[:8])
        return ("AI로 보낼 글에 행사 사실(날짜·시각·장소·행사명·연락처)이 들어 있습니다: " + listed +
                " — 사실은 앱이 표식으로 끼우니 이 칸에서는 지우고 다시 하세요.")


class FactLeakError(ValueError):
    code = "promo_fact_leak"
    status = 422

    def __init__(self, leak: FactLeak) -> None:
        super().__init__(leak.message)
        self.leak = leak


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


LEAK_KINDS: tuple[str, ...] = ("날짜", "요일", "시각", "전화", "메일", "장소", "행사명")


def find_fact_leaks(texts: list[tuple[str, str]], event: Event, *,
                    kinds: Collection[str] | None = None) -> FactLeak:
    """(칸 이름, 글) 목록 → 걸린 (칸, 종류). 행사명·장소는 공백을 지우고 비교한다.

    kinds: 볼 종류 거르개(LEAK_KINDS 중). None이면 전부(홍보물 기존 동작). 행사 소개글은 행사명을 빼고 본다
    (docs/event-page-design.md 4-2 — 행사명을 부르는 소개글이 모두 막히지 않게)."""
    want = set(LEAK_KINDS if kinds is None else kinds)
    out: list[tuple[str, str]] = []
    venue = _norm(event.venue.name)
    title = _norm(event.title)
    for label, text in texts:
        if not text or not text.strip():
            continue
        found: list[str] = []
        for kind, rx in _LEAK_PATTERNS:
            if kind in want and rx.search(text) and kind not in found:
                found.append(kind)
        flat = _norm(text)
        if "장소" in want and len(venue) >= 2 and venue in flat:
            found.append("장소")
        if "행사명" in want and len(title) >= 2 and title in flat:
            found.append("행사명")
        out += [(label, k) for k in found]
    return FactLeak(out)


def check_fact_leak(texts: list[tuple[str, str]], event: Event) -> None:
    leak = find_fact_leaks(texts, event)
    if leak.items:
        raise FactLeakError(leak)


def outgoing_texts(inputs: PromoInputs, *, request: str = "") -> list[tuple[str, str]]:
    """AI로 보내는 자유 글 칸(2-6 '보냄' 첫 두 줄)."""
    out = [("행사 성격 한 줄", inputs.brief), ("머리 문구", inputs.headline), ("부제", inputs.subtitle),
           ("콘셉트 지시", inputs.concept)]
    if request:
        out.append(("수정 요청", request))
    return [(k, v) for k, v in out if v and v.strip()]


def html_outgoing_texts(text: str, *, known: str = "") -> list[tuple[str, str]]:
    """말로 고치기로 보내는 현재본(표식 그대로)의 글자 — 보이는 글자와 aria-label·alt·title 값. 표식은 뺀다.

    CSS는 넣지 않는다(줄 간격 '1.2' 같은 값이 날짜 꼴로 잘못 걸린다). CSS content 글자는 정제기가 지운다.
    known: 같은 AI가 이미 써 준 생성본 원문. 그 안에 그대로 있는 글자 조각은 빼고 사용자가 더하거나 고친 조각만
    돌려준다 — AI가 행사 성격 한 줄에서 지은 문구가 우연히 행사명과 같으면(E2E 2026-11-17: 머리 띠
    '교직원 AI 활용 사례 공유회') 사용자가 쓰지 않은 글 때문에 말로 고치기가 막혔다. 새로 나가는 사실은 없다."""
    parts = _html_text_parts(text)
    if known:
        seen = {_norm(p) for p in _html_text_parts(known)}
        parts = [p for p in parts if _norm(p) not in seen]
    flat = MARKER_RE.sub(" ", "\n".join(parts))
    flat = re.sub(r"[ \t]+", " ", flat).strip()
    return [("대표 시안 문구", flat)] if flat else []


def _html_text_parts(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    from html.parser import HTMLParser

    class _T(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.parts: list[str] = []
            self.skip = 0

        def handle_starttag(self, tag, attrs):
            if tag == "style":
                self.skip += 1
            for k, v in attrs:
                if k in ("aria-label", "alt", "title") and v:
                    self.parts.append(v)

        def handle_endtag(self, tag):
            if tag == "style" and self.skip:
                self.skip -= 1

        def handle_data(self, data):
            if not self.skip:
                self.parts.append(data)

    p = _T()
    p.feed(text)
    p.close()
    return [x for x in p.parts if x.strip()]


# ---- 2. AI에 보내는 값 묶음(2-6) --------------------------------------------------------------

def _ratio_text(fmt: PromoFormat) -> str:
    """'세로 1:1.41(A4 세로)' — 비율만. 절대 단위를 주지 않는다(2-5 실측: 지침의 mm가 산출로 번졌다)."""
    w, h = fmt.w, fmt.h
    if h >= w:
        return f"세로로 긴 판, 가로:세로 = 1:{h / w:.2f}"
    return f"가로로 긴 판, 가로:세로 = {w / h:.2f}:1"


def marker_table(event: Event, inputs: PromoInputs, *, lengths: dict[str, int] | None = None) -> str:
    """표식 | 뜻 | 값 길이. 값은 넣지 않는다. 길이 0인 표식은 '쓰지 않음'으로 적는다."""
    vals = fact_values(event, inputs)
    n_prog, longest = program_lengths(event, inputs)
    rows = ["| 표식 | 뜻 | 값 길이(글자) |", "|---|---|---|"]
    for name in MARKER_ORDER:
        if name == "식순표":
            ln = f"{n_prog}줄, 가장 긴 줄 {longest}자" if n_prog else "0 — 쓰지 않음"
        elif name == "교명":
            ln = f"{len(SCHOOL_EN)}"
        else:
            n = (lengths or {}).get(name, len(vals.get(name, "")))
            ln = str(n) if n else "0 — 쓰지 않음"
        rows.append(f"| {{{{{name}}}}} | {MARKER_HELP[name]} | {ln} |")
    return "\n".join(rows)


def concepts_for(inputs: PromoInputs, n: int) -> list[tuple[str, str]]:
    """시안 N개의 콘셉트(이름, 지시). 사용자 콘셉트가 있으면 맨 앞."""
    out: list[tuple[str, str]] = []
    if inputs.concept and inputs.concept.strip():
        out.append(("사용자 지시", inputs.concept.strip()))
    out += list(DEFAULT_CONCEPTS)
    while len(out) < n:
        out += list(DEFAULT_CONCEPTS)
    return out[:n]


EXAMPLE_HTML = (
    "```html\n<style>\n"
    ":root{--t-bg:var(--c-canvas);--t-fg:var(--c-ink);--t-accent:var(--c-primary);--t-deco:bar}\n"
    "main{display:grid;width:var(--page-w);height:var(--page-h);padding:var(--safe);gap:var(--sp-3);"
    "background:var(--t-bg);color:var(--t-fg);font-family:var(--font)}\n"
    ".title{font-size:var(--fs-display);font-weight:var(--w-bold);line-height:1.2;letter-spacing:-0.03em}\n"
    ".facts{font-size:var(--fs-body);line-height:1.7}\n"
    "[data-slot=\"qr\"]{width:var(--qr-side);height:var(--qr-side)}\n"
    "[data-slot=\"logo\"]{height:var(--logo-h)}\n"
    "</style>\n"
    "<main data-role=\"poster\">\n"
    "  <p data-role=\"eyebrow\">…</p>\n"
    "  <h1 class=\"title\" data-role=\"title\">{{행사명}}</h1>\n"
    "  <p data-role=\"subtitle\">…<strong>…</strong>…</p>\n"
    "  <div class=\"facts\" data-role=\"facts\"><p>일시 {{일시}}</p><p>장소 {{장소}}</p></div>\n"
    "  <div data-role=\"program\">{{식순표}}</div>\n"
    "  <p data-role=\"cta\">…</p>\n"
    "  <div data-slot=\"qr\"></div>\n"
    "  <p data-role=\"host\">{{주최}}</p>\n"
    "  <div data-slot=\"logo\"></div>\n"
    "  <div data-role=\"deco\" aria-hidden=\"true\"></div>\n"
    "</main>\n```"
)


def prompt_values(event: Event, inputs: PromoInputs, *, fmt: PromoFormat | None = None,
                  concept: tuple[str, str] | None = None, has_qr: bool = True) -> dict[str, str]:
    """지침 자리표시자 값(2-6 '보냄' 칸뿐). brief는 확인된 것만 넣는다(확인 안 되면 '없음')."""
    fmt = fmt or PROMO_FORMATS["a4_p"]
    brief = inputs.brief.strip() if inputs.brief_confirmed and inputs.brief.strip() else "없음"
    c_name, c_text = concept or ("자유", "판형과 행사 성격에 어울리게 자유롭게 구성한다.")
    return {
        "brief": brief,
        "headline": inputs.headline.strip() or "없음 — 행사 성격에 맞게 짧게 지어 쓴다",
        "subtitle": inputs.subtitle.strip() or "없음 — 필요하면 짧게 지어 쓴다",
        "concept_name": c_name,
        "concept": c_text,
        "format_label": fmt.label,
        "format_ratio": _ratio_text(fmt),
        "marker_table": marker_table(event, inputs),
        "qr_rule": ("QR 자리 `<div data-slot=\"qr\"></div>`를 정확히 1개 두고 가로·세로를 `var(--qr-side)` 이상으로 "
                    "잡는다. QR 옆이나 아래에 숫자 없는 짧은 신청 안내 말(예: 'QR로 신청하세요')을 둔다." if has_qr else
                    "모집 QR 주소가 없다. QR 자리 `<div data-slot=\"qr\"></div>`는 1개 두되 보이지 않아도 되는 "
                    "구석에 둔다(앱이 숨긴다)."),
        "example_html": EXAMPLE_HTML,
    }


def rewrite_values(base: dict[str, str], *, draft: str, feedback: str) -> dict[str, str]:
    return {**base, "draft": draft, "feedback": feedback}


# ---- 표식 ↔ 사실 조각(2-1 '문구 표', 2-5 '코드가 하는 것') -------------------------------------------

MARKER_RE = re.compile(r"\{\{\s*([^{}\s][^{}]*?)\s*\}\}")
# 사실 조각: <span class="fact" data-fact="일시">…</span>(정제기는 속성 순서를 지킨다. 순서가 바뀐 것도 받는다)
FACT_SPAN_RE = re.compile(
    r'<span(?=[^>]*\bclass="fact")(?=[^>]*\bdata-fact="([^"]+)")[^>]*>(.*?)</span>', re.S)


def fact_span(name: str, value: str) -> str:
    """templates.blocks.fact_span과 같은 꼴."""
    return f'<span class="fact" data-fact="{html.escape(name, quote=True)}">{html.escape(value, quote=False)}</span>'


def fill_markers(text: str, values: dict[str, str], program: str | None = None) -> str:
    """`{{X}}` → 사실 조각. 식순표는 program을 주면 그 HTML로(안 주면 표식 그대로). 모르는 표식은 그대로 둔다."""
    def rep(m: re.Match) -> str:
        name = m.group(1)
        if name == "식순표":
            return program if program is not None else m.group(0)
        if name in values:
            return fact_span(name, values[name])
        return m.group(0)
    return MARKER_RE.sub(rep, text or "")


def refill_spans(text: str, values: dict[str, str]) -> str:
    """현재본의 사실 조각 안 값을 지금 값으로 바꾼다(행사 사실이 바뀌어도 출력은 늘 지금 값)."""
    def rep(m: re.Match) -> str:
        name = html.unescape(m.group(1))
        if name in values:
            return fact_span(name, values[name])
        return m.group(0)
    return FACT_SPAN_RE.sub(rep, text or "")


def to_markers(text: str) -> str:
    """사실 조각 → `{{X}}`(이전 행사 대표 시안 가져오기 — 표식은 새 행사 값으로 끼워진다, 질문 30)."""
    return FACT_SPAN_RE.sub(lambda m: "{{" + html.unescape(m.group(1)) + "}}", text or "")
