"""학교 서식 규칙 검사 — 날짜 '2026. 12. 4.', 시각 24시각제 'HH:MM', 본문·붙임 끝의 '끝.'.

규정에서 확인한 것만 넣는다. 위반은 모두 '주의'. 날짜 찾기는 facts.py도 함께 쓴다.
2단계: 문서 종류별 서식 프로필(CheckProfile, docs/stage2-design.md 6-3)과
'끝.' 앞 띄움·혼자 한 줄·표로 끝남(EndRules, 6-1). 프로필·EndRules를 주지 않으면 1단계 동작 그대로다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.contracts import CheckProfile, Finding

EXCERPT_MAX = 80
WEEKDAYS = "월화수목금토일"


# ---- 공용 도구 --------------------------------------------------------------

def excerpt(line: str, start: int = 0, end: int | None = None) -> str:
    """걸린 부분 주변을 80자 이내로 자른다."""
    text = line.strip()
    if len(text) <= EXCERPT_MAX:
        return text
    lead = len(line) - len(line.lstrip())
    s, e = max(0, start - lead), (end if end is not None else start) - lead
    left = max(0, min(s - 20, len(text) - EXCERPT_MAX))
    if e > left + EXCERPT_MAX:  # 걸린 부분이 길면 앞부분부터
        left = s
    return text[left:left + EXCERPT_MAX]


class _Collector:
    """같은 위치·같은 종류의 항목을 한 번만 담는다."""

    def __init__(self) -> None:
        self.items: list[Finding] = []
        self._seen: set[tuple] = set()

    def add(self, key: tuple, finding: Finding) -> None:
        if key in self._seen:
            return
        self._seen.add(key)
        self.items.append(finding)


# ---- 날짜 찾기 --------------------------------------------------------------

@dataclass
class DateMatch:
    start: int          # 줄 안 위치 (요일 괄호 제외)
    end: int
    text: str           # 날짜 부분 원문
    year: int | None    # 문서에 연도가 없으면 None
    month: int
    day: int
    weekday: str | None  # 바로 뒤 괄호 속 요일 한 글자
    weekday_end: int     # 요일 괄호까지 포함한 끝 위치
    style: str           # 'dot' | 'dash' | 'korean' | 'md_dot' | 'md_korean'


_WD = re.compile(r"\s?\(\s*([월화수목금토일])(?:요일)?\s*\)")

# 순서가 중요하다: 연도 있는 형태를 먼저 잡고, 잡힌 자리는 다음 형태가 건드리지 않는다.
_DATE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("korean", re.compile(r"(?<!\d)(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")),
    ("dot", re.compile(r"(?<![\d.])(\d{4})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})(?!\d|,\d)\.?")),
    ("dash", re.compile(r"(?<![\d-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d-])")),
    ("md_korean", re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")),
    # '12. 4.' — 번호 목록·소수와 헷갈리지 않게 점 뒤 공백이 있거나 요일 괄호가 붙은 것만
    ("md_dot", re.compile(r"(?<![\d.,])(\d{1,2})\.(\s?)(\d{1,2})\.(?!\d)")),
]


def _valid(y: int, m: int, d: int) -> bool:
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


_CHAIN_AFTER = re.compile(r"\s?\d{1,2}\.")
_CHAIN_BEFORE = re.compile(r"\d\.\s?$")


def _md_dot_ok(line: str, s: int, e: int, space: str, found: list["DateMatch"]) -> bool:
    """요일 괄호 없는 'M. D.'는 번호 매김('1. 2. 3.')·참조('표 3. 4.')와 헷갈리므로
    같은 줄에 연도 있는 날짜나 '~' 범위가 있을 때만 날짜로 본다."""
    if not space:
        return False   # '12.4.'처럼 붙여 쓴 것은 요일 괄호가 있어야 한다
    if _CHAIN_AFTER.match(line, e) or _CHAIN_BEFORE.search(line[:s]):
        return False
    return "~" in line or any(d.year is not None for d in found)


def find_dates(line: str) -> list[DateMatch]:
    """한 줄에서 날짜를 찾는다. 연도 없는 날짜는 year=None."""
    taken: list[tuple[int, int]] = []
    out: list[DateMatch] = []
    for style, pat in _DATE_PATTERNS:
        for m in pat.finditer(line):
            s, e = m.span()
            if any(s < te and ts < e for ts, te in taken):
                continue
            if style == "md_dot":
                mo, dy, year = int(m.group(1)), int(m.group(3)), None
            elif style == "md_korean":
                mo, dy, year = int(m.group(1)), int(m.group(2)), None
            else:
                year, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if not _valid(year or 2000, mo, dy):  # 2000년은 윤년이라 2월 29일도 통과
                continue
            wm = _WD.match(line, e)
            if style == "md_dot" and not wm and not _md_dot_ok(line, s, e, m.group(2), out):
                continue
            taken.append((s, e))
            out.append(DateMatch(
                start=s, end=e, text=m.group(0), year=year, month=mo, day=dy,
                weekday=wm.group(1) if wm else None,
                weekday_end=wm.end() if wm else e, style=style,
            ))
    out.sort(key=lambda d: d.start)
    return out


# ---- 시각 찾기 --------------------------------------------------------------

_TIME_BAD: list[re.Pattern[str]] = [
    re.compile(r"(오전|오후|낮|밤|저녁|새벽)\s*\d{1,2}(?:\s*:\s*\d{2}|\s*시(?:\s*\d{1,2}\s*분|\s*반)?)"),
    re.compile(r"(?<![\d:])\d{1,2}(?::\d{2})?\s*(?:[AaPp]\.?[Mm]\.?)(?![A-Za-z])"),
    # '14시' '2시 30분' — '2시간' '24시각제' 같은 낱말은 빼려고 뒤에 오는 글자를 제한한다
    re.compile(r"(?<![\d:])\d{1,2}시(?:\s*\d{1,2}\s*분|\s*반)?(?=$|[^가-힣]|분|부터|경|에|까지|이후|이전|전|후)"),
    re.compile(r"(?<![\d:])\d:\d{2}(?!\d)"),   # '9:00' — 두 자리 시가 아님
]


def _bad_times(line: str) -> list[tuple[int, int]]:
    taken: list[tuple[int, int]] = []
    for pat in _TIME_BAD:
        for m in pat.finditer(line):
            s, e = m.span()
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
    return sorted(taken)


# ---- 끝 표시 ---------------------------------------------------------------

# Markdown 제목('# 붙임 1 …')은 붙임 문서의 머리라 붙임 목록으로 보지 않는다
_ATTACH = re.compile(r"^[\s>*_-]*붙\s*임")
_END = re.compile(r"끝\s*\.\s*$")
_ATTACH_ITEM = re.compile(r"^[\s>*_-]*\d+\.\s")   # 붙임 목록의 번호 항목('2. 계획(안) 1부. 끝.')


def _clean_tail(line: str) -> str:
    return line.rstrip().rstrip("*_` ").rstrip()


def _end_mark_line(lines: list[str]) -> int | None:
    """'끝.'이 와야 할 줄 번호(0부터). 붙임이 있으면 붙임 목록의 마지막 줄."""
    nonempty = [i for i, ln in enumerate(lines) if ln.strip()]
    if not nonempty:
        return None
    attach = [i for i, ln in enumerate(lines) if _ATTACH.match(ln)]
    if attach:
        i = attach[-1]
        last = i
        j = i + 1
        while j < len(lines):
            ln = lines[j]
            if not ln.strip():
                # 편집본을 다시 읽은 글은 문단마다 빈 줄이 들어간다('붙임 1. …' / 빈 줄 / '2. … 끝.').
                # 빈 줄 다음 첫 글줄이 번호 붙임 항목이면 붙임 목록이 이어진 것으로 본다
                k = j
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and _ATTACH_ITEM.match(lines[k]):
                    j = k
                    continue
                break
            if ln.lstrip().startswith(("#", "□", "|")):
                break
            last = j
            j += 1
        return last
    return nonempty[-1]


@dataclass(frozen=True)
class EndRules:
    """'끝.' 2단계 규칙(6-1). 3-1-26 제13조①·②, 묶음 설정 end_after_table."""
    spacing: bool = True               # 본문 끝에서 한 자 띄우고 '끝.'
    alone_short: int | None = 30       # '끝.'이 혼자 한 줄인데 앞 줄이 이 글자 수보다 짧으면 주의(None이면 안 봄).
                                       # 앞 줄이 오른쪽 한계선에 닿아 줄을 바꾼 경우(제13조②)는 맞으므로 짧을 때만 본다
    after_table: bool = True           # 표로 끝나면 표 안 '이하 빈칸' 또는 표 마지막 칸의 '끝.'을 인정


def _is_table_line(line: str) -> bool:
    return line.lstrip().startswith("|")


# 사회자 대본 표(머리에 '멘트')는 구어체라 'tables' 범위에서 뺀다(6-3 scenario: 진행표 표 안에서만)
_SCRIPT_HEAD = ("멘트",)


def _table_lines(lines: list[str]) -> set[int]:
    """'tables' 범위에 드는 줄 번호(0부터): '|' 덩어리 중 대본 표가 아닌 것."""
    out: set[int] = set()
    i = 0
    while i < len(lines):
        if not _is_table_line(lines[i]):
            i += 1
            continue
        block = _table_block(lines, i)
        if not any(k in lines[block[0]] for k in _SCRIPT_HEAD):
            out.update(block)
        i = block[-1] + 1
    return out


def _in_scope(scope: str, i: int, table_lines: set[int]) -> bool:
    if scope == "none":
        return False
    if scope == "tables":
        return i in table_lines
    return True


def _table_block(lines: list[str], i: int) -> list[int]:
    """i번 줄이 속한 '|' 덩어리의 줄 번호들(0부터)."""
    s = i
    while s > 0 and _is_table_line(lines[s - 1]):
        s -= 1
    e = i
    while e + 1 < len(lines) and _is_table_line(lines[e + 1]):
        e += 1
    return list(range(s, e + 1))


def _check_end_mark(lines: list[str], rules: EndRules | None, col: _Collector) -> None:
    i = _end_mark_line(lines)
    if i is None:
        return
    tail = _clean_tail(lines[i])
    if rules is not None and rules.after_table and _is_table_line(lines[i]):
        block = _table_block(lines, i)
        last_cells = [c.strip() for c in tail.strip().strip("|").split("|")]
        if any("이하 빈칸" in re.sub(r"\s+", " ", lines[j]) or "이하빈칸" in lines[j] for j in block) \
                or any(_END.search(_clean_tail(c)) for c in last_cells if c):
            return
        col.add(("끝 표시", i + 1, 0), Finding(
            level="주의", kind="끝 표시",
            message="본문이 표로 끝나면 표 아래에 한 자 띄우고 '끝.'을 쓰거나, 표 안에 '이하 빈칸'을 씁니다.",
            excerpt=excerpt(lines[i]), line=i + 1,
        ))
        return
    m = _END.search(tail)
    if not m:
        col.add(("끝 표시", i + 1, 0), Finding(
            level="주의", kind="끝 표시",
            message="본문(붙임이 있으면 붙임 목록) 마지막에 '끝.' 표시가 없습니다.",
            excerpt=excerpt(lines[i]), line=i + 1,
        ))
        return
    if rules is None:
        return
    before = tail[:m.start()].rstrip("*_`")   # '본문입니다. **끝.**'의 앞 강조 기호
    if before.strip():
        if rules.spacing and not before[-1].isspace():
            col.add(("끝 표시", i + 1, 1), Finding(
                level="주의", kind="끝 표시",
                message="본문 끝에서 한 자를 띄우고 '끝.'을 씁니다(3-1-26 제13조①).",
                excerpt=excerpt(lines[i], m.start(), m.end()), line=i + 1,
            ))
        return
    # '끝.'이 혼자 한 줄 — 앞 줄이 짧으면 줄을 바꿀 까닭이 없다
    if rules.alone_short is None:
        return
    prev = next((j for j in range(i - 1, -1, -1) if lines[j].strip()), None)
    if prev is None or _is_table_line(lines[prev]):
        return   # 표 아래 '끝.'은 맞다(end_after_table)
    if len(lines[prev].strip()) < rules.alone_short:
        col.add(("끝 표시", i + 1, 2), Finding(
            level="주의", kind="끝 표시",
            message="'끝.'을 따로 한 줄에 썼습니다. 앞 줄 끝에서 한 자 띄우고 이어 씁니다(3-1-26 제13조①).",
            excerpt=excerpt(lines[i]), line=i + 1,
        ))


# ---- 검사 ------------------------------------------------------------------

def _is_school_date(d: DateMatch) -> bool:
    return d.text.rstrip() == f"{d.year}. {d.month}. {d.day}."


def check_format(
    markdown: str,
    require_end_mark: bool = True,
    profile: CheckProfile | None = None,
    end_rules: EndRules | None = None,
) -> list[Finding]:
    """날짜·시각 표기와 '끝.' 검사. profile이 없으면 1단계 기본(모두 엄격), end_rules가 없으면 1단계 '끝.' 검사만."""
    prof = profile or CheckProfile()
    col = _Collector()
    lines = markdown.splitlines()
    tlines = _table_lines(lines)
    for no, line in enumerate(lines, start=1):
        for d in find_dates(line) if _in_scope(prof.date_scope, no - 1, tlines) else ():
            # 연도 없는 날짜('12. 4.' '12월 4일')는 표·일정 안에서 흔히 써서 보지 않는다
            if d.year is None or _is_school_date(d):
                continue
            if prof.date_style == "press" and d.style == "korean":
                continue   # 보도자료 기사체 '2026년 3월 19일' 허용
            want = f"{d.year}. {d.month}. {d.day}."
            col.add(("날짜 표기", no, d.start), Finding(
                level="주의", kind="날짜 표기",
                message=f"날짜는 학교 서식대로 '{want}' 형태로 씁니다('{d.text.strip()}').",
                excerpt=excerpt(line, d.start, d.end), line=no,
            ))
        for s, e in _bad_times(line) if _in_scope(prof.time_scope, no - 1, tlines) else ():
            col.add(("시각 표기", no, s), Finding(
                level="주의", kind="시각 표기",
                message=f"시각은 24시각제 'HH:MM' 형태로 씁니다('{line[s:e].strip()}'). 예: 14:00",
                excerpt=excerpt(line, s, e), line=no,
            ))
    if require_end_mark and prof.end_mark:
        _check_end_mark(lines, end_rules, col)
    return col.items
