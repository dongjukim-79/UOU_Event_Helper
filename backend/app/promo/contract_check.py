"""AI 시안 정적 계약 검사(docs/stage4-design.md 2-5 계약 9항·'재작성을 부르는 위반' 표, 6-1·6-3·6-5).

순서(2-5): 응답 받기 → **잘림 확인**(`extract_html`) → 정제(`sanitize`) → **정적 검사**(`check_contract`) →
렌더 → 렌더 검사 → 맞춤 고리 → 남은 '재작성' 위반이면 1회 재작성(`rewrite_request`) → 남은 것은 Finding으로.

결과(`Violation`)에는 **행사 사실을 넣지 않는다**: 위반 종류·위치(`data-role`·`data-slot`)·수치만. 재작성 요청
문구도 이것으로만 짓는다(2-5 '재작성 요청에는 위반 종류·위치·수치만').
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Iterable

from app.contracts import Finding, FindingKind, FindingLevel
from app.promo.sanitize import (
    MARKER, Decl, SanitizeResult, Tok, iter_decls, parse_decls, parse_stylesheet, serialize, tokenize,
)

# 2-5 계약 3: 표식
MARKERS = ("행사명", "일시", "시간", "장소", "주최", "대상", "신청", "문의", "식순표", "교명")
REQUIRED_MARKERS = ("행사명", "일시", "장소")
ROLES = ("eyebrow", "title", "subtitle", "facts", "program", "cta", "host", "deco")
ABS_UNITS = frozenset({"mm", "cm", "in", "pt", "pc", "q", "px"})
BORDER_PROPS = re.compile(r"^(border(-(top|right|bottom|left|block|inline)(-(start|end))?)?(-width)?|outline(-width)?)$")

# 2-2 테마 허용 짝(대비를 미리 계산한 3종). 값은 var(--c-*) 이름
THEME_PAIRS = (
    {"bg": {"canvas", "canvas-warm"}, "fg": {"ink", "primary"}, "accent": {"primary"}},     # 밝은 바탕
    {"bg": {"primary"}, "fg": {"on-dark"}, "accent": {"accent"}},                          # 초록 바탕
    {"bg": {"primary-deep"}, "fg": {"on-dark"}, "accent": {"accent"}},                     # 짙은 초록 바탕
)
TOKEN_HEX = {"#006b3c", "#004d2b", "#2e8b57", "#f2a900", "#58595b", "#1a1a1a", "#222222", "#ffffff", "#f7f7f5",
             "#fff", "#000", "#000000"}

_DIGIT = re.compile(r"[0-9０-９]")
_ORG_WORDS = re.compile(r"(?i)\b(university|department|office|college|institute|center|centre)\b|\bNo\.\s*\d*")
_UPPER_RUN = re.compile(r"\b[A-Z][A-Z0-9&'.-]*(?:[\s·•|/,:-]+[A-Z][A-Z0-9&'.-]*){2,}\b")


@dataclass
class Violation:
    """정적·렌더 계약 위반 한 건(문구·행사 사실 없음)."""
    code: str                    # 'marker_missing','slot_count','animation','font_token','abs_unit',…
    kind: FindingKind            # 남으면 낼 Finding 종류(2-5 표 '재작성 뒤에도 남으면')
    level: FindingLevel          # 남으면 낼 수준
    rewrite: bool                # 재작성 사유인가
    where: str = ""              # 'slot:qr', 'title', 'css', 'role'
    value: float | None = None
    message: str = ""            # 한국어 설명(행사 사실 없음)


# ---- 잘린 응답(2-5) ------------------------------------------------------------------------

_FENCE = re.compile(r"```html\s*\n(.*?)(```|\Z)", re.S | re.I)


def extract_html(text: str, finish_reason: str | None = None) -> tuple[str | None, bool]:
    """AI 응답에서 ```html 블록을 꺼낸다 → (HTML, 잘림 여부).

    잘림: finish_reason='length'이거나, 블록·`</main>`·`</style>`이 닫히지 않음."""
    text = text or ""
    m = _FENCE.search(text)
    if m:
        body = m.group(1)
        closed = m.group(2) == "```"
    elif "<main" in text:
        body, closed = text, True
    else:
        return None, finish_reason == "length"
    low = body.lower()
    truncated = (finish_reason == "length") or not closed or "</main>" not in low or \
        (("<style" in low) and "</style>" not in low)
    return body, truncated


# ---- 본문 훑기 -------------------------------------------------------------------------------

class _Scan(HTMLParser):
    """정제된 본문에서 data-role·data-slot 수, 표식 밖 보이는 글자, style 속성 선언을 모은다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.roles: list[str] = []
        self.slots: list[str] = []
        self.facts: list[str] = []
        self.text: list[str] = []
        self.inline_decls: list[tuple[str, Decl]] = []

    def handle_starttag(self, tag, attrs):
        self._open(tag, attrs, closed=False)

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs, closed=True)

    def _open(self, tag, attrs, closed):
        a = {k: (v or "") for k, v in attrs}
        where = tag
        if "data-role" in a:
            self.roles.append(a["data-role"])
            where = a["data-role"]
        if "data-slot" in a:
            self.slots.append(a["data-slot"])
            where = "slot:" + a["data-slot"]
        if a.get("style"):
            for d in parse_decls(tokenize(a["style"])):
                self.inline_decls.append((where, d))

    def handle_data(self, data):
        self.text.append(data)


# 사실 조각 — 출력 때 지금 값으로 다시 채워지는 것만(values.FACT_SPAN_RE·refill_spans와 같은 꼴, 이름은 정해진
# 표식만). 아무 요소에 data-fact만 붙인 글자는 다시 채워지지 않고 그대로 인쇄되므로 표식 밖 글자로 센다(검토 2026-11-17)
_FACT_SPAN = re.compile(r'<span(?=[^>]*\bclass="fact")(?=[^>]*\bdata-fact="([^"]+)")[^>]*>(.*?)</span>', re.S)


def _strip_facts(body: str) -> tuple[str, list[str]]:
    import html as _h
    names: list[str] = []

    def rep(m: re.Match) -> str:
        name = _h.unescape(m.group(1))
        if name in MARKERS and name != "식순표":
            names.append(name)
            return " "
        return m.group(0)
    return _FACT_SPAN.sub(rep, body or ""), names


def outside_text(body: str) -> str:
    """표식·사실 조각을 뺀 보이는 글자(6-1 '표식 밖 글자')."""
    s = _Scan()
    s.feed(_strip_facts(body)[0])
    s.close()
    return MARKER.sub(" ", " ".join(s.text))


# ---- 선언 검사 ---------------------------------------------------------------------------------

def _var_names(toks: list[Tok]) -> list[str]:
    out = []
    for k, t in enumerate(toks):
        if t.kind == "func" and t.value.lower() == "var":
            nxt = next((x for x in toks[k + 1:] if x.kind != "ws"), None)
            if nxt and nxt.kind == "ident":
                out.append(nxt.value)
    return out


def _font_size_ok(d: Decl) -> bool:
    toks = [t for t in d.value if t.kind != "ws"]
    if len(toks) == 1 and toks[0].kind == "ident" and toks[0].value.lower() in ("inherit", "initial", "unset"):
        return True
    if any(t.kind == "dim" and t.unit.lower() in ABS_UNITS for t in toks):
        return False
    names = _var_names(toks)
    if names and all(n.startswith("--fs-") for n in names):
        return True
    # em·% 배수는 부모 글자(토큰)를 따라가므로 --fs-scale이 그대로 듣는다
    return all(t.kind in ("pct",) or (t.kind == "dim" and t.unit.lower() in ("em",)) or t.kind == "num"
               for t in toks) and any(t.kind in ("pct", "dim") for t in toks)


def _font_family_ok(d: Decl) -> bool:
    toks = [t for t in d.value if t.kind != "ws"]
    if len(toks) == 1 and toks[0].kind == "ident" and toks[0].value.lower() in ("inherit", "initial", "unset"):
        return True
    return _var_names(toks) == ["--font"] and all(t.kind in ("func", "ident", ")") for t in toks)


def _abs_units(d: Decl) -> int:
    n = 0
    border = bool(BORDER_PROPS.match(d.prop))
    for t in d.value:
        if t.kind == "dim" and t.unit.lower() in ABS_UNITS:
            if border and t.unit.lower() == "px":
                try:
                    if 0 < float(t.value) <= 2:
                        continue
                except ValueError:
                    pass
            n += 1
    return n


def _theme(rules) -> dict[str, list[str]]:
    """`:root` 규칙의 --t-* 정의 → {bg: ['primary'], …}(var(--c-*) 이름만)."""
    out: dict[str, list[str]] = {}
    for ctx, d in iter_decls(rules):
        if not ctx or ctx[-1].strip() != ":root" or not d.prop.startswith("--t-"):
            continue
        key = d.prop[4:]
        names = [n[4:] for n in _var_names(d.value) if n.startswith("--c-")]
        raw = serialize(d.value).strip()
        out[key] = names if names else ([raw] if raw else [])
    return out


def theme_ok(theme: dict[str, list[str]]) -> bool:
    if not all(k in theme and theme[k] for k in ("bg", "fg", "accent", "deco")):
        return False
    for pair in THEME_PAIRS:
        if (len(theme["bg"]) == 1 and theme["bg"][0] in pair["bg"] and len(theme["fg"]) == 1 and
                theme["fg"][0] in pair["fg"] and len(theme["accent"]) == 1 and theme["accent"][0] in pair["accent"]):
            return True
    return False


# ---- 본 검사 ----------------------------------------------------------------------------------

def check_contract(res: SanitizeResult) -> list[Violation]:
    """정제 결과의 정적 계약 위반(2-5 표 '정적' 줄 전부 + 6-3·6-5 정적 항목)."""
    out: list[Violation] = []
    scan = _Scan()
    scan.feed(res.body)
    scan.close()

    # 1 표식(계약 3) — 표식 또는 data-fact 이름
    names = list(res.markers) + _strip_facts(res.body)[1]
    missing = [m for m in REQUIRED_MARKERS if m not in names]
    if missing:
        out.append(Violation("marker_missing", "표식", "오류", True, "marker", len(missing),
                             "필수 사실 표식이 빠졌습니다: " + "·".join("{{" + m + "}}" for m in missing)))
    unknown = sorted({m for m in res.markers if m not in MARKERS})
    if unknown:
        out.append(Violation("marker_unknown", "표식", "오류", True, "marker", len(unknown),
                             f"모르는 표식이 {len(unknown)}종 있습니다. 정해진 표식만 쓰세요."))
    dup = sorted({m for m in res.markers if res.markers.count(m) > 1})
    if dup:
        out.append(Violation("marker_dup", "표식", "정보", False, "marker", len(dup),
                             "같은 표식을 두 번 이상 썼습니다: " + "·".join("{{" + m + "}}" for m in dup)))
    # 2 로고·QR 자리(계약 4)
    for slot in ("logo", "qr"):
        n = scan.slots.count(slot)
        if n != 1:
            out.append(Violation("slot_count", "슬롯", "오류", True, f"slot:{slot}", n,
                                 f'data-slot="{slot}" 자리가 {n}개입니다(정확히 1개).'))
    # 3 data-role(계약 2)
    if not scan.roles or "title" not in scan.roles:
        out.append(Violation("role_missing", "슬롯", "오류", True, "role", len(scan.roles),
                             "data-role 블록이 없거나 title 블록이 없습니다(판형 변환이 내용을 옮기지 못함)."))
    # 4 애니메이션·filter(계약 6) — 정제기가 지운 수
    anim = res.removed.get("animation", 0) + res.removed.get("keyframes", 0)
    if anim:
        out.append(Violation("animation", "애니메이션", "주의", True, "css", anim,
                             f"animation·transition·@keyframes {anim}개를 지웠습니다."))
    if res.removed.get("filter"):
        out.append(Violation("filter", "금지 요소", "주의", True, "css", res.removed["filter"],
                             f"filter·backdrop-filter {res.removed['filter']}개를 지웠습니다(PDF에서 글자까지 그림이 됨)."))
    # 5 토큰(계약 5·8) — <style>과 style= 속성 모두
    rules = parse_stylesheet(res.css)
    decls: list[tuple[str, Decl]] = [(" ".join(c), d) for c, d in iter_decls(rules)] + scan.inline_decls
    bad_font = [w for w, d in decls if d.prop in ("font-family",) and not _font_family_ok(d)]
    bad_font += [w for w, d in decls if d.prop == "font" and "--font" not in _var_names(d.value)]
    if bad_font:
        out.append(Violation("font_token", "토큰", "주의", True, "css", len(bad_font),
                             f"토큰 밖 글꼴 지정이 {len(bad_font)}곳 있습니다(var(--font)만)."))
    bad_size = [w for w, d in decls if d.prop == "font-size" and not _font_size_ok(d)]
    if bad_size:
        out.append(Violation("font_size_token", "토큰", "주의", True, "css", len(bad_size),
                             f"글자 크기가 var(--fs-*)가 아닌 곳이 {len(bad_size)}곳 있습니다."))
    abs_n = sum(_abs_units(d) for _, d in decls if not d.prop.startswith("--"))
    if abs_n:
        out.append(Violation("abs_unit", "토큰", "주의", True, "css", abs_n,
                             f"절대 길이 단위(mm·px·pt 등)를 {abs_n}번 썼습니다. 판형 변환에서 내용이 원래 크기로 "
                             "남을 수 있어 같은 비율 판형에도 틀을 씁니다."))
    th = _theme(rules)
    if not all(th.get(k) for k in ("bg", "fg", "accent", "deco")):
        out.append(Violation("theme_missing", "토큰", "주의", True, "css", None,
                             ":root에 테마 변수(--t-bg·--t-fg·--t-accent·--t-deco)가 없습니다. 밝은 바탕 짝으로 대신합니다."))
    elif not theme_ok(th):
        out.append(Violation("theme_pair", "토큰", "주의", True, "css", None,
                             "테마 변수가 허용 짝(밝은 바탕·초록 바탕·짙은 초록 바탕) 밖입니다. 밝은 바탕 짝으로 대신합니다."))
    if res.removed.get("gradient"):
        out.append(Violation("gradient", "토큰", "주의", False, "css", res.removed["gradient"],
                             f"그라디언트 {res.removed['gradient']}개를 지웠습니다(학교 디자인 규칙: 장식 그라디언트 금지)."))
    hexes = set()
    for _, d in decls:
        for t in d.value:
            if t.kind == "hash" and re.fullmatch(r"[0-9a-fA-F]{3}|[0-9a-fA-F]{6}", t.value):
                if "#" + t.value.lower() not in TOKEN_HEX:
                    hexes.add(t.value.lower())
            if t.kind == "func" and t.value.lower() in ("rgb", "rgba", "hsl", "hsla"):
                hexes.add(t.value.lower())
    if hexes:
        out.append(Violation("hex_color", "토큰", "정보", False, "css", len(hexes),
                             f"토큰 밖 색을 {len(hexes)}가지 썼습니다(var(--c-*)·var(--t-*)만)."))
    # 6 표식 밖 숫자·날짜(계약 3)·영문 기관명(계약 9)
    txt = outside_text(res.body)
    nd = len(_DIGIT.findall(txt))
    if nd:
        out.append(Violation("digits_outside", "표식", "주의", True, "text", nd,
                             "표식 밖 글자에 숫자(날짜·시각·연도·회차·D-n 등)가 있습니다. 사실은 표식으로만 씁니다."))
    org = len(_ORG_WORDS.findall(txt)) + len(_UPPER_RUN.findall(txt))
    if org:
        out.append(Violation("org_name", "교명", "주의", True, "text", org,
                             "영문 기관명·시리즈명처럼 보이는 문구가 있습니다. 교명은 {{교명}} 표식으로만 씁니다."))
    # 7 정제기가 지운 것(정보)
    ext = res.removed.get("external", 0) + res.removed.get("script", 0)
    if ext:
        out.append(Violation("removed_external", "외부 자원", "정보", False, "html", ext,
                             f"외부 자원·스크립트 {ext}개를 지웠습니다."))
    if res.removed.get("content_text"):
        out.append(Violation("content_text", "표식", "주의", True, "css", res.removed["content_text"],
                             f"CSS content로 쓴 글자 {res.removed['content_text']}곳을 지웠습니다(::before·::after 글자는 "
                             "검사를 빠져나갑니다). 글자는 본문에 쓰세요."))
    forb = sum(res.removed.get(k, 0) for k in ("forbidden", "function", "page", "at_rule"))
    if forb:
        out.append(Violation("removed_forbidden", "금지 요소", "정보", False, "html", forb,
                             f"허용되지 않는 요소·규칙 {forb}개를 지웠습니다."))
    return out


def needs_rewrite(violations: Iterable[Violation]) -> list[Violation]:
    return [v for v in violations if v.rewrite]


def uses_frame_for_same_ratio(violations: Iterable[Violation]) -> bool:
    """절대 단위가 남은 시안은 같은 방향·비율 판형에도 틀을 쓴다(2-7)."""
    return any(v.code == "abs_unit" for v in violations)


# 렌더 단계에서 재작성을 부르는 측정(2-5 표 '렌더' 줄)
RENDER_REWRITE = {
    "fit_failed": ("넘침", "오류", "맞춤 고리 뒤에도 넘침·겹침이 남았습니다"),
    "qr_small": ("QR", "주의", "QR 한 변이 판형 하한보다 작습니다"),
    "qr_module": ("QR", "주의", "QR 모듈이 하한보다 작습니다"),
    "logo_small": ("로고", "주의", "로고 높이가 판형 하한보다 작습니다"),
    "slot_hidden": ("슬롯", "오류", "자리(로고·QR·사실 표식)가 그려지지 않습니다"),
    "slot_missing": ("슬롯", "오류", "자리가 없습니다"),
}


def render_violations(issues: Iterable) -> list[Violation]:
    """렌더 측정(PromoIssue) 중 재작성 사유(2-5 표 '렌더' 줄)."""
    out: list[Violation] = []
    for i in issues:
        d = i if isinstance(i, dict) else {"check": i.check, "where": i.where, "value": i.value}
        check, where, value = d.get("check"), d.get("where"), d.get("value")
        if check in RENDER_REWRITE:
            kind, level, msg = RENDER_REWRITE[check]
            out.append(Violation(check, kind, level, True, where or "", value, msg))
    return out


def rewrite_request(violations: Iterable[Violation]) -> str:
    """재작성 요청 본문(위반 종류·위치·수치만 — 행사 사실 없음)."""
    lines = []
    for v in violations:
        if not v.rewrite:
            continue
        loc = f" [{v.where}]" if v.where else ""
        num = f" (수치 {v.value:g})" if isinstance(v.value, (int, float)) else ""
        lines.append(f"- {v.kind}{loc}: {v.message}{num}")
    return "\n".join(dict.fromkeys(lines))


def to_findings(violations: Iterable[Violation], *, after_rewrite: bool = True) -> list[Finding]:
    """남은 위반 → Finding(2-5 표 '재작성 뒤에도 남으면'). after_rewrite=False면 재작성 대상은 내지 않는다."""
    out = []
    for v in violations:
        if v.rewrite and not after_rewrite:
            continue
        out.append(Finding(level=v.level, kind=v.kind, message=v.message, excerpt=v.where))
    return out


# ---- 판형별 문구 덮어쓰기(검토 2026-11-17) ---------------------------------------------------------

def text_violations(text: str) -> list[Violation]:
    """글자 한 덩이(표식 그대로)의 표식 밖 숫자·영문 기관명 — 덮어쓰기·자유 글에 쓴다."""
    import html as _h
    flat = MARKER.sub(" ", _h.unescape(re.sub(r"<[^>]+>", " ", text or "")))
    out: list[Violation] = []
    nd = len(_DIGIT.findall(flat))
    if nd:
        out.append(Violation("digits_outside", "표식", "주의", False, "text", nd,
                             "표식 밖 글자에 숫자(날짜·시각·연도·회차·D-n 등)가 있습니다. 사실은 표식으로만 씁니다."))
    org = len(_ORG_WORDS.findall(flat)) + len(_UPPER_RUN.findall(flat))
    if org:
        out.append(Violation("org_name", "교명", "주의", False, "text", org,
                             "영문 기관명·시리즈명처럼 보이는 문구가 있습니다. 교명은 {{교명}} 표식으로만 씁니다."))
    return out


def override_findings(table: dict[str, str] | None, prefix: str) -> list[Finding]:
    """판형별 문구 덮어쓰기 표({'cta#0': 글자}) → 표식 밖 숫자·영문 기관명 '주의'. 덮어쓰기는 표식 집합만 맞으면
    받으므로 지은 회차·연도가 그대로 인쇄되는 것을 여기서 알린다(6-1)."""
    out: list[Finding] = []
    for key, text in sorted((table or {}).items()):
        for v in text_violations(text):
            out.append(Finding(level=v.level, kind=v.kind, message=f"{prefix} · 문구 덮어쓰기({key}): {v.message}",
                               excerpt=key))
    return out
