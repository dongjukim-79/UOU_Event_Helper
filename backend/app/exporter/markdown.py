"""내보내기 전 원고 손질 — 경계 주석 벗기기, 남은 표식 검사, 날짜 이스케이프, 평문·붙임 분리.

docs/stage2-design.md 2-2·2-3·5-1. 원고(document.md)에는 평문 날짜만 두고, kordoc에 넘기기
직전에만 여기서 이스케이프한다. 사실 대조는 이 손질 전 원고로 한다(5-1 '사실 대조 위치').

실측(kordoc 4.24.80):
- HTML 주석(`<!-- block:… -->`)을 지우지 않고 글자 그대로 찍는다 → 반드시 벗긴다.
- 날짜로 시작하는 줄('2027. 3. 18.(목) …')을 번호 목록으로 읽어 연도를 잃는다('3. 18.(목) …').
  목록 항목 안('- 2027. 3. 18. …')도 같다 → 줄 머리(목록 기호 뒤 포함)의 연도 뒤 점만 `\\.`로 바꾼다.
  '2027. 3월 중 …'처럼 연도 뒤에 '월'이 와도 같다.
- 연도 없이 월·일로 시작하는 줄('3. 18.(목) …', '10. 5.(화) …')은 Markdown 번호 목록으로 읽힐 뿐 아니라,
  `\\.`로 이스케이프해도 kordoc 개요 처리(LEGAL_RE `^\\d{1,2}\\.\\s+` — NBSP도 공백으로 침)가 '3.'을
  항목 번호로 떼어 내고, 기안문 프리셋에서는 번호를 새로 매겨 월을 잃는다('1.⇥18.(목)').
  → `3\\.` 뒤에 표지 글자 DATE_GUARD(사용자 정의 영역 U+E000, 공백 아님)를 끼워 번호로 읽히지 않게 하고,
  후처리(postfix)가 HWPX에서 표지 글자를 지운다. 최종 문서에는 남지 않는다.
- 표 칸 안과 줄 가운데 날짜는 그대로 둬도 된다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.blocks.markers import MARKER_RE, PAGE_BREAK_KEY, spec_of

PAGE_BREAK = "〔쪽나눔〕"
# 월·일 날짜 줄 머리의 번호 오인을 막는 표지 글자. kordoc 입력에만 넣고 postfix가 HWPX에서 지운다.
DATE_GUARD = ""


def _is_marker_key(key: str) -> bool:
    """남은 표식으로 볼 〔…〕 안 글자. I 단위 표식 목록(app.blocks.markers.MARKERS)을 기준으로 하고,
    목록에 없어도 '표:…'·'내빈…' 꼴은 표식으로 본다(끼우지 못한 표를 놓치지 않게).
    〔쪽나눔〕은 내보내기 지시 표식이라 세지 않는다. 〔별표 1〕처럼 표식이 아닌 괄호 글은 그대로 둔다."""
    key = key.strip()
    if key == PAGE_BREAK_KEY:
        return False
    return (spec_of(key) is not None or key.startswith("표:") or key.startswith("내빈")
            or _BAD_AFFILIATION_KEY.match(key) is not None)


# 꼴이 틀린 〔소속〕 표식(〔소속 1〕·〔소속1〕·〔소속：1〕·〔소속〕·〔소속:1 표식〕) — 문서 검사는 '오류'로 잡는데
# 내보내기가 통과시키던 것(적대적 검토 2026-11-17). 〔소속 기관 명단〕 같은 글은 표식이 아니다
_BAD_AFFILIATION_KEY = re.compile(r"^소속\s*(?:[:：]\s*)?[0-9０-９]*\s*(?:표식)?$")
# 괄호를 바꿔 쓴 소속 표식: '[소속:1]', 지침 표 칸 글자를 옮긴 '소속:1 표식'
_AFFILIATION_VARIANT = re.compile(r"\[\s*소속\s*[:：]\s*\d{1,3}\s*(?:표식\s*)?\]|(?<![〔\[:：\w])소속\s*[:：]\s*\d{1,3}[ \t]*표식")


_COMMENT = re.compile(r"<!--[\s\S]*?-->")
_BLOCK = re.compile(
    r"<!--\s*block:(?P<name>[^\s>]+)(?:\s+sha=(?P<sha>[0-9a-fA-F]+)[^>]*?)?\s*-->"
    r"(?P<body>[\s\S]*?)<!--\s*/block\s*-->"
)
_FENCE = re.compile(r"^\s*(```|~~~)")
# 줄 머리: 들여쓰기, 인용(>), 목록 기호(-, *, +, 1. 1)) 몇 겹 뒤
_LEAD = r"^(?P<lead>[ \t]*(?:>[ \t]?)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*)"
# 4자리 연도 + '.' + (월 + '.' | 월 + '월')
_LEADING_DATE = re.compile(_LEAD + r"(?P<year>\d{4})\.(?=[ \t ]*\d{1,2}(?:\.|[ \t]*월))")
# 연도 없는 월 + '.' + 일 + '.'. 일 뒤에 숫자가 이어지면('10. 5.5%') 날짜로 보지 않는다
_LEADING_MONTH_DAY = re.compile(
    _LEAD + r"(?P<month>\d{1,2})\\?\.(?P<gap>[ \t ]*)(?P<day>\d{1,2})\.(?!\d)"
)
_PAGE_BREAK_LINE = re.compile(r"^[ \t]*(?:>[ \t]?)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*〔쪽나눔〕[ \t]*$")


class ExportPrepError(ValueError):
    """내보낼 수 없는 원고(남은 표식 등). 메시지는 화면에 그대로 보여 줄 한국어."""

    def __init__(self, message: str, markers: list[str] | None = None):
        super().__init__(message)
        self.markers = markers or []


def strip_comments(md: str) -> str:
    """경계 주석을 포함한 모든 HTML 주석을 벗긴다. 주석만 있던 줄은 줄째 지운다."""
    out: list[str] = []
    for line in _COMMENT.sub("\x00", md).split("\n"):
        if "\x00" in line and not line.replace("\x00", "").strip():
            continue
        out.append(line.replace("\x00", ""))
    return "\n".join(out)


def leftover_markers(md: str) -> list[str]:
    """끼우지 않고 남은 고정 블록 표식(중복 없이, 나온 순서). 〔쪽나눔〕은 세지 않는다."""
    seen: list[str] = []
    text = strip_comments(md)
    for m in MARKER_RE.finditer(text):
        if _is_marker_key(m.group(1)) and m.group(0) not in seen:
            seen.append(m.group(0))
    for m in _AFFILIATION_VARIANT.finditer(MARKER_RE.sub(" ", text)):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    return seen


def ensure_no_markers(md: str) -> None:
    left = leftover_markers(md)
    if left:
        raise ExportPrepError(
            "고정 블록 표식이 아직 남아 있어 내보낼 수 없습니다: " + ", ".join(left)
            + ". 문서 화면에서 '표 다시 채우기'를 하거나 표식을 지운 뒤 다시 내보내세요.",
            left,
        )


def escape_dates(md: str) -> str:
    """줄 머리 날짜가 번호 목록으로 읽히지 않게 한다. 코드 울타리 안과 표 줄은 건드리지 않는다.

    - '2027. 3. 18.'·'2027. 3월' → 연도 뒤 점을 `\\.`로.
    - '3. 18.(목)'·'10. 5.' → `3\\.` + DATE_GUARD(월 1~12, 일 1~31일 때만). '1. 관련'처럼 뒤에
      '숫자.'이 오지 않는 진짜 번호는 건드리지 않는다.
    이미 이스케이프된 줄은 정규식에 걸리지 않으므로 두 번 넣지 않는다.
    """
    out: list[str] = []
    in_fence = False
    for line in md.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence or line.lstrip().startswith("|"):
            out.append(line)
            continue
        new = _LEADING_DATE.sub(lambda m: f"{m.group('lead')}{m.group('year')}\\.", line, count=1)
        if new == line:
            new = _LEADING_MONTH_DAY.sub(_guard_month_day, line, count=1)
        out.append(new)
    return "\n".join(out)


def _guard_month_day(m: re.Match[str]) -> str:
    if not (1 <= int(m.group("month")) <= 12 and 1 <= int(m.group("day")) <= 31):
        return m.group(0)
    return f"{m.group('lead')}{m.group('month')}\\.{DATE_GUARD}{m.group('gap')}{m.group('day')}."


def unescape(md: str) -> str:
    """사용자가 직접 써 넣은 이스케이프를 되돌린다(평문용)."""
    return md.replace("\\.", ".").replace("\\~", "~").replace(DATE_GUARD, "")


def normalize_page_breaks(md: str) -> str:
    """〔쪽나눔〕을 앞뒤 빈 줄을 둔 독립 문단으로 만든다(목록 기호·들여쓰기는 뗀다).

    문단 안에 붙어 있으면 kordoc이 앞 문단에 이어 붙여 후처리가 찾지 못한다.
    """
    lines = md.split("\n")
    out: list[str] = []
    for line in lines:
        if _PAGE_BREAK_LINE.match(line):
            if out and out[-1].strip():
                out.append("")
            out.append(PAGE_BREAK)
            out.append("")
            continue
        if out and out[-1] == PAGE_BREAK:
            out.append("")
        out.append(line)
    # 연속 빈 줄 정리
    cleaned: list[str] = []
    for line in out:
        if not line.strip() and cleaned and not cleaned[-1].strip():
            continue
        cleaned.append(line)
    return "\n".join(cleaned)


def prepare_for_kordoc(md: str) -> str:
    """현재본 → kordoc 입력. 5-1의 순서: 표식 검사 → 주석 벗기기 → 쪽 나눔 정리 → 날짜 이스케이프."""
    ensure_no_markers(md)
    text = strip_comments(md.replace("\r\n", "\n"))
    text = normalize_page_breaks(text)
    text = escape_dates(text)
    return text.strip("\n") + "\n"


# ---- 공문 문단 번호(보고서형 문서 안의 공문 구획) ------------------------------------------

# 공문 항목 번호 줄: '1. …'·'가. …'·'1) …'·'가) …'·'(1) …'·'(가) …'(kordoc LEGAL_RE와 같은 꼴, 들여쓰기 허용)
_LETTER_ITEM = re.compile(
    r"^[ \t]*(?P<num>\d{1,2}[.)]|[가-힣][.)]|\(\d{1,2}\)|\([가-힣]\))(?P<gap>[ \t]+)(?P<rest>\S.*)$"
)


def letter_numbering(md: str) -> str:
    """보고서형 프리셋으로 찍는 공문 문단을 공문 번호(1. 가. 1) …) 그대로 두게 한다.

    실측(kordoc 4.24.80, 보고서 프리셋): Markdown 번호 목록('1. …')은 □ 항목(0단계)이 되어 번호를 잃고
    □ 한 줄 검사(31자 남짓)에 걸린다. 번호를 `1\\.`·`1\\)`로 이스케이프해 문단으로 넘기면 kordoc 개조식이
    LEGAL_RE로 번호를 읽어 공문 번호 서식(번호 + 탭, 단계별 들여쓰기)으로 찍고 □ 한 줄 검사를 하지 않는다.
    - 번호 줄의 들여쓰기는 뗀다(단계는 번호 꼴로 정해진다. 4칸 들여쓰기는 코드 블록이 된다).
    - '3. 18.(목) …'처럼 월·일로 시작하는 줄은 번호로 보지 않는다(escape_dates가 따로 지킨다).
    - 코드 울타리 안과 표 줄은 건드리지 않는다.
    """
    out: list[str] = []
    in_fence = False
    for line in md.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence or line.lstrip().startswith("|"):
            out.append(line)
            continue
        m = _LETTER_ITEM.match(line)
        md_day = _LEADING_MONTH_DAY.match(line)
        # 날짜 줄 예외는 번호 자리 자체가 월일 때만이다. _LEAD가 목록 번호를 삼키므로 '1. 2027. 3. 18.(목) …'·
        # '2. 3. 18.(목) …'처럼 내용이 날짜로 시작하는 번호 항목도 맞는데, 그 줄은 번호 항목이다
        is_date = (md_day is not None and m is not None and md_day.start("month") == m.start("num")
                   and 1 <= int(md_day.group("month")) <= 12 and 1 <= int(md_day.group("day")) <= 31)
        if m and not is_date:
            num = m.group("num")
            if num[0].isdigit():                 # '1.'·'1)'만 Markdown 번호 목록 기호다
                num = num[:-1] + "\\" + num[-1]
            # 내용이 날짜로 시작하면('2. 3. 18.(목) …') 그 날짜도 번호로 읽히지 않게 지킨다. 번호를 이스케이프한
            # 줄은 _LEAD가 번호로 보지 않아 뒤의 escape_dates가 내용 머리 날짜를 찾지 못한다
            out.append(f"{num} {_guard_item_date(m.group('rest'))}")
            continue
        out.append(line)
    return "\n".join(out)


# 번호 항목 내용 머리의 연도 날짜(이스케이프 뒤 '2027\. 3. 18.'). 실측(kordoc 4.24.80): 번호 항목 안에서는
# '2027\. 3. 18.'이 '2027. 3.18.'로 붙어 찍힌다 → 월 뒤에도 표지 글자를 끼우면 '2027. 3. 18.' 그대로 남는다.
_ITEM_YEAR_DATE = re.compile(r"^(?P<y>\d{4}\\\.[ \t ]*)(?P<month>\d{1,2})\.(?P<gap>[ \t ]*)(?P<day>\d{1,2})\.(?!\d)")


def _guard_item_date(rest: str) -> str:
    """공문 번호 항목 내용이 날짜로 시작하면('2. 3. 18.(목) …', '1. 2027. 3. 18.(목) …') 그 날짜가 번호로
    읽히지 않게 지킨다. 번호를 이스케이프한 줄은 _LEAD가 번호로 보지 않아 뒤의 escape_dates가 찾지 못한다."""
    rest = escape_dates(rest)
    m = _ITEM_YEAR_DATE.match(rest)
    if m and 1 <= int(m.group("month")) <= 12 and 1 <= int(m.group("day")) <= 31:
        rest = (f"{m.group('y')}{m.group('month')}\\.{DATE_GUARD}{m.group('gap')}{m.group('day')}."
                + rest[m.end():])
    return rest


# ---- 붙임 분리 ------------------------------------------------------------------

@dataclass
class SplitDoc:
    body: str                      # 붙임 블록을 뺀 본문(주석 포함 원고 그대로)
    attachment: str | None         # 붙임 1 원고(주석 벗기기 전). 블록이 없으면 None
    attachment_title: str = ""     # 붙임 구획 제목(있으면)


# 붙임 구획 머리: '붙임 1 …'(번호), 또는 제목·구분선·굵게 꼴의 번호 없는 '# 붙임 …'(venue 골격).
# 번호도 머리 꼴도 없는 '붙임  … 1부.  끝.' 줄(공문 붙임 목록)은 머리로 보지 않는다.
_ATT_HEAD = re.compile(
    r"^\s*(?:(?:#{1,6}\s*|-{3,}\s*|\*\*)?\s*붙임\s*1\b|(?:#{1,6}\s*|-{3,}\s*|\*\*)\s*붙임(?:\s|$)).*$"
)


def split_attachment(md: str, block: str = "협조") -> SplitDoc:
    """`<!-- block:협조 … -->` 블록(붙임 1 협조 요청 표)을 본문에서 떼어 낸다.

    블록 바로 앞(빈 줄만 사이에 둔) 줄이 붙임 구획 머리('## 붙임 1 …', '--- 붙임 1 (별도 파일) ---',
    venue의 번호 없는 '# 붙임 장비·집기 요청 내용')면
    그 줄부터 떼고 제목으로 쓴다. 블록 뒤 내용은 본문에 남긴다.
    """
    for m in _BLOCK.finditer(md):
        if m.group("name") != block:
            continue
        before = md[: m.start()]
        after = md[m.end():]
        title = ""
        lines = before.split("\n")
        # 마지막 줄은 블록 시작 줄의 앞부분(보통 빈 문자열)
        idx = len(lines) - 1
        while idx > 0 and not lines[idx - 1].strip():
            idx -= 1
        if idx > 0 and _ATT_HEAD.match(lines[idx - 1]):
            title = re.sub(r"^[#\s*-]+|[*\s-]+$", "", lines[idx - 1]).strip()
            before = "\n".join(lines[: idx - 1])
        body = (before.rstrip("\n") + "\n" + after.lstrip("\n")).strip("\n") + "\n"
        return SplitDoc(body=body, attachment=m.group("body").strip("\n") + "\n", attachment_title=title)
    return SplitDoc(body=md, attachment=None)


# ---- 전자결재 본문 평문 -------------------------------------------------------------

_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HEADING = re.compile(r"^(\s*)#{1,6}\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[*+]\s+")
_QUOTE = re.compile(r"^(\s*)>\s?")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_EMPH = re.compile(r"(\*\*|__)(.+?)\1")
_CODE = re.compile(r"`([^`]*)`")
# 단일 강조 *글*·_글_: 앞뒤가 글자(숫자·한글 포함)면 강조로 보지 않는다(곱셈 2*3, 이름_붙임_말 보존)
_EM1 = re.compile(r"(?<![\w*\\])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w*])")
_STRIKE = re.compile(r"~~(.+?)~~")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
# 영문자로 시작하는 HTML 태그만(〈행사명〉·<행사명> 같은 한글 자리표시는 남김)
_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")
_HR = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")


def to_plaintext(md: str) -> str:
    """전자결재 입력창에 붙여 넣을 평문(5-1).

    Markdown 기호(`#`, `**`, 인용 `>`, 표 구분선, 경계 주석, 백슬래시 이스케이프)를 빼고
    번호(1. 가. 1) …)·들여쓰기·'끝.'은 그대로 둔다. `-` 항목 기호는 공문 특수기호이기도 해서 남기고,
    `*`·`+` 목록 기호만 `-`로 바꾼다. 〔쪽나눔〕 줄은 지운다. 남은 고정 블록 표식이 있으면 거부한다.
    """
    ensure_no_markers(md)
    text = strip_comments(md.replace("\r\n", "\n"))
    out: list[str] = []
    in_fence = False
    for raw in text.split("\n"):
        line = raw.rstrip()
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            out.append(line)
            continue
        if line.strip() == PAGE_BREAK or _PAGE_BREAK_LINE.match(line):
            continue
        if _HR.match(line) or _TABLE_SEP.match(line):
            continue
        m = _HEADING.match(line)
        if m:
            line = m.group(1) + m.group(2)
        line = _QUOTE.sub(r"\1", line)
        line = _BULLET.sub(r"\1- ", line)
        is_table = line.lstrip().startswith("|")
        if is_table:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            indent = line[: len(line) - len(line.lstrip())]
            line = indent + "  ".join(c for c in cells)
        line = _LINK.sub(r"\1", line)
        line = _EMPH.sub(r"\2", line)
        line = _CODE.sub(r"\1", line)
        line = _STRIKE.sub(r"\1", line)
        line = _EM1.sub(r"\2", line)
        line = _BR.sub(" " if is_table else "\n", line)
        line = _HTML_TAG.sub("", line)
        line = unescape(line)
        if line.endswith("\\"):           # Markdown 강제 줄바꿈
            line = line[:-1].rstrip()
        out.append(line.rstrip())
    # 연속 빈 줄은 하나로, 앞뒤 빈 줄은 뺀다
    cleaned: list[str] = []
    for line in out:
        if not line.strip() and (not cleaned or not cleaned[-1].strip()):
            continue
        cleaned.append(line)
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()
    return "\n".join(cleaned) + "\n"


# ---- 공문 두문 ------------------------------------------------------------------

_HEAD_LINE = re.compile(
    r"^\s*(?:\*\*)?\s*(수\s*신|제\s*목|\(\s*경\s*유\s*\)|경\s*유)\s*(?:\*\*)?\s*[:：]?\s*(.*?)\s*$"
)


@dataclass
class OfficialParts:
    to: str | None
    title: str | None
    via: str | None
    body: str


def split_official_head(md: str) -> OfficialParts:
    """원고 머리의 '수신 …', '(경유) …', '제목 …' 줄과 첫 `# 제목`을 떼어 낸다.

    kordoc 기안문 프리셋은 두문(수신·제목)을 `--doc-head`와 첫 H1에서 만들므로,
    원고에 줄로 적힌 두문을 그대로 넘기면 본문에 한 번 더 찍힌다.
    """
    lines = md.split("\n")
    to = title = via = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        h = _HEADING.match(line)
        if h and title is None and line.lstrip().startswith("# "):
            title = h.group(2).strip()
            i += 1
            continue
        m = _HEAD_LINE.match(line)
        if not m:
            break
        key = re.sub(r"[\s()]", "", m.group(1))
        val = _EMPH.sub(r"\2", m.group(2)).strip()
        if key == "수신":
            to = val
        elif key == "제목":
            title = val
        else:
            via = val
        i += 1
    return OfficialParts(to=to, title=title, via=via, body="\n".join(lines[i:]))


def first_title(md: str) -> str:
    """메타데이터 제목: 첫 `# 제목`, 없으면 '제목 …' 줄, 없으면 첫 글줄."""
    text = strip_comments(md)
    for line in text.split("\n"):
        if line.startswith("# "):
            return unescape(_EMPH.sub(r"\2", line[2:])).strip()
    parts = split_official_head(text)
    if parts.title:
        return unescape(parts.title)
    for line in text.split("\n"):
        if line.strip() and line.strip() != PAGE_BREAK:
            return unescape(_EMPH.sub(r"\2", line.strip().lstrip("#").strip()))[:80]
    return ""
