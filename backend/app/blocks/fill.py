"""고정 블록 끼우기·경계 주석·다시 채우기(docs/stage2-design.md 2-3, 2-7).

- insert_blocks: AI 원고의 표식 자리에 코드가 만든 내용을 끼운다. 빠진 필수 표식은 골격의 해당 제목
  바로 아래에 보충하고 '주의', 제목도 없으면 '오류'. 같은 표식이 두 번 이상이면 첫 번째만 바꾸고
  나머지는 그대로 둔다(check_blocks가 '오류'로 잡는다). 〔내빈:n〕·〔사회자〕는 모두 바꾼다.
- 끼운 블록은 경계 주석으로 감싼다. 표·줄 묶음은 주석이 한 줄씩, 이름 칸은 같은 줄 안에서 감싼다.
    <!-- block:예산 sha=3f9a0c1d2e4b -->
    | 연번 | 항목 | … |
    <!-- /block -->
  sha는 끼운 내용의 SHA-256 앞 12자리라 블록 안을 사용자가 고쳤는지 안다.
- strip_boundaries: 미리보기·내보내기·검사 전에 경계 주석을 벗긴다.
- refill: 경계 주석 사이만 새 값으로 바꾸고 경계 밖 글자는 한 자도 건드리지 않는다. 경계 주석이
  사라졌거나 짝이 깨졌으면 거부(RefillRefused), 블록 안을 사용자가 고쳤으면 확인을 받는다.
- check_blocks: 남은 표식·중복 표식('고정 블록' 오류). 〔쪽나눔〕은 내보내기 지시 표식이라 뺀다.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from app.blocks.markers import (
    MARKER_RE,
    MARKERS,
    PAGE_BREAK,
    PAGE_BREAK_KEY,
    boundary_name,
    key_from_boundary,
    marker,
    spec_of,
)
from app.contracts import Finding

SHORT_SHA = 12
OPEN_RE = re.compile(r"<!-- block:(?P<name>[^\s>]+) sha=(?P<sha>[0-9a-f]{6,64}) -->")
CLOSE_RE = re.compile(r"<!-- /block -->")
_TOKEN_RE = re.compile(f"{OPEN_RE.pattern}|{CLOSE_RE.pattern}")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
_NUMBER_PREFIX = re.compile(r"^(?:\d+\.|[가-하]\.|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.|[□○ㅇ■●◦-])\s*")
_BULLET_ONLY = " \t-*•ㅇ○□"


def _lf(text: str) -> str:
    """줄바꿈을 LF로 맞춘다(해시는 줄바꿈 형식과 무관하게 비교한다)."""
    return text.replace("\r\n", "\n")


def sha256(text: str) -> str:
    return hashlib.sha256(_lf(text).encode("utf-8")).hexdigest()


def short_sha(text: str) -> str:
    return sha256(text)[:SHORT_SHA]


# 끼우는 내용 안의 글자가 경계 주석·표식으로 읽히지 않게 바꾼다(사용자 입력에서 올 수 있음).
_SAFE_SUBS = (("<!--", "<!- -"), ("-->", "- ->"), ("〔", "〘"), ("〕", "〙"))


def safe_content(content: str) -> str:
    """경계 주석 글자('<!--'·'-->')와 표식 괄호(〔 〕)를 비슷한 글자로 바꾼 내용."""
    for a, b in _SAFE_SUBS:
        content = content.replace(a, b)
    return content


def open_comment(key: str, content: str) -> str:
    return f"<!-- block:{boundary_name(key)} sha={short_sha(content)} -->"


CLOSE_COMMENT = "<!-- /block -->"


def wrap(key: str, content: str, line_block: bool, newline: str = "\n") -> str:
    """경계 주석으로 감싼 내용. 줄 묶음은 주석을 따로 한 줄씩 둔다. newline은 원고의 줄바꿈 형식."""
    if line_block:
        body = _lf(content).replace("\n", newline)
        return f"{open_comment(key, content)}{newline}{body}{newline}{CLOSE_COMMENT}"
    return f"{open_comment(key, content)}{content}{CLOSE_COMMENT}"


def _is_line_kind(key: str) -> bool:
    spec = spec_of(key)
    return spec is not None and spec.kind != "inline"


def _line_no(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


# ---- 경계 주석 읽기 ------------------------------------------------------------------

@dataclass(frozen=True)
class BlockSpan:
    key: str
    sha: str                 # 주석에 적힌 짧은 해시
    start: int               # 여는 주석 시작
    end: int                 # 닫는 주석 끝
    content_start: int
    content_end: int
    line_block: bool
    content: str
    newline: str = "\n"      # 줄 묶음 경계 주석 뒤의 줄바꿈 형식('\n' 또는 '\r\n')

    @property
    def user_modified(self) -> bool:
        return short_sha(self.content)[: len(self.sha)] != self.sha


@dataclass
class ParsedBoundaries:
    spans: list[BlockSpan]
    problems: list[tuple[int, str]]      # (위치, 설명) — 짝이 맞지 않는 주석

    def covered(self, pos: int) -> bool:
        return any(s.start <= pos < s.end for s in self.spans)

    @property
    def keys(self) -> set[str]:
        return {s.key for s in self.spans}


def parse_boundaries(text: str) -> ParsedBoundaries:
    """경계 주석 짝을 찾는다. 겹치거나 닫히지 않은 주석은 problems로 돌려준다."""
    spans: list[BlockSpan] = []
    problems: list[tuple[int, str]] = []
    open_m: re.Match | None = None
    for m in _TOKEN_RE.finditer(text):
        is_open = m.group(0).startswith("<!-- block:")
        if is_open:
            if open_m is not None:
                problems.append((open_m.start(), f"'{open_m.group('name')}' 블록의 닫는 주석이 없습니다"))
            open_m = m
            continue
        if open_m is None:
            problems.append((m.start(), "여는 주석 없이 닫는 주석만 있습니다"))
            continue
        body_s, body_e = open_m.end(), m.start()
        body = text[body_s:body_e]
        lead = "\r\n" if body.startswith("\r\n") else "\n" if body.startswith("\n") else ""
        trail = "\r\n" if body.endswith("\r\n") else "\n" if body.endswith("\n") else ""
        line_block = bool(lead and trail) and len(body) >= len(lead) + len(trail)
        if line_block:
            cs, ce = body_s + len(lead), body_e - len(trail)
        else:
            cs, ce = body_s, body_e
        spans.append(BlockSpan(
            key=key_from_boundary(open_m.group("name")), sha=open_m.group("sha"),
            start=open_m.start(), end=m.end(), content_start=cs, content_end=ce,
            line_block=line_block, content=text[cs:ce], newline=lead or "\n",
        ))
        open_m = None
    if open_m is not None:
        problems.append((open_m.start(), f"'{open_m.group('name')}' 블록의 닫는 주석이 없습니다"))
    return ParsedBoundaries(spans=spans, problems=problems)


def find_markers(text: str, parsed: ParsedBoundaries | None = None) -> list[re.Match]:
    """경계 밖에 있는 고정 블록 표식(〔쪽나눔〕 제외). 모르는 〔…〕는 무시한다."""
    parsed = parsed or parse_boundaries(text)
    return [m for m in MARKER_RE.finditer(text)
            if m.group(1) != PAGE_BREAK_KEY and spec_of(m.group(1)) is not None
            and not parsed.covered(m.start())]


# ---- 필수 표식 ----------------------------------------------------------------------

@dataclass(frozen=True)
class RequiredBlock:
    """필수 표식과, 빠졌을 때 넣을 자리.

    anchor_kind='heading': anchor 글자가 든 Markdown 제목 바로 아래 줄에 넣는다.
    anchor_kind='line': anchor(정규식)에 맞는 본문 줄(제목·표 제외) 끝에 붙인다.
    """
    key: str
    anchor: str
    anchor_kind: Literal["heading", "line"] = "heading"


REQUIRED_BLOCKS: dict[str, tuple[RequiredBlock, ...]] = {
    "plan": (RequiredBlock("표:개요", "행사 개요"), RequiredBlock("표:진행", "세부 진행"),
             RequiredBlock("표:예산", "소요 예산")),
    "coop_letter": (RequiredBlock("표:협조", "붙임 1"), RequiredBlock("연락처", r"회신", "line")),
    "venue": (RequiredBlock("표:장소", "사용 신청 내용"),),
    "scenario": (RequiredBlock("표:진행", "진행표"),
                 RequiredBlock("사회자", r"(?:^|[\s/·])사회\s*[:：]?\s*$", "line")),
    "press": (RequiredBlock("연락처", r"추가\s*취재", "line"),),
    # 7단계 결과보고(5-1): 상세는 개요·참석·집행, 1장 요약은 개요요약·성과요약(지침 열쇠별)
    "report": (RequiredBlock("표:개요", "행사 개요"), RequiredBlock("표:참석", "참석 현황"),
               RequiredBlock("표:집행", "예산 집행")),
    "report_summary": (RequiredBlock("표:개요요약", "결과보고(요약)"), RequiredBlock("표:성과요약", "성과")),
}


def default_required(module_id: str) -> list[RequiredBlock]:
    return list(REQUIRED_BLOCKS.get(module_id, ()))


def _heading_norm(s: str) -> str:
    s = s.strip()
    while True:
        t = _NUMBER_PREFIX.sub("", s)
        if t == s:
            break
        s = t
    return re.sub(r"\s+", "", s)


def _heading_text(line: str) -> str | None:
    m = _HEADING_RE.match(line)
    return m.group(1).strip() if m else None


def _find_anchor(lines: list[str], req: RequiredBlock, covered_lines: set[int]) -> int | None:
    """anchor가 있는 줄 번호(0부터)."""
    if req.anchor_kind == "heading":
        want = _heading_norm(req.anchor)
        for i, line in enumerate(lines):
            h = _heading_text(line)
            if h is not None and i not in covered_lines and want and want in _heading_norm(h):
                return i
        return None
    pat = re.compile(req.anchor)
    for i, line in enumerate(lines):
        if i in covered_lines or _heading_text(line) is not None or line.lstrip().startswith("|"):
            continue
        # 같은 줄의 다른 표식(〔회신〕 등)은 아직 끼우기 전이므로 빼고 맞춘다
        if pat.search(MARKER_RE.sub("", line).rstrip()):
            return i
    return None


# 골격의 자리표시자: {title}·<리드 …>·…·[확인 필요 …]·다른 표식. 원고에서는 실제 값으로 바뀐다.
_PLACEHOLDER_RE = re.compile(r"\{[^{}\n]*\}|<[^<>\n]*>|…+|\.{3,}|\[[^\[\]\n]*\]|〔[^〔〕\n]{1,20}〕")


def _fixed_parts(text: str) -> tuple[list[str], bool]:
    """자리표시자를 뺀 고정 글자 조각들과, 글이 자리표시자로 끝나는지."""
    parts = [p.strip() for p in _PLACEHOLDER_RE.split(text)]
    stripped = text.rstrip()
    ends_with_placeholder = bool(stripped) and bool(_PLACEHOLDER_RE.search(stripped)) and \
        _PLACEHOLDER_RE.split(stripped)[-1].strip() == ""
    return [p for p in parts if p.strip(" \t/·,:：-")], ends_with_placeholder


def _heading_anchor(heading: str) -> str:
    """골격 제목에서 자리표시자를 뺀 고정 글자('{venue.name} 사용 신청 내용' → '사용 신청 내용')."""
    parts, _ = _fixed_parts(heading)
    return max(parts, key=lambda p: len(_heading_norm(p)), default="")


def _line_anchor(before: str) -> str:
    """이름 칸 앞 글자 → 원고 줄에 맞출 정규식.

    자리표시자는 아무 글자(.*?)로, 고정 글자의 공백은 \\s*로 둔다. 표식 바로 앞이 고정 글자면
    줄 끝(뒤에 ':'만 허용)에 맞춘다. '일시 … / 장소 … / 사회' → '일시.*?/\\s*장소.*?/\\s*사회\\s*[:：]?\\s*$'.
    """
    before = before.strip().rstrip(":：").strip()
    parts, ends_with_placeholder = _fixed_parts(before)
    if not parts:
        return ""
    pieces = []
    for i, p in enumerate(parts):
        p = p.strip().rstrip(":：").strip() if i == len(parts) - 1 else p.strip()
        if i == 0:
            p = _NUMBER_PREFIX.sub("", p).strip() or p
        pieces.append(r"\s*".join(re.escape(tok) for tok in p.split()))
    pat = ".*?".join(pieces)
    if not ends_with_placeholder:
        pat += r"\s*[:：]?\s*$"
    return pat


def required_from_skeleton(skeleton_md: str, module_id: str | None = None) -> list[RequiredBlock]:
    """묶음 골격(절 제목·순서 덮어쓰기)에서 표식과 그 자리를 읽는다.

    표·줄 묶음 표식은 바로 앞 제목, 이름 칸 표식은 같은 줄의 앞 글자를 자리로 삼는다.
    골격의 자리표시자({venue.name}·…·<…>)는 원고에서 실제 값으로 바뀌므로 고정 글자만 맞춘다.
    〔내빈:n〕·〔소속:n〕(대본에 몇 번 나올지 모름)과 〔쪽나눔〕은 넣지 않는다.
    module_id를 주면 그 모듈의 기본 자리(default_required)를 같은 key의 예비 자리로 뒤에 붙인다.
    insert_blocks는 같은 key의 자리를 앞에서부터 차례로 찾는다.
    """
    out: list[RequiredBlock] = []
    seen: set[str] = set()
    heading: str | None = None
    for line in skeleton_md.splitlines():
        h = _heading_text(line)
        if h is not None:
            heading = _heading_anchor(MARKER_RE.sub("", h).strip())
        for m in MARKER_RE.finditer(line):
            key = m.group(1)
            spec = spec_of(key)
            if spec is None or key == PAGE_BREAK_KEY or key in seen or key.startswith(("내빈:", "소속:")):
                continue
            if spec.kind != "inline":
                if heading:
                    out.append(RequiredBlock(key, heading, "heading"))
                    seen.add(key)
            else:
                anchor = _line_anchor(line[: m.start()])
                if anchor:
                    out.append(RequiredBlock(key, anchor, "line"))
                    seen.add(key)
    if module_id:
        out += [r for r in default_required(module_id) if r.key in seen and r not in out]
    return out


def skeleton_missing(module_id: str, skeleton_md: str) -> list[str]:
    """묶음 골격 저장 전 검사(4-3): 그 문서의 필수 고정 블록 표식과 딸린 제목이 빠졌으면 이유 목록."""
    found = {r.key: r for r in required_from_skeleton(skeleton_md)}
    present = {m.group(1) for m in MARKER_RE.finditer(skeleton_md)}
    problems: list[str] = []
    for req in default_required(module_id):
        if req.key not in present:
            problems.append(f"필수 표식 {marker(req.key)}이(가) 없습니다.")
        elif req.key not in found:
            where = "제목" if req.anchor_kind == "heading" else "앞 글자"
            problems.append(f"표식 {marker(req.key)}이(가) 딸린 {where}이(가) 없습니다.")
    return problems


# ---- 끼우기 --------------------------------------------------------------------------

@dataclass
class InsertResult:
    markdown: str
    findings: list[Finding] = field(default_factory=list)   # 보충('주의')·자리 없음('오류')
    block_hashes: dict[str, str] = field(default_factory=dict)   # 끼운 표식 key → 내용 SHA-256
    inserted: list[str] = field(default_factory=list)       # 끼운 표식 key(끼운 순서, 중복 없음)
    supplemented: list[str] = field(default_factory=list)   # 표식이 없어 코드가 보충한 key
    duplicates: list[str] = field(default_factory=list)     # 두 번 이상 나와 첫 번째만 채운 key


def _supplement(text: str, blocks: Mapping[str, str], required: Iterable[RequiredBlock],
                findings: list[Finding], supplemented: list[str]) -> str:
    parsed = parse_boundaries(text)
    present = {m.group(1) for m in find_markers(text, parsed)} | parsed.keys
    lines = text.split("\n")
    covered_lines: set[int] = set()
    offset = 0
    for i, line in enumerate(lines):
        if parsed.covered(offset):
            covered_lines.add(i)
        offset += len(line) + 1
    # 같은 key의 자리 후보를 순서대로 묶는다(골격 자리 → 기본 자리)
    by_key: dict[str, list[RequiredBlock]] = {}
    for req in required:
        by_key.setdefault(req.key, []).append(req)
    earlier: set[str] = set()          # 골격 순서상 앞선 표식(같은 제목 아래에서 그 뒤에 넣는다)
    for key, cands in by_key.items():
        if key not in blocks or key in present:
            earlier.add(key)
            continue
        req, idx = cands[0], None
        for c in cands:
            idx = _find_anchor(lines, c, covered_lines)
            if idx is not None:
                req = c
                break
        mk = marker(key)
        if idx is None:
            first = cands[0]
            where = f"'{first.anchor}' 제목" if first.anchor_kind == "heading" else "넣을 줄"
            findings.append(Finding(
                level="오류", kind="고정 블록",
                message=f"고정 블록 표식 {mk}이(가) 없고 {where}도 찾지 못해 끼우지 못했습니다.",
            ))
            earlier.add(key)
            continue
        if req.anchor_kind == "heading":
            # 제목 바로 아래에 앞선 표식만 있는 줄(빈 줄 포함)이 이어지면 그 뒤에 넣어 골격 순서를 지킨다
            pos, j = idx + 1, idx + 1
            while j < len(lines):
                s = lines[j].strip()
                if s == "":
                    j += 1
                    continue
                mm = MARKER_RE.fullmatch(s)
                if mm and mm.group(1) in earlier:
                    j += 1
                    pos = j
                    continue
                break
            lines.insert(pos, mk)
            covered_lines = {i + 1 if i >= pos else i for i in covered_lines}
            line_no = pos + 1
            dropped = _drop_stand_in_table(lines, pos, covered_lines) if key.startswith("표:") else 0
            if dropped:
                covered_lines = {i - dropped if i > pos else i for i in covered_lines}
        else:
            dropped = 0
            lines[idx] = lines[idx].rstrip() + " " + mk
            line_no = idx + 1
        earlier.add(key)
        present.add(req.key)
        supplemented.append(req.key)
        note = " 그 자리에 AI가 따로 쓴 표는 지웠습니다." if dropped else ""
        findings.append(Finding(
            level="주의", kind="고정 블록",
            message=f"고정 블록 표식 {mk}이(가) 빠져 있어 코드가 채워 넣었습니다(고정 블록 보충).{note}",
            excerpt=lines[idx].strip()[:80], line=line_no,
        ))
    return "\n".join(lines)


def _drop_stand_in_table(lines: list[str], pos: int, covered_lines: set[int]) -> int:
    """보충한 표 표식(pos) 아래, 다음 제목 전까지 AI가 쓴 표 하나만 있으면 그 표를 지운다.

    AI가 표식 대신 표를 직접 그리면 보충한 고정 블록과 표가 두 번 나온다(종단 확인 2026-11-16, 협조 공문).
    표 말고 다른 글이 섞였거나 코드가 끼운 영역이면 건드리지 않는다. 지운 줄 수를 돌려준다.
    """
    rows: list[int] = []
    j = pos + 1
    while j < len(lines) and _heading_text(lines[j]) is None:
        s = lines[j].strip()
        if s:
            if not s.startswith("|") or j in covered_lines or MARKER_RE.search(s):
                return 0
            rows.append(j)
        j += 1
    if len(rows) < 2 or rows[-1] - rows[0] + 1 != len(rows):
        return 0
    del lines[rows[0]:rows[-1] + 1]
    # 표 앞뒤로 남은 빈 줄이 겹치면 하나로 줄인다
    k = rows[0]
    if 0 < k < len(lines) and not lines[k].strip() and not lines[k - 1].strip():
        del lines[k]
        return len(rows) + 1
    return len(rows)


def _replace_line_block(text: str, m: re.Match, body: str) -> str:
    ls = text.rfind("\n", 0, m.start()) + 1
    le = text.find("\n", m.end())
    le = len(text) if le == -1 else le
    prefix, suffix = text[ls:m.start()], text[m.end():le]
    before = prefix.rstrip() if prefix.strip(_BULLET_ONLY) else ""
    after = suffix.strip()
    parts: list[str] = []
    if before:
        parts += [before, ""]
    elif ls > 0:
        prev_s = text.rfind("\n", 0, ls - 1) + 1
        if text[prev_s:ls - 1].strip():
            parts.append("")
    parts.append(body)
    if after:
        parts += ["", after]
    elif le < len(text):
        next_e = text.find("\n", le + 1)
        next_line = text[le + 1: len(text) if next_e == -1 else next_e]
        if next_line.strip():
            parts.append("")
    return text[:ls] + "\n".join(parts) + text[le:]


def insert_blocks(markdown: str, blocks: Mapping[str, str], *,
                  required: Iterable[RequiredBlock] = (), wrap_boundaries: bool = True) -> InsertResult:
    """표식 자리에 블록을 끼운다.

    blocks: 표식 key('표:예산', '내빈:2' …) → 내용. 여기 없는 표식은 그대로 남는다(check_blocks가 오류로 잡음).
    required: 빠졌을 때 보충할 필수 표식(default_required(모듈) 또는 required_from_skeleton(골격)).
    wrap_boundaries: False면 경계 주석 없이 끼운다(검사용 사본).
    """
    findings: list[Finding] = []
    supplemented: list[str] = []
    crlf = "\r\n" in markdown
    text = _supplement(_lf(markdown), blocks, required, findings, supplemented)

    parsed = parse_boundaries(text)
    chosen: list[re.Match] = []
    seen: set[str] = set(parsed.keys)
    duplicates: list[str] = []
    for m in find_markers(text, parsed):
        key = m.group(1)
        if key not in blocks:
            continue
        spec = spec_of(key)
        if key in seen and not (spec and spec.repeatable):
            if key not in duplicates:
                duplicates.append(key)
            continue            # 중복: 첫 번째만 바꾼다(check_blocks가 '오류'로 잡는다)
        seen.add(key)
        chosen.append(m)

    hashes: dict[str, str] = {}
    inserted: list[str] = []
    for m in reversed(chosen):
        key = m.group(1)
        content = safe_content(_lf(blocks[key]))
        hashes[key] = sha256(content)
        if _is_line_kind(key):
            if wrap_boundaries:
                text = _replace_line_block(text, m, wrap(key, content, True))
            elif content:
                text = _replace_line_block(text, m, content)
            else:
                text = _remove_line_marker(text, m)
        else:
            body = wrap(key, content, False) if wrap_boundaries else content
            # 겹침 줄이기는 '소속 직위 이름' 칸에만 한다(〔소속:n〕은 소속 하나라 끝 낱말이 이름이 아니다)
            start = m.start() if key.startswith("소속:") else _dedupe_inline_prefix(text, m.start(), content)
            end = _dedupe_inline_suffix(text, m.end(), content) if _NAME_KEY.match(key) else m.end()
            text = text[:start] + body + text[end:]
    for m in chosen:
        if m.group(1) not in inserted:
            inserted.append(m.group(1))
    if crlf:
        text = text.replace("\n", "\r\n")
    return InsertResult(markdown=text, findings=findings, block_hashes=hashes,
                        inserted=inserted, supplemented=supplemented, duplicates=duplicates)


def _dedupe_inline_prefix(text: str, start: int, content: str) -> int:
    """이름 칸 표식 바로 앞에 AI가 블록 내용의 앞부분(소속·직위)을 또 썼으면 그만큼 앞에서 끼운다.

    〔내빈:2〕·〔사회자〕 블록은 '소속 직위 이름'인데 AI가 '예시원 원장 〔내빈:2〕'처럼 쓰면
    '예시원 원장 예시원 원장 이가상'이 된다(종단 확인 2026-11-16, 시나리오). 블록 내용 마지막 낱말(이름)
    바로 앞까지의 낱말 묶음 중 표식 앞 글과 겹치는 가장 긴 것을 찾아 그 글을 블록이 대신하게 한다.
    돌려주는 값은 블록을 끼울 시작 위치(겹침이 없으면 start 그대로).
    """
    words = content.split()
    if len(words) < 2:
        return start
    ls = text.rfind("\n", 0, start) + 1
    before = text[ls:start]
    trimmed = before.rstrip()
    if trimmed == before:      # 표식 바로 앞에 띄어쓰기가 없으면('…원장〔내빈:1〕') 겹침으로 보지 않는다
        return start
    k = len(words) - 1
    # 후보: 이름 앞 낱말 묶음의 연속 구간(긴 것부터) — '소속 직위', '직위', 그리고 소속만('가상기관알파원 〔내빈:1〕').
    # 끝에 조사 '의'가 붙은 꼴('가상연구소의 〔내빈:5〕')도 겹침으로 본다(적대적 검토 2026-11-17 실측)
    spans = sorted({(i, j) for i in range(k) for j in range(i + 1, k + 1)}, key=lambda ij: (ij[0] - ij[1], ij[0]))
    for i, j in spans:
        cand = " ".join(words[i:j])
        for tail in (cand, cand + "의"):
            if not trimmed.endswith(tail):
                continue
            cut = len(trimmed) - len(tail)
            if cut > 0 and not (trimmed[cut - 1].isspace() or trimmed[cut - 1] in "\"'“‘(「『"):
                continue
            return ls + cut
    return start


# 뒤 겹침 줄이기를 하는 '소속 직위 이름' 칸
_NAME_KEY = re.compile(r"^(?:내빈:\d+|사회자)$")


def _dedupe_inline_suffix(text: str, end: int, content: str) -> int:
    """이름 칸 표식 바로 뒤에 AI가 직위(또는 소속 직위)를 붙이고 '님'을 쓰면('〔내빈:1〕 원장님') 그 낱말을 뺀다.

    AI가 '〔내빈:1〕 원장님'처럼 쓰면 → '가상기관 원장 가상01 원장님'이 된다(적대적 검토 2026-11-17). 블록 내용의 이름 앞 낱말 묶음 중 '님' 바로 앞까지와
    겹치는 가장 긴 것을 찾아 그만큼 뒤에서 끝낸다. 돌려주는 값은 블록이 차지할 끝 위치(겹침이 없으면 end 그대로).
    """
    words = content.split()
    if len(words) < 2:
        return end
    k = len(words) - 1
    le = text.find("\n", end)
    after = text[end: len(text) if le == -1 else le]
    lead = len(after) - len(after.lstrip(" \t"))
    if not lead:
        return end
    rest = after[lead:]
    for i in range(k):
        cand = " ".join(words[i:k])
        if rest.startswith(cand) and rest[len(cand):].lstrip(" \t").startswith("님"):
            gap = len(rest[len(cand):]) - len(rest[len(cand):].lstrip(" \t"))
            return end + lead + len(cand) + gap
    return end


def _remove_line_marker(text: str, m: re.Match) -> str:
    """빈 내용의 줄 묶음(경계 주석 없이): 표식을 지우고, 표식만 있던 줄은 줄째 지운다."""
    ls = text.rfind("\n", 0, m.start()) + 1
    le = text.find("\n", m.end())
    le = len(text) if le == -1 else le
    rest = (text[ls:m.start()] + text[m.end():le])
    if rest.strip(_BULLET_ONLY):
        return text[:m.start()] + text[m.end():]
    return text[:ls] + text[le + 1:] if le < len(text) else text[:max(ls - 1, 0)]


# ---- 벗기기 --------------------------------------------------------------------------

def strip_boundaries(markdown: str) -> str:
    """경계 주석을 벗긴다. 주석만 있는 줄은 줄째 지우고, 줄 안의 주석은 주석만 지운다."""
    out = []
    for line in markdown.split("\n"):
        s = line.strip()
        if OPEN_RE.fullmatch(s) or CLOSE_RE.fullmatch(s):
            continue
        out.append(_TOKEN_RE.sub("", line))
    return "\n".join(out)


# ---- 접기(MCP 커넥터 read_doc, docs/mcp-design.md 7-3) -----------------------------------

class BoundariesBroken(ValueError):
    """경계 주석 짝이 맞지 않아 블록을 표식으로 접을 수 없다. 실명이 새지 않게 본문을 내보내지 않는다."""

    def __init__(self, problems: list[str]):
        super().__init__("경계 주석이 깨져 표식 원고로 바꿀 수 없습니다: " + "; ".join(problems))
        self.problems = problems


def unfill_blocks(markdown: str) -> str:
    """끼운 고정 블록(<!-- block:… -->…<!-- /block -->)을 원래 표식(〔…〕)으로 되돌린다.

    insert_blocks의 거꾸로다: 줄 묶음 블록은 표식 한 줄, 줄 안 블록은 그 자리 표식. 경계 밖 글은 그대로 둔다.
    경계가 깨졌으면(짝 없음·겹침) BoundariesBroken — 블록 안 이름·연락처가 그대로 나가는 것보다 거부가 낫다.
    """
    crlf = "\r\n" in markdown
    text = _lf(markdown)
    parsed = parse_boundaries(text)
    if parsed.problems:
        raise BoundariesBroken([msg for _, msg in parsed.problems])
    out: list[str] = []
    pos = 0
    for span in sorted(parsed.spans, key=lambda s: s.start):
        out.append(text[pos:span.start])
        out.append(marker(span.key))
        pos = span.end
    out.append(text[pos:])
    folded = "".join(out)
    return folded.replace("\n", "\r\n") if crlf else folded


# ---- 다시 채우기 ---------------------------------------------------------------------

class RefillRefused(Exception):
    """경계 주석이 사라졌거나 깨져 다시 채우기를 할 수 없음. reasons는 화면에 보여 줄 이유."""

    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass
class RefillResult:
    markdown: str
    changed: bool
    replaced: list[str] = field(default_factory=list)        # 새 값으로 바꾼 key
    needs_confirm: list[str] = field(default_factory=list)   # 사용자가 블록 안을 고쳐 확인이 필요한 key
    orphaned: list[str] = field(default_factory=list)        # 문서에 있으나 새 값이 없는 블록(그대로 둠)
    not_in_document: list[str] = field(default_factory=list) # 새 값은 있으나 문서에 경계가 없는 블록
    block_hashes: dict[str, str] = field(default_factory=dict)


def refill(markdown: str, blocks: Mapping[str, str], *, expected: Iterable[str] | None = None,
           confirm: bool = False) -> RefillResult:
    """경계 주석 사이만 새 값으로 바꾼다("표 다시 채우기", 2-7).

    expected: 처음 끼울 때 넣은 블록 key(meta.block_hashes의 키). 그중 경계가 사라진 것이 있으면 거부.
    confirm: 사용자가 블록 안을 고친 경우에도 덮어쓴다. False면 아무것도 바꾸지 않고 needs_confirm을 돌려준다.
    """
    parsed = parse_boundaries(markdown)
    reasons = [f"{_line_no(markdown, pos)}번째 줄: {msg}" for pos, msg in parsed.problems]
    if expected is not None:
        lost = [k for k in expected if k not in parsed.keys]
        reasons += [f"{marker(k)} 블록의 경계 주석이 사라졌습니다" for k in lost]
    if reasons:
        raise RefillRefused(reasons)

    safe = {k: safe_content(_lf(v)) for k, v in blocks.items()}
    targets = [s for s in parsed.spans if s.key in safe]
    modified = sorted({s.key for s in targets if s.user_modified})
    orphaned = sorted({s.key for s in parsed.spans if s.key not in safe})
    missing = sorted(k for k in safe if k not in parsed.keys)
    if modified and not confirm:
        return RefillResult(markdown=markdown, changed=False, needs_confirm=modified,
                            orphaned=orphaned, not_in_document=missing)

    out: list[str] = []
    pos = 0
    replaced: list[str] = []
    for s in targets:
        out.append(markdown[pos:s.start])
        new_content = safe[s.key]
        if not s.user_modified and _lf(s.content) == new_content:
            out.append(markdown[s.start:s.end])         # 같은 값이면 원문(줄바꿈 형식 포함) 그대로
        elif s.line_block:
            out.append(wrap(s.key, new_content, True, s.newline))
        else:
            out.append(wrap(s.key, new_content, False))
        pos = s.end
        if s.key not in replaced:
            replaced.append(s.key)
    out.append(markdown[pos:])
    new = "".join(out)
    return RefillResult(
        markdown=new, changed=new != markdown, replaced=replaced, orphaned=orphaned,
        not_in_document=missing, block_hashes={k: sha256(safe[k]) for k in replaced},
    )


# ---- 검사 ----------------------------------------------------------------------------

_GUEST_LIKE = re.compile(r"^내빈\D*?(\d{1,3})?$")
_AFFIL_LIKE = re.compile(r"^소속\D*?(\d{1,3})?$")


def malformed_hint(key: str) -> str | None:
    """알려진 표식과 비슷하지만 꼴이 틀린 〔…〕이면 바른 꼴 안내, 아니면 None.

    〔내빈〕·〔내빈 1〕·〔내빈1〕·〔표:예 산〕·〔 연락처 〕·〔표:모름〕 같은 것. 알려진 표식·〔쪽나눔〕은 None.
    """
    if key == PAGE_BREAK_KEY or spec_of(key) is not None:
        return None
    norm = re.sub(r"\s+", "", key).replace("：", ":")
    if norm == PAGE_BREAK_KEY:
        return f"{PAGE_BREAK} 꼴로 써야 합니다"
    if norm.startswith("내빈"):
        g = _GUEST_LIKE.match(norm)
        if g and g.group(1):
            return f"{marker('내빈:' + str(int(g.group(1))))} 꼴로 써야 합니다"
        return "내빈 표식은 번호를 붙여 〔내빈:n〕 꼴로 써야 합니다(입력에 없는 내빈은 [확인 필요])"
    if norm.startswith("소속"):
        g = _AFFIL_LIKE.match(norm)
        if g and g.group(1):
            return f"{marker('소속:' + str(int(g.group(1))))} 꼴로 써야 합니다"
        return "소속 표식은 내빈 번호를 붙여 〔소속:n〕 꼴로 써야 합니다"
    if spec_of(norm) is not None:
        return f"{marker(norm)} 꼴로 써야 합니다"
    if norm.startswith("표:"):
        tables = ", ".join(marker(k) for k, s in MARKERS.items() if s.kind == "table")
        return f"알 수 없는 표 표식입니다(쓸 수 있는 표: {tables})"
    return None


def _line_of(markdown: str, m: re.Match) -> str:
    line_s = markdown.rfind("\n", 0, m.start()) + 1
    line_e = markdown.find("\n", m.end())
    return markdown[line_s: len(markdown) if line_e == -1 else line_e]


def check_blocks(markdown: str, filled: Iterable[str] = ()) -> list[Finding]:
    """남은·중복 고정 블록 표식('고정 블록' 오류)과 짝이 맞지 않는 경계 주석('주의').

    〔쪽나눔〕은 내보내기 지시 표식이라 보지 않는다. 경계 안의 글자는 보지 않는다.
    filled: 이미 채운 표식 key(InsertResult.inserted). 경계 주석이 없는 검사용 사본에서도 같은 표식이
    또 나오면 '남은 표식'이 아니라 '중복'으로 알린다. 꼴이 틀린 표식(〔내빈 1〕 등)도 '오류'로 잡는다.
    """
    parsed = parse_boundaries(markdown)
    done = parsed.keys | set(filled)
    out: list[Finding] = []
    for pos, msg in parsed.problems:
        out.append(Finding(level="주의", kind="고정 블록", message=f"경계 주석 짝이 맞지 않습니다: {msg}.",
                           line=_line_no(markdown, pos)))
    found: list[tuple[re.Match, str]] = []
    for m in find_markers(markdown, parsed):
        key = m.group(1)
        spec = spec_of(key)
        mk = m.group(0)
        if key in done and spec is not None and not spec.repeatable:
            msg = f"고정 블록 표식 {mk}이(가) 두 번 이상 나옵니다. 첫 번째만 채웠습니다."
        else:
            msg = f"고정 블록 표식 {mk}이(가) 채워지지 않고 남아 있습니다."
        found.append((m, msg))
    for m in MARKER_RE.finditer(markdown):
        if parsed.covered(m.start()):
            continue
        hint = malformed_hint(m.group(1))
        if hint:
            found.append((m, f"고정 블록 표식 {m.group(0)}의 꼴이 잘못되었습니다. {hint}."))
    found.sort(key=lambda t: t[0].start())
    for m, msg in found:
        out.append(Finding(level="오류", kind="고정 블록", message=msg,
                           excerpt=_line_of(markdown, m).strip()[:80], line=_line_no(markdown, m.start())))
    return out


__all__ = [
    "MARKERS", "RequiredBlock", "REQUIRED_BLOCKS", "default_required", "required_from_skeleton",
    "skeleton_missing", "InsertResult", "insert_blocks", "strip_boundaries", "RefillRefused",
    "RefillResult", "refill", "check_blocks", "parse_boundaries", "BlockSpan", "sha256", "short_sha",
    "safe_content", "malformed_hint", "unfill_blocks", "BoundariesBroken",
]
