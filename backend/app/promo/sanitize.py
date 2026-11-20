"""AI·사용자 HTML 정제기(docs/stage4-design.md 2-5 '코드가 하는 것', 6-5, 9장 '정제기').

표준 라이브러리 `html.parser`로 **허용 목록 태그·속성만 다시 짓는다**. 지운 것은 종류별로 센다
(문구는 남기지 않는다 — 6-5 '외부 자원'·'금지 요소' 정보, 2-5 재작성 표).

- HTML: `on*=`·`javascript:`·`<script>`·`<img>`·`<link>`·`<iframe>`·폼 요소를 지운다. `<head>`·`<body>`·
  `<html>`은 벗기고 안의 `<style>`은 살린다. 모르는 태그는 벗기고(글자는 남김) 위험한 태그는 내용째 지운다.
- CSS(`<style>`과 모든 `style=` 속성에 같은 정제): **토큰 단위**로 다룬다. CSS 이스케이프(`\\75 rl(`,
  `@\\69mport`)를 먼저 풀어 판정하고 다시 이스케이프해 쓴다. at-rule은 `@media print`만 남긴다. 함수는 허용
  목록 밖이면 그 선언을 지운다(`url(#id)`만 허용). 따옴표 문자열 안의 URL(`image-set("https://…" 1x)`)도 지운다.
  `animation*`·`transition*`·`filter`·`backdrop-filter` 선언과 `@keyframes`도 지운다(2-5 계약 6 —
  지운 수는 정적 검사가 재작성 사유로 쓴다). 그라디언트는 질문 8 확정(쓰지 않음)으로 허용 목록 밖이다.
- 인라인 SVG: 도형 태그·속성만 다시 짓는다. `href`·`xlink:href`는 `#id`만, `<image>`·`<use href="외부">`·
  `<foreignObject>`·`<text>`는 지운다.
- 정제 뒤 `<main>`이 없거나 표식(`{{…}}`·`data-fact`)이 하나도 없으면 `PromoHtmlError`(422 `promo_html`).

구현 차이(2026-11-17, 엔진 R): 허용 함수에 `var·calc·min·max·clamp·url(#id)` 말고도 네트워크를 부르지 않는
배치·변형·색 함수(`repeat`·`minmax`·`fit-content`·`translate*`·`rotate*`·`scale*`·`skew*`·`rgb(a)`·`hsl(a)`)를
더했다. 이것까지 지우면 grid 배치·장식 회전이 통째로 사라진다. 토큰 밖 색은 정적 검사가 '토큰'으로 따로 센다.
"""
from __future__ import annotations

import html as html_mod
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser

# ---- 오류 ---------------------------------------------------------------------------------


class PromoHtmlError(ValueError):
    """정제 뒤 쓸 수 없는 HTML(main 없음·표식 전부 없음). API는 422 `promo_html`로 낸다."""
    code = "promo_html"
    status = 422


# ---- CSS 토큰 -----------------------------------------------------------------------------

@dataclass
class Tok:
    kind: str          # ws ident func at hash str badstr url num pct dim delim { } ( ) [ ] : ; ,
    value: str = ""
    unit: str = ""     # dim 단위

    def __repr__(self) -> str:  # pragma: no cover - 디버그용
        return f"Tok({self.kind!r},{self.value!r}{',' + self.unit if self.unit else ''})"


_HEX = set("0123456789abcdefABCDEF")
_PUNCT = {"{", "}", "(", ")", "[", "]", ":", ";", ","}


def _name_char(c: str) -> bool:
    return c.isalnum() or c in "-_" or ord(c) >= 0x80


def _name_start(c: str) -> bool:
    return c.isalpha() or c == "_" or ord(c) >= 0x80


class _Lexer:
    def __init__(self, s: str) -> None:
        s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n").replace("\x00", "\ufffd")
        self.s = s
        self.i = 0
        self.n = len(s)

    def peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.s[j] if j < self.n else ""

    def valid_escape(self, k: int = 0) -> bool:
        return self.peek(k) == "\\" and self.peek(k + 1) not in ("\n", "")

    def ident_start(self, k: int = 0) -> bool:
        c = self.peek(k)
        if c == "-":
            c2 = self.peek(k + 1)
            return _name_start(c2) or c2 == "-" or self.valid_escape(k + 1) if c2 else False
        if c == "\\":
            return self.valid_escape(k)
        return bool(c) and _name_start(c)

    def escape(self) -> str:
        # self.s[self.i] 다음 글자부터(역슬래시는 이미 먹음)
        c = self.peek()
        if not c:
            return "\ufffd"
        if c in _HEX:
            j = self.i
            while j < self.n and j - self.i < 6 and self.s[j] in _HEX:
                j += 1
            cp = int(self.s[self.i:j], 16)
            self.i = j
            if self.peek() in (" ", "\t", "\n"):
                self.i += 1
            if cp == 0 or 0xD800 <= cp <= 0xDFFF or cp > 0x10FFFF:
                return "\ufffd"
            return chr(cp)
        self.i += 1
        return c

    def name(self) -> str:
        out = []
        while self.i < self.n:
            c = self.s[self.i]
            if _name_char(c):
                out.append(c)
                self.i += 1
            elif self.valid_escape():
                self.i += 1
                out.append(self.escape())
            else:
                break
        return "".join(out)

    def string(self, q: str) -> Tok:
        out = []
        while self.i < self.n:
            c = self.s[self.i]
            self.i += 1
            if c == q:
                return Tok("str", "".join(out))
            if c == "\n":
                self.i -= 1
                return Tok("badstr", "".join(out))
            if c == "\\":
                nxt = self.peek()
                if nxt == "":
                    continue
                if nxt == "\n":
                    self.i += 1
                    continue
                out.append(self.escape())
            else:
                out.append(c)
        return Tok("str", "".join(out))

    def number(self) -> str:
        j = self.i
        if self.peek() in "+-":
            self.i += 1
        while self.peek().isdigit():
            self.i += 1
        if self.peek() == "." and self.peek(1).isdigit():
            self.i += 1
            while self.peek().isdigit():
                self.i += 1
        if self.peek() in "eE" and (self.peek(1).isdigit() or (self.peek(1) in "+-" and self.peek(2).isdigit())):
            self.i += 2
            while self.peek().isdigit():
                self.i += 1
        return self.s[j:self.i]

    def starts_number(self) -> bool:
        c, c1, c2 = self.peek(), self.peek(1), self.peek(2)
        if c in "+-":
            return c1.isdigit() or (c1 == "." and c2.isdigit())
        if c == ".":
            return c1.isdigit()
        return c.isdigit()

    def url_rest(self) -> Tok:
        while self.peek() in (" ", "\t", "\n"):
            self.i += 1
        out = []
        while self.i < self.n:
            c = self.s[self.i]
            if c == ")":
                self.i += 1
                return Tok("url", "".join(out).rstrip())
            if c == "\\" and self.valid_escape():
                self.i += 1
                out.append(self.escape())
                continue
            out.append(c)
            self.i += 1
        return Tok("url", "".join(out).rstrip())

    def tokens(self) -> list[Tok]:
        out: list[Tok] = []
        while self.i < self.n:
            c = self.s[self.i]
            if c in " \t\n":
                while self.peek() in (" ", "\t", "\n") and self.peek():
                    self.i += 1
                out.append(Tok("ws", " "))
            elif c == "/" and self.peek(1) == "*":
                end = self.s.find("*/", self.i + 2)
                self.i = self.n if end < 0 else end + 2
            elif c in "\"'":
                self.i += 1
                out.append(self.string(c))
            elif c == "#":
                if _name_char(self.peek(1)) or self.valid_escape(1):
                    self.i += 1
                    out.append(Tok("hash", self.name()))
                else:
                    self.i += 1
                    out.append(Tok("delim", "#"))
            elif self.starts_number():
                num = self.number()
                if self.ident_start():
                    out.append(Tok("dim", num, self.name()))
                elif self.peek() == "%":
                    self.i += 1
                    out.append(Tok("pct", num))
                else:
                    out.append(Tok("num", num))
            elif self.ident_start():
                nm = self.name()
                if self.peek() == "(":
                    self.i += 1
                    if nm.lower() == "url":
                        j = self.i
                        while j < self.n and self.s[j] in " \t\n":
                            j += 1
                        if j < self.n and self.s[j] in "\"'":
                            out.append(Tok("func", nm))
                        else:
                            out.append(self.url_rest())
                    else:
                        out.append(Tok("func", nm))
                else:
                    out.append(Tok("ident", nm))
            elif c == "@":
                self.i += 1
                if self.ident_start():
                    out.append(Tok("at", self.name()))
                else:
                    out.append(Tok("delim", "@"))
            elif c == "\\":
                if self.valid_escape():
                    out.append(Tok("ident", self.name()))
                else:
                    self.i += 1
                    out.append(Tok("delim", "\\"))
            elif c == "<" and self.s.startswith("<!--", self.i):
                self.i += 4
            elif c == "-" and self.s.startswith("-->", self.i):
                self.i += 3
            elif c in _PUNCT:
                self.i += 1
                out.append(Tok(c))
            else:
                self.i += 1
                out.append(Tok("delim", c))
        return out


def tokenize(css: str) -> list[Tok]:
    return _Lexer(css or "").tokens()


# ---- 직렬화 ------------------------------------------------------------------------------

def _esc_name(s: str, *, hash_value: bool = False) -> str:
    out = []
    for k, c in enumerate(s):
        if (c.isascii() and (c.isalnum() or c in "-_")) or (ord(c) >= 0x80 and c not in "\u2028\u2029"):
            # 첫 글자 숫자, '-' 다음 숫자는 숫자로 다시 읽히므로 이스케이프한다(#000 같은 해시 값은 그대로)
            if not hash_value and c.isdigit() and (k == 0 or (k == 1 and s[0] == "-")):
                out.append(f"\\{ord(c):x} ")
            else:
                out.append(c)
        else:
            out.append(f"\\{ord(c):x} ")
    return "".join(out)


def _esc_str(s: str) -> str:
    out = ['"']
    for c in s:
        if c in '"\\<>\n&' or ord(c) < 0x20:
            out.append(f"\\{ord(c):x} ")
        else:
            out.append(c)
    out.append('"')
    return "".join(out)


# 이어 쓰면 다른 토큰으로 합쳐지는 짝(CSS Syntax 3 '토큰 직렬화' 표). 주석을 버린 뒤 그대로 이어 붙이면
# 'url' + '(' → url( 함수, '@' + 'import' → @import, '/' + '*' → 주석 시작이 되어 정제를 우회한다(검토 2026-11-17).
_WORDISH = frozenset({"ident", "func", "url", "num", "pct", "dim"})


_LOCAL_REF = re.compile(r"#[A-Za-z0-9_-]{1,64}")


def _needs_sep(prev: Tok, cur: Tok) -> bool:
    pk, ck = prev.kind, cur.kind
    pd = prev.value if pk == "delim" else ""
    cd = cur.value if ck == "delim" else ""
    if pd == "/" and cd == "*":
        return True
    if pk == "ident" and (ck == "(" or ck in _WORDISH or cd in ("-", "%")):
        return True
    if pk in ("at", "hash", "dim") and (ck in _WORDISH or cd in ("-", "%")):
        return True
    if pd in ("#", "-", "@", "\\", "<") and (ck in _WORDISH or cd == "-"):
        return True
    if pk == "num" and (ck in _WORDISH or cd == "%"):
        return True
    if pd in (".", "+") and ck in ("num", "pct", "dim"):
        return True
    return False


def serialize(toks: list[Tok]) -> str:
    out: list[str] = []
    prev: Tok | None = None
    for t in toks:
        k = t.kind
        if prev is not None and k != "ws" and _needs_sep(prev, t):
            out.append("/**/")
        prev = None if k == "ws" else t
        if k == "ws":
            out.append(" ")
        elif k == "ident":
            out.append(_esc_name(t.value))
        elif k == "func":
            out.append(_esc_name(t.value) + "(")
        elif k == "at":
            out.append("@" + _esc_name(t.value))
        elif k == "hash":
            out.append("#" + _esc_name(t.value, hash_value=True))
        elif k in ("str", "badstr"):
            out.append(_esc_str(t.value))
        elif k == "url":
            out.append("url(" + (t.value if _LOCAL_REF.fullmatch(t.value) else _esc_str(t.value)) + ")")
        elif k == "num":
            out.append(t.value)
        elif k == "pct":
            out.append(t.value + "%")
        elif k == "dim":
            u = _esc_name(t.unit)
            if u[:1] in ("e", "E") and (u[1:2].isdigit() or (u[1:2] in ("+", "-") and u[2:3].isdigit())):
                # '1' + 'e3' → '1e3'(지수 숫자)으로 다시 읽히지 않게
                u = f"\\{ord(u[0]):x} " + u[1:]
            out.append(t.value + u)
        elif k == "delim":
            if t.value in ("<", "\\"):         # '</style>' 끼워 넣기 방지('>'는 자식 결합자라 그대로)
                out.append(f"\\{ord(t.value):x} ")
            else:
                out.append(t.value)
        else:
            out.append(k)
    return "".join(out).strip()


# ---- 규칙 나누기 -----------------------------------------------------------------------------

@dataclass
class Decl:
    prop: str                 # 소문자(사용자 정의 속성 --x는 그대로)
    value: list[Tok]
    important: bool = False

    @property
    def text(self) -> str:
        return serialize(self.value)


@dataclass
class Rule:
    kind: str                       # 'qualified' | 'at'
    prelude: list[Tok]
    decls: list[Decl] = field(default_factory=list)
    rules: list["Rule"] = field(default_factory=list)
    at: str = ""                    # at-rule 이름(소문자)
    has_block: bool = False

    @property
    def selector(self) -> str:
        return serialize(self.prelude)


_OPEN = {"{": "}", "(": ")", "[": "]", "func": ")"}


def _block(toks: list[Tok], i: int) -> tuple[list[Tok], int]:
    """toks[i]가 '{'일 때 짝 '}'까지(바깥 괄호 제외)와 다음 위치."""
    depth = 0
    j = i
    stack: list[str] = []
    while j < len(toks):
        t = toks[j]
        k = t.kind
        if k in ("{", "(", "["):
            stack.append(_OPEN[k])
        elif k == "func":
            stack.append(")")
        elif k in ("}", ")", "]"):
            if stack and stack[-1] == k:
                stack.pop()
            if not stack:
                return toks[i + 1:j], j + 1
        j += 1
        depth += 1
    return toks[i + 1:], len(toks)


def _split_top(toks: list[Tok], sep: str) -> list[list[Tok]]:
    parts: list[list[Tok]] = [[]]
    stack: list[str] = []
    for t in toks:
        k = t.kind
        if k in ("{", "(", "[", "func"):
            stack.append(")" if k == "func" else _OPEN[k])
        elif k in ("}", ")", "]") and stack and stack[-1] == k:
            stack.pop()
        if k == sep and not stack:
            parts.append([])
            continue
        parts[-1].append(t)
    return parts


def _strip_ws(toks: list[Tok]) -> list[Tok]:
    a, b = 0, len(toks)
    while a < b and toks[a].kind == "ws":
        a += 1
    while b > a and toks[b - 1].kind == "ws":
        b -= 1
    return toks[a:b]


def parse_decls(toks: list[Tok]) -> list[Decl]:
    out: list[Decl] = []
    for part in _split_top(toks, ";"):
        part = _strip_ws(part)
        if not part or part[0].kind != "ident":
            continue
        k = 1
        while k < len(part) and part[k].kind == "ws":
            k += 1
        if k >= len(part) or part[k].kind != ":":
            continue
        val = _strip_ws(part[k + 1:])
        important = False
        # 끝의 !important
        if len(val) >= 2 and val[-1].kind == "ident" and val[-1].value.lower() == "important":
            j = len(val) - 2
            while j >= 0 and val[j].kind == "ws":
                j -= 1
            if j >= 0 and val[j].kind == "delim" and val[j].value == "!":
                important = True
                val = _strip_ws(val[:j])
        name = part[0].value
        out.append(Decl(prop=name if name.startswith("--") else name.lower(), value=val, important=important))
    return out


def parse_rules(toks: list[Tok]) -> list[Rule]:
    rules: list[Rule] = []
    i = 0
    n = len(toks)
    while i < n:
        t = toks[i]
        if t.kind in ("ws", ";", "}"):
            i += 1
            continue
        if t.kind == "at":
            j = i + 1
            prelude: list[Tok] = []
            while j < n and toks[j].kind not in (";", "{"):
                if toks[j].kind in ("(", "[", "func"):
                    inner, j2 = _block(toks, j)
                    prelude.extend(toks[j:j2])
                    j = j2
                    continue
                prelude.append(toks[j])
                j += 1
            r = Rule(kind="at", prelude=_strip_ws(prelude), at=t.value.lower())
            if j < n and toks[j].kind == "{":
                body, j = _block(toks, j)
                r.has_block = True
                if r.at in ("media", "supports", "container", "layer", "document", "-moz-document"):
                    r.rules = parse_rules(body)
                else:
                    r.decls = parse_decls(body)
            else:
                j += 1
            rules.append(r)
            i = j
            continue
        j = i
        prelude = []
        while j < n and toks[j].kind != "{":
            if toks[j].kind in ("(", "[", "func"):
                _, j2 = _block(toks, j)
                prelude.extend(toks[j:j2])
                j = j2
                continue
            prelude.append(toks[j])
            j += 1
        if j >= n:
            break
        body, j = _block(toks, j)
        rules.append(Rule(kind="qualified", prelude=_strip_ws(prelude), decls=parse_decls(body), has_block=True))
        i = j
    return rules


def parse_stylesheet(css: str) -> list[Rule]:
    return parse_rules(tokenize(css))


def iter_decls(rules: list[Rule], context: tuple[str, ...] = ()):
    """(선택자 맥락, Decl) — 정적 검사가 쓴다."""
    for r in rules:
        if r.kind == "qualified":
            for d in r.decls:
                yield context + (r.selector,), d
        else:
            yield from iter_decls(r.rules, context + ("@" + r.at + " " + serialize(r.prelude),))
            for d in r.decls:
                yield context + ("@" + r.at,), d


# ---- CSS 정제 ------------------------------------------------------------------------------

ALLOWED_FUNCS = frozenset({
    "var", "calc", "min", "max", "clamp",
    # 구현 차이(머리말): 네트워크를 부르지 않는 배치·변형·색 함수
    "repeat", "minmax", "fit-content",
    "translate", "translatex", "translatey", "rotate", "scale", "scalex", "scaley", "skew", "skewx", "skewy",
    "rgb", "rgba", "hsl", "hsla",
})
GRADIENT_FUNCS = frozenset({"linear-gradient", "radial-gradient", "conic-gradient", "repeating-linear-gradient",
                            "repeating-radial-gradient", "repeating-conic-gradient"})
EXTERNAL_FUNCS = frozenset({"url", "image-set", "-webkit-image-set", "image", "element", "-moz-element", "cross-fade",
                            "-webkit-cross-fade", "paint", "src", "expression"})
ANIM_PROPS = re.compile(r"^(-webkit-|-moz-)?(animation|transition)(-.*)?$")
FILTER_PROPS = frozenset({"filter", "backdrop-filter", "-webkit-backdrop-filter", "-webkit-filter"})
EXTERNAL_PROPS = frozenset({"behavior", "-moz-binding"})
_URLISH = re.compile(r"(?i)(^\s*//|[a-z][a-z0-9+.-]*:)")   # 'https:', 'data:', 'javascript:', '//host'


def _string_external(s: str) -> bool:
    s = s.strip()
    return bool(re.match(r"(?i)^(https?|ftp|data|javascript|file|blob):", s) or s.startswith("//") or "://" in s)


def _check_value(toks: list[Tok]) -> str | None:
    """선언 값에서 지울 까닭(분류) 하나. 없으면 None."""
    for k, t in enumerate(toks):
        if t.kind == "url":
            if not t.value.strip().startswith("#"):
                return "external"
        elif t.kind == "func":
            nm = t.value.lower()
            if nm == "url":
                nxt = next((x for x in toks[k + 1:] if x.kind != "ws"), None)
                if not (nxt and nxt.kind == "str" and nxt.value.strip().startswith("#")):
                    return "external"
            elif nm in GRADIENT_FUNCS:
                return "gradient"
            elif nm in EXTERNAL_FUNCS:
                return "external"
            elif nm not in ALLOWED_FUNCS:
                return "function"
        elif t.kind in ("str", "badstr") and _string_external(t.value):
            return "external"
    return None


def _clean_decls(decls: list[Decl], removed: Counter) -> list[Decl]:
    out = []
    for d in decls:
        p = d.prop.lower()
        if ANIM_PROPS.match(p):
            removed["animation"] += 1
            continue
        if p in FILTER_PROPS:
            removed["filter"] += 1
            continue
        if p in EXTERNAL_PROPS:
            removed["external"] += 1
            continue
        why = _check_value(d.value)
        if why:
            removed[why] += 1
            continue
        if any(t.kind in ("{", "}") for t in d.value):
            # 괄호 안에 갇힌 중괄호 — 다시 읽으면 규칙 경계가 달라진다(정제가 멱등이 아니게 됨). 그 선언은 버린다
            removed["forbidden"] += 1
            continue
        if p == "content" and any(t.kind in ("str", "badstr") and any(c.isalnum() for c in t.value)
                                  for t in d.value):
            # ::before·::after로 그린 글자는 표식 밖 숫자·교명 검사와 사실 대조를 모두 빠져나간다(검토
            # 2026-11-17). 글자·숫자가 든 content 문자열은 지운다(빈 문자열·기호 장식은 둔다)
            removed["content_text"] += 1
            continue
        out.append(d)
    return out


def _decls_css(decls: list[Decl]) -> str:
    return ";".join(f"{_esc_name(d.prop)}:{d.text}{' !important' if d.important else ''}" for d in decls)


def _selector_ok(prelude: list[Tok]) -> bool:
    for t in prelude:
        if t.kind == "url" or (t.kind in ("str", "badstr") and _string_external(t.value)):
            return False
        if t.kind == "func" and t.value.lower() in EXTERNAL_FUNCS:
            return False
    return True


def _clean_rules(rules: list[Rule], removed: Counter, nested: bool = False) -> list[str]:
    out: list[str] = []
    for r in rules:
        if r.kind == "at":
            name = r.at
            pre = serialize(r.prelude).strip().lower()
            if name == "media" and pre == "print" and not nested:
                inner = _clean_rules(r.rules, removed, nested=True)
                if inner:
                    out.append("@media print{" + "".join(inner) + "}")
                continue
            if name in ("import", "font-face", "namespace"):
                removed["external"] += 1
            elif name in ("keyframes", "-webkit-keyframes", "-moz-keyframes"):
                removed["keyframes"] += 1
            elif name == "page":
                removed["page"] += 1
            else:
                removed["at_rule"] += 1
            continue
        if not _selector_ok(r.prelude):
            removed["external"] += 1
            continue
        decls = _clean_decls(r.decls, removed)
        sel = serialize(r.prelude)
        if sel and decls:
            out.append(sel + "{" + _decls_css(decls) + "}")
    return out


def sanitize_css(css: str, removed: Counter | None = None) -> str:
    """스타일시트 정제. removed에 지운 수를 더한다."""
    removed = removed if removed is not None else Counter()
    return "".join(_clean_rules(parse_stylesheet(css), removed))


def sanitize_style_attr(value: str, removed: Counter | None = None) -> str:
    removed = removed if removed is not None else Counter()
    return _decls_css(_clean_decls(parse_decls(tokenize(value)), removed))


# ---- HTML 정제 ------------------------------------------------------------------------------

HTML_TAGS = frozenset({
    "main", "div", "section", "article", "header", "footer", "aside", "p", "h1", "h2", "h3", "h4", "h5", "h6",
    "span", "strong", "em", "b", "i", "small", "br", "ul", "ol", "li", "dl", "dt", "dd", "table", "thead", "tbody",
    "tfoot", "tr", "th", "td", "figure", "figcaption", "blockquote", "sup", "sub", "mark", "hr", "wbr",
})
VOID = frozenset({"br", "hr", "wbr"})
# 내용째 지움(글자도 남기지 않는다)
DROP_WITH_CONTENT = {
    "script": "script", "noscript": "forbidden", "template": "forbidden", "iframe": "external",
    "frameset": "external", "object": "external", "applet": "external",
    "title": None, "textarea": "forbidden", "select": "forbidden", "button": "forbidden", "video": "external",
    "audio": "external", "canvas": "forbidden", "picture": "external", "math": "forbidden", "svg:style": "forbidden",
    "foreignobject": "forbidden", "text": "forbidden", "tspan": "forbidden", "textpath": "forbidden",
    "image": "external", "animate": "animation", "set": "animation", "animatetransform": "animation",
    "animatemotion": "animation", "filter": "filter", "pattern": "forbidden", "marker": "forbidden",
    "mask": "forbidden", "clippath": "forbidden", "lineargradient": "gradient", "radialgradient": "gradient",
    "stop": "gradient", "desc": None, "metadata": None, "symbol": "forbidden", "head:title": None,
}
VOID_DROP = {"img": "external", "embed": "external", "frame": "external", "link": "external", "meta": None, "base": "external", "input": "forbidden",
             "source": "external", "track": "external", "param": "external", "area": "external", "col": None}
# SVG에서 내용 없이 쓰는 태그 — 닫는 '/'가 빠져도 뒤 내용을 삼키지 않게 내용째 지우기를 걸지 않는다
SVG_VOIDISH = frozenset({"image", "use", "stop", "animate", "set", "animatetransform", "animatemotion"})
UNWRAP = frozenset({"html", "head", "body", "a", "form", "label", "fieldset", "legend", "nav", "time", "abbr",
                    "address", "center", "font", "u", "s", "q", "cite", "code", "pre", "kbd", "samp", "var",
                    "details", "summary", "dialog", "caption", "colgroup", "big", "ins", "del", "bdi", "bdo",
                    "ruby", "rt", "rp", "data", "output", "progress", "meter"})

SVG_TAGS = {t.lower(): t for t in ("svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
                                   "use", "defs")}
SVG_ATTRS = {a.lower(): a for a in (
    "viewBox", "preserveAspectRatio", "width", "height", "x", "y", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2",
    "y2", "d", "points", "fill", "fill-rule", "fill-opacity", "stroke", "stroke-width", "stroke-linecap",
    "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset", "stroke-opacity", "opacity",
    "transform", "clip-rule", "vector-effect", "shape-rendering", "xmlns", "pathLength", "visibility", "display",
    "class", "id", "style", "role", "aria-hidden", "aria-label", "focusable", "version")}
# SVG 표현 속성(값을 CSS로 해석한다). d·points·viewBox 같은 기하 속성은 CSS가 아니다
SVG_CSS_ATTRS = frozenset({"fill", "stroke", "fill-rule", "fill-opacity", "stroke-width", "stroke-linecap",
                           "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset",
                           "stroke-opacity", "opacity", "clip-rule", "vector-effect", "shape-rendering",
                           "visibility", "display"})
GLOBAL_ATTRS = frozenset({"class", "id", "lang", "dir", "role", "aria-hidden", "aria-label", "style", "colspan",
                          "rowspan", "scope"})
URL_ATTRS = frozenset({"src", "href", "xlink:href", "srcset", "action", "formaction", "background", "poster",
                       "data", "codebase", "cite", "longdesc", "ping", "manifest", "lowsrc", "dynsrc"})
_DATA_ATTR = re.compile(r"^data-[a-z0-9][a-z0-9-]*$")
_ID_VALUE = re.compile(r"^[A-Za-z0-9_\-:.\u0080-\uffff ]*$")
MARKER = re.compile(r"\{\{\s*([^{}]{1,20}?)\s*\}\}")


@dataclass
class SanitizeResult:
    html: str                                   # '<style>…</style>' + 본문(main 포함)
    css: str
    body: str
    removed: dict[str, int] = field(default_factory=dict)   # 분류 → 지운 수(script·external·animation·keyframes·
                                                             # filter·gradient·function·page·at_rule·forbidden·attr)
    main_count: int = 0
    markers: list[str] = field(default_factory=list)        # 남은 {{표식}} 이름(나온 순서, 중복 포함)
    fact_spans: int = 0                                     # data-fact 조각 수

    @property
    def external(self) -> int:
        return sum(self.removed.get(k, 0) for k in ("external", "script"))


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.css_parts: list[str] = []
        self.removed: Counter = Counter()
        self.stack: list[tuple[str, bool]] = []    # (태그, 출력했나)
        self.drop_depth = 0
        self.drop_tag: str | None = None
        self.in_style = False
        self.style_buf: list[str] = []
        self.svg_depth = 0
        self.main_count = 0
        self.fact_spans = 0

    # -- 속성 --
    def _attrs(self, tag: str, attrs: list[tuple[str, str | None]], svg: bool) -> str:
        parts = []
        for name, value in attrs:
            n = (name or "").lower()
            v = value if value is not None else ""
            if n.startswith("on"):
                self.removed["script"] += 1
                continue
            if re.search(r"(?i)^\s*(javascript|vbscript|data):", v):
                self.removed["script" if "script" in v.lower()[:12] else "external"] += 1
                continue
            if n in ("href", "xlink:href"):
                if svg and tag == "use" and v.strip().startswith("#") and _ID_VALUE.match(v.strip()[1:]):
                    parts.append(f' href="{html_mod.escape(v.strip(), quote=True)}"')
                else:
                    self.removed["external"] += 1
                continue
            if n in URL_ATTRS:
                self.removed["external"] += 1
                continue
            if n == "style":
                cleaned = sanitize_style_attr(v, self.removed)
                if cleaned:
                    parts.append(f' style="{html_mod.escape(cleaned, quote=True)}"')
                continue
            if svg:
                canon = SVG_ATTRS.get(n)
                if canon is None and not _DATA_ATTR.match(n):
                    if n == "filter":
                        self.removed["filter"] += 1
                    elif n in ("mask", "clip-path"):
                        self.removed["forbidden"] += 1
                    else:
                        self.removed["attr"] += 1
                    continue
                if n in SVG_CSS_ATTRS:
                    # 표현 속성 값은 브라우저가 CSS로 읽는다 — 이스케이프(\\75 rl()를 풀어 토큰으로 판정하고
                    # 정제한 토큰을 다시 써서 낸다(원문 문자열 판정은 우회된다, 검토 2026-11-17)
                    toks = tokenize(v)
                    why = _check_value(toks)
                    if why:
                        self.removed[why] += 1
                        continue
                    v = serialize(toks)
                if n == "xmlns" and v != "http://www.w3.org/2000/svg":
                    continue
                parts.append(f' {canon or n}="{html_mod.escape(v, quote=True)}"')
                continue
            if n in GLOBAL_ATTRS or _DATA_ATTR.match(n):
                if n in ("class", "id") and not _ID_VALUE.match(v):
                    self.removed["attr"] += 1
                    continue
                parts.append(f' {n}="{html_mod.escape(v, quote=True)}"' if value is not None or not n.startswith("data-")
                             else f" {n}")
                if n == "data-fact":
                    self.fact_spans += 1
                continue
            self.removed["attr"] += 1
        return "".join(parts)

    # -- 태그 --
    def _classify(self, tag: str) -> tuple[str, str | None]:
        """→ ('keep'|'svg'|'drop'|'void_drop'|'unwrap'|'style', 지운 분류)."""
        if tag == "style":
            return ("style", None)
        if self.svg_depth:
            if tag in SVG_TAGS:
                return ("svg", None)
            if tag in DROP_WITH_CONTENT:
                return ("drop", DROP_WITH_CONTENT[tag] or None)
            return ("drop", "forbidden")
        if tag == "svg":
            return ("svg", None)
        if tag in HTML_TAGS:
            return ("keep", None)
        if tag in VOID_DROP:
            return ("void_drop", VOID_DROP[tag])
        if tag in DROP_WITH_CONTENT:
            return ("drop", DROP_WITH_CONTENT[tag])
        if tag in UNWRAP:
            return ("unwrap", None)
        return ("unwrap", None)

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, closed=True)

    def _start(self, tag: str, attrs, closed: bool) -> None:
        if self.drop_depth:
            if tag == self.drop_tag and not closed:
                self.drop_depth += 1
            return
        if self.in_style:
            return
        what, why = self._classify(tag)
        if why:
            self.removed[why] += 1
        if what == "style":
            if not closed:
                self.in_style = True
                self.style_buf = []
            return
        if what == "drop":
            if not closed and tag not in SVG_VOIDISH:
                self.drop_depth = 1
                self.drop_tag = tag
            return
        if what == "void_drop":
            return
        if what == "unwrap":
            if not closed and tag not in VOID:
                self.stack.append((tag, False))
            return
        svg = what == "svg"
        name = SVG_TAGS.get(tag, tag) if svg else tag
        if svg and tag == "use":
            href = next((v for n, v in attrs if (n or "").lower() in ("href", "xlink:href")), None)
            if not href or not href.strip().startswith("#"):
                self.removed["external"] += 1
                return
        a = self._attrs(tag, attrs, svg)
        if tag == "main":
            self.main_count += 1
        if closed or (not svg and tag in VOID):
            self.out.append(f"<{name}{a}{' /' if svg else ''}>")
            return
        self.out.append(f"<{name}{a}>")
        self.stack.append((tag, True))
        if tag == "svg":
            self.svg_depth += 1

    def handle_endtag(self, tag):
        if self.drop_depth:
            if tag == self.drop_tag:
                self.drop_depth -= 1
                if not self.drop_depth:
                    self.drop_tag = None
            return
        if tag == "style":
            if self.in_style:
                self.in_style = False
                self.css_parts.append(sanitize_css("".join(self.style_buf), self.removed))
            return
        if self.in_style:
            return
        # 짝 맞추기: 스택에서 가장 가까운 같은 태그까지 닫는다(없으면 무시)
        for k in range(len(self.stack) - 1, -1, -1):
            if self.stack[k][0] == tag:
                while len(self.stack) > k:
                    t, emitted = self.stack.pop()
                    if emitted:
                        self.out.append(f"</{SVG_TAGS.get(t, t) if self.svg_depth else t}>")
                        if t == "svg":
                            self.svg_depth -= 1
                return

    def handle_data(self, data):
        if self.drop_depth:
            return
        if self.in_style:
            self.style_buf.append(data)
            return
        self.out.append(html_mod.escape(data, quote=False))

    def handle_comment(self, data):
        return

    def handle_decl(self, decl):
        return

    def handle_pi(self, data):
        return

    def unknown_decl(self, data):
        return

    def close_all(self) -> None:
        self.close()
        if self.in_style:
            self.css_parts.append(sanitize_css("".join(self.style_buf), self.removed))
            self.in_style = False
        while self.stack:
            t, emitted = self.stack.pop()
            if emitted:
                self.out.append(f"</{SVG_TAGS.get(t, t) if self.svg_depth else t}>")
                if t == "svg":
                    self.svg_depth -= 1


def sanitize(raw: str, *, require: bool = True) -> SanitizeResult:
    """HTML(AI 응답 블록 또는 사용자 원문) → 정제본. require=True면 main·표식이 없을 때 PromoHtmlError."""
    p = _Sanitizer()
    p.feed(raw or "")
    p.close_all()
    css = "".join(x for x in p.css_parts if x)
    body = "".join(p.out).strip()
    markers = [m.group(1).strip() for m in MARKER.finditer(body)]
    res = SanitizeResult(html=(f"<style>{css}</style>" if css else "") + body, css=css, body=body,
                         removed={k: v for k, v in sorted(p.removed.items()) if v}, main_count=p.main_count,
                         markers=markers, fact_spans=p.fact_spans)
    if require:
        if p.main_count == 0:
            raise PromoHtmlError("정제한 뒤 <main> 블록이 남지 않았습니다. 시안 HTML에 <main data-role=\"poster\">가 있어야 합니다.")
        if not markers and not p.fact_spans:
            raise PromoHtmlError("정제한 뒤 사실 표식({{행사명}} 등)이 하나도 남지 않았습니다.")
    return res
