"""대표 시안 HTML → 틀로 옮길 블록(docs/stage4-design.md 2-7 4번 '틀로 옮기는 규칙').

- `eyebrow`·`title`·`subtitle`·`cta`·`host`: 블록 안 인라인 마크업(span·strong·em·br)과 글자를 그대로 옮긴다.
  class·style 같은 꾸밈 속성은 옮기지 않는다. 남기는 속성은 강조 `[data-em]`과 사실 조각
  `<span class="fact" data-fact="…">`뿐이다. 그 밖의 태그는 벗기고 글자만 남긴다(블록 태그는 줄바꿈 하나로).
- `facts`·`program`: 내용을 옮기지 않는다 — 틀이 표식 값으로 다시 짓는다(시안에 있던 표식 목록만 따른다).
- `deco`: 옮기지 않는다 — 틀이 `--t-deco` 이름으로 자기 장식을 그린다.
- 테마 변수(`--t-*`)는 `<style>`의 첫 `:root`에서 읽는다(2-5 계약 8).

입력은 시안 원고(표식 `{{…}}` 그대로)와 현재본(사실 조각이 채워진 것) 둘 다 받는다. 정제(sanitize)를 지난
HTML을 받는다고 보지만, 여기서도 허용 태그만 다시 지어 꾸밈·스크립트가 틀로 넘어가지 않게 한다.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

MOVE_ROLES = ("eyebrow", "title", "subtitle", "cta", "host")
REBUILD_ROLES = ("facts", "program")
ALL_ROLES = MOVE_ROLES + REBUILD_ROLES + ("deco",)

MARKER_RE = re.compile(r"\{\{\s*([^{}\s][^{}]*?)\s*\}\}")
_VOID = frozenset({"br", "img", "meta", "link", "hr", "input", "wbr", "source", "area", "col", "embed",
                   "param", "track", "base"})
_DROP = frozenset({"script", "style", "svg", "math", "template", "iframe", "object", "noscript", "head", "title",
                   "textarea", "select", "button", "canvas", "video", "audio"})
_BLOCK = frozenset({"div", "p", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
                    "header", "footer", "aside", "nav", "blockquote", "table", "tr", "dl", "dt", "dd", "figure",
                    "figcaption", "address", "pre", "main"})


@dataclass
class Node:
    tag: str
    attrs: dict[str, str | None]
    children: list["Node | str"] = field(default_factory=list)

    def get(self, name: str) -> str | None:
        return self.attrs.get(name)

    def has(self, name: str) -> bool:
        return name in self.attrs


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {})
        self.stack: list[Node] = [self.root]
        self.styles: list[str] = []
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k.lower(): v for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag == "style":
            self._in_style = True
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(Node(tag, {k.lower(): v for k, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.styles.append(data)
        self.stack[-1].children.append(data)


def parse(doc: str) -> tuple[Node, str]:
    """HTML → (나무, <style> 글 모음)."""
    b = _TreeBuilder()
    b.feed(doc or "")
    b.close()
    return b.root, "\n".join(b.styles)


def _iter(node: Node):
    for c in node.children:
        if isinstance(c, Node):
            yield c
            yield from _iter(c)


def _text(node: Node | str) -> str:
    if isinstance(node, str):
        return node
    if node.tag in ("script", "style"):
        return ""
    return "".join(_text(c) for c in node.children)


def markers_in(node: Node | str) -> list[str]:
    """노드 안 표식 이름(글자 속 `{{X}}`와 사실 조각 data-fact) — 나온 순서, 중복 포함."""
    out: list[str] = []
    if isinstance(node, str):
        return [m.group(1) for m in MARKER_RE.finditer(node)]
    if node.tag in ("script", "style"):
        return out
    if node.tag == "span" and node.get("data-fact") and "fact" in (node.get("class") or "").split():
        return [node.get("data-fact") or ""]
    for c in node.children:
        out += markers_in(c)
    return out


# ---- 인라인 마크업 다시 짓기 -----------------------------------------------------------------

def fact_span(name: str, value: str) -> str:
    """사실 값 조각(2-5 '코드가 하는 것'). 일시·시간은 틀 CSS가 white-space:nowrap을 준다."""
    return f'<span class="fact" data-fact="{html.escape(name, quote=True)}">{html.escape(value, quote=False)}</span>'


def inline_html(node: Node, facts: dict[str, str] | None = None) -> str:
    """블록 노드의 안쪽을 허용 인라인 마크업만으로 다시 짓는다."""
    parts: list[str] = []
    for c in node.children:
        if isinstance(c, str):
            parts.append(html.escape(c, quote=False))
            continue
        if c.tag in _DROP or c.has("data-slot") or c.get("data-role") == "deco":
            continue
        if c.tag == "br":
            parts.append("<br>")
            continue
        if c.tag == "span" and c.get("data-fact") and "fact" in (c.get("class") or "").split():
            name = c.get("data-fact") or ""
            if facts is not None and name in facts:
                parts.append(fact_span(name, facts[name]))
            else:
                parts.append(f'<span class="fact" data-fact="{html.escape(name, quote=True)}">'
                             f"{html.escape(_text(c), quote=False)}</span>")
            continue
        inner = inline_html(c, facts)
        if c.tag in ("strong", "b"):
            parts.append(f"<strong>{inner}</strong>")
        elif c.tag in ("em", "i"):
            parts.append(f"<em>{inner}</em>")
        elif c.tag == "span" and c.has("data-em"):
            parts.append(f"<span data-em>{inner}</span>")
        elif c.tag in _BLOCK:
            if parts and inner.strip() and not parts[-1].endswith("<br>"):
                parts.append("<br>")
            parts.append(inner)
        else:
            parts.append(inner)   # 그 밖의 태그는 벗긴다(글자만)
    out = "".join(parts)
    out = re.sub(r"^(?:\s*<br>)+|(?:<br>\s*)+$", "", out)
    return out.strip()


# ---- 블록 뽑기 ---------------------------------------------------------------------------------

THEME_KEYS = ("bg", "fg", "accent", "deco")
_ROOT_RE = re.compile(r":root\s*\{([^{}]*)\}", re.S)
_TVAR_RE = re.compile(r"--t-(bg|fg|accent|deco)\s*:\s*([^;{}]+)")


@dataclass
class VariantBlocks:
    """시안에서 틀로 옮길 것."""
    blocks: dict[str, Node] = field(default_factory=dict)        # 'title#0' → 블록 노드(옮기는 역할만)
    order: list[str] = field(default_factory=list)                # 나온 순서
    roles: set[str] = field(default_factory=set)                  # 시안에 있던 data-role 전부
    markers: list[str] = field(default_factory=list)              # 시안 전체 표식(나온 순서, 중복 제거)
    moved_markers: set[str] = field(default_factory=set)          # 옮기는 블록 안에 든 표식
    theme: dict[str, str] = field(default_factory=dict)           # 'bg'·'fg'·'accent'·'deco' → 값(원문)

    def keys(self, role: str) -> list[str]:
        return [k for k in self.order if k.split("#")[0] == role]


def read_theme(style_text: str) -> dict[str, str]:
    m = _ROOT_RE.search(style_text or "")
    if not m:
        return {}
    return {k: v.strip() for k, v in _TVAR_RE.findall(m.group(1))}


def extract(doc: str) -> VariantBlocks:
    root, styles = parse(doc)
    main = next((n for n in _iter(root) if n.tag == "main" and n.get("data-role") == "poster"), None)
    main = main or next((n for n in _iter(root) if n.tag == "main"), None) or root
    vb = VariantBlocks(theme=read_theme(styles))
    seen: list[str] = []
    for mk in markers_in(main):
        if mk not in seen:
            seen.append(mk)
    vb.markers = seen
    counts: dict[str, int] = {}

    def walk(n: Node) -> None:
        for c in n.children:
            if not isinstance(c, Node) or c.tag in _DROP:
                continue
            role = c.get("data-role")
            if role in ALL_ROLES:
                vb.roles.add(role)
                if role in MOVE_ROLES:
                    i = counts.get(role, 0)
                    counts[role] = i + 1
                    key = f"{role}#{i}"
                    vb.blocks[key] = c
                    vb.order.append(key)
                    vb.moved_markers.update(markers_in(c))
                continue   # 블록 안의 다른 data-role은 보지 않는다(옮기는 블록은 통째로)
            walk(c)

    walk(main)
    return vb
