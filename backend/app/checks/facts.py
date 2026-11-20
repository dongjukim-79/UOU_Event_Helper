"""사실 대조 — 만든 문서(Markdown)를 event.json과 코드 계산값으로 검사한다.

문서를 고치지 않고 항목 목록만 돌려준다. 검사 종류와 수준은 docs/stage1-design.md 7장,
2단계 추가 규칙은 docs/stage2-design.md 6장(bundle을 넘기면 켜진다).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, timedelta

from app.checks.format_rules import (
    WEEKDAYS,
    DateMatch,
    EndRules,
    _Collector,
    check_format,
    excerpt,
    find_dates,
)
from app.checks.normalize import normalize_for_check
from app.contracts import BundleOptions, CheckOptions, Finding
from app.events.schema import Event, derived

# ---- 숫자·금액 --------------------------------------------------------------

_NUM = r"\d{1,3}(?:,\d{3})+|\d+"
# 금액 숫자는 '1.5만'처럼 소수도 받는다.
_MNUM = r"(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
# 만 단위 아래 묶음: '5', '5천', '3천5백', '3천 500', '5백'
_SG = rf"{_MNUM}(?:\s*천(?:\s*{_MNUM}\s*백)?(?:\s*{_MNUM})?|\s*백(?:\s*{_MNUM})?)?"
# '280,000원' '20만 원' '5천원' '1만 5천 원' '5천만 원' '1억 5천만 원' '3천5백만 원' '1.5만 원'
_AMOUNT = rf"{_SG}\s*억(?:\s*{_SG}\s*만)?(?:\s*{_SG})?|{_SG}\s*만(?:\s*{_SG})?|{_SG}"
_MONEY = re.compile(rf"(?<![\d,.])({_AMOUNT})\s*원")
_MONEY_TOKEN = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)|([억만천백])")
_SMALL_UNITS = {"천": 1_000, "백": 100}
_BIG_UNITS = {"억": 100_000_000, "만": 10_000}
_PLAIN_NUM = re.compile(rf"^(?:{_NUM})$")
_PEOPLE = re.compile(r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d+)\s*명")
_PEOPLE_CTX = ("참석", "인원", "정원", "대상")
_SYMBOL = re.compile(r"\[(?:이름|전화|메일|차량)\d+\]|\[주민번호\d*\]")
_TOTAL_LABELS = {"합계", "계", "총계", "총합계"}
_MONEY_HEADERS = ("금액", "단가", "합계", "소계", "예산", "(원)")


def _int(s: str) -> int:
    return int(s.replace(",", ""))


def money_value(text: str) -> int:
    """'20만' → 200000, '1만 5천' → 15000, '5천만' → 50000000, '1억 5천만' → 150000000, '5,000' → 5000"""
    total = 0.0
    section = 0.0          # 만·억 앞에 붙을 묶음 (만 단위 아래)
    num: float | None = None
    for digits, unit in _MONEY_TOKEN.findall(text):
        if digits:
            num = float(digits.replace(",", ""))
        elif unit in _SMALL_UNITS:
            section += (1 if num is None else num) * _SMALL_UNITS[unit]
            num = None
        else:
            section += num or 0
            total += (section or 1) * _BIG_UNITS[unit]
            section, num = 0.0, None
    total += section + (num or 0)
    return int(round(total))


_HANGUL_PAREN = re.compile(r"\s*\(\s*(?:일?금)?[^()]*[십백천만억][^()]*\)\s*$")


def _cell_number(cell: str) -> int | None:
    """표 칸이 숫자 하나(쉼표·'원' 허용)면 그 값."""
    c = cell.strip().strip("*_` ").strip()
    if not c:
        return None
    # 한글 병기 칸 '금640,000원(금육십사만원)': 괄호 병기와 앞 '일금·금'을 떼고 읽는다
    c = _HANGUL_PAREN.sub("", c).strip()
    c = re.sub(r"^(?:일금|금)\s*(?=\d)", "", c)
    m = _MONEY.fullmatch(c)
    if m:
        return money_value(m.group(1))
    c = re.sub(r"\s*(원|명|개|부|식|인|회|건|장)$", "", c)
    return _int(c) if _PLAIN_NUM.match(c) else None


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


# ---- Markdown 표 -------------------------------------------------------------

_SEP_CELL = re.compile(r"^\s*:?-{2,}:?\s*$")
_THOUSAND = re.compile(r"단위\s*[:：]?\s*천\s*원|\(\s*천\s*원\s*\)")


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _unit_scale(lines: list[str], start: int) -> int:
    """표 머리나 바로 위(빈 줄 빼고 두 줄)의 '(단위: 천원)'이면 1000."""
    near = [lines[start]]
    j = start - 1
    while j >= 0 and len(near) < 3:
        if lines[j].strip():
            if lines[j].lstrip().startswith("|"):
                break
            near.append(lines[j])
        j -= 1
    return 1000 if any(_THOUSAND.search(x) for x in near) else 1


def _tables(lines: list[str]) -> list[dict]:
    """표마다 머리 칸·자료 행(줄 번호, 칸)을 모은다. 구분선 없는 '|' 덩어리는 표로 보지 않는다.
    start = 머리 줄(0부터), scale = 금액 단위(천원이면 1000)."""
    out: list[dict] = []
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            i += 1
            continue
        block: list[int] = []
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            block.append(i)
            i += 1
        if len(block) < 2:
            continue
        sep = _split_row(lines[block[1]])
        if not all(_SEP_CELL.match(c) for c in sep if c != "") or not any(sep):
            continue
        out.append({
            "header": _split_row(lines[block[0]]),
            "rows": [(n + 1, _split_row(lines[n])) for n in block[2:]],
            "start": block[0],
            "scale": _unit_scale(lines, block[0]),
        })
    return out


def _label(cell: str) -> str:
    return _norm(cell.strip("*_` "))


# ---- 검사 ------------------------------------------------------------------

def _resolve_year(d: DateMatch, event_day: date) -> date:
    """연도 없는 날짜는 행사 연도로 보되, 해를 넘기는 일정(1월 행사의 12월 준비)은 가까운 해로."""
    if d.year is not None:
        return date(d.year, d.month, d.day)
    best: date | None = None
    for y in (event_day.year, event_day.year - 1, event_day.year + 1):
        try:
            cand = date(y, d.month, d.day)
        except ValueError:
            continue
        if best is None or abs((cand - event_day).days) < abs((best - event_day).days):
            best = cand
    return best  # 2월 29일만 없을 수 있으나 find_dates가 이미 걸렀다


def _allowed_dates(event: Event, extra_dates) -> set[date]:
    allowed = {event.start_date, *extra_dates}
    if event.ends_at:
        d = event.start_date
        while d <= event.ends_at.date():  # 여러 날 행사는 기간 전체
            allowed.add(d)
            d += timedelta(days=1)
    return allowed


def _is_header_date(no: int, line: str) -> bool:
    # 문서 머리의 '작성일'·'기안일'은 오늘 날짜라 근거를 따지지 않는다
    return no <= 5 and ("작성" in line or "기안" in line)


def _check_dates(lines, event, extra_dates, col: _Collector, found: set[date]) -> None:
    allowed = _allowed_dates(event, extra_dates)
    for no, line in enumerate(lines, start=1):
        for d in find_dates(line):
            real = _resolve_year(d, event.start_date)
            found.add(real)
            ex = excerpt(line, d.start, d.weekday_end)
            if d.weekday and d.weekday != WEEKDAYS[real.weekday()]:
                col.add(("요일", no, d.start), Finding(
                    level="오류", kind="요일",
                    message=f"{real.year}. {real.month}. {real.day}.은 "
                            f"{WEEKDAYS[real.weekday()]}요일입니다(문서: {d.weekday}).",
                    excerpt=ex, line=no,
                ))
            if real not in allowed and not _is_header_date(no, line):
                col.add(("근거 없는 날짜", no, d.start), Finding(
                    level="주의", kind="근거 없는 날짜",
                    message=f"{real.year}. {real.month}. {real.day}.은 행사 일시나 일정에 없는 날짜입니다.",
                    excerpt=ex, line=no,
                ))


def _budget_values(event: Event) -> set[int]:
    vals: set[int] = {event.budget.total}
    by_category: dict[str, int] = {}
    for item in event.budget.items:
        vals.add(item.unit_price)
        vals.add(item.amount)
        if item.category:
            by_category[item.category] = by_category.get(item.category, 0) + item.amount
    vals.update(by_category.values())   # 비목 소계(docs/stage2-design.md 2-4)
    vals.discard(0)
    return vals


def _check_money(lines, tables, event, col: _Collector, extra_amounts: Iterable[int] = ()) -> None:
    allowed = _budget_values(event) | set(extra_amounts)

    def flag(no: int, pos: int, value: int, line: str, s: int, e: int) -> None:
        if value == 0 or value in allowed:
            return
        col.add(("금액", no, pos), Finding(
            level="주의", kind="금액",
            message=f"{value:,}원은 예산 항목의 단가·금액·합계 어디에도 없습니다.",
            excerpt=excerpt(line, s, e), line=no,
        ))

    seen: set[tuple[int, int]] = set()   # (줄, 값) — 같은 칸을 두 번 걸지 않게
    for no, line in enumerate(lines, start=1):
        for m in _MONEY.finditer(line):
            v = money_value(m.group(1))
            seen.add((no, v))
            flag(no, m.start(), v, line, m.start(), m.end())
    for t in tables:
        cols = [j for j, h in enumerate(t["header"])
                if any(k in _norm(h) for k in _MONEY_HEADERS)]
        scale = t.get("scale", 1)
        for no, cells in t["rows"]:
            line = lines[no - 1]
            for j in cols:
                if j >= len(cells):
                    continue
                v = _cell_number(cells[j])
                if v is not None:
                    v *= scale     # '(단위: 천원)' 표는 원으로 바꿔 대조
                if v is None or (no, v) in seen:
                    continue
                seen.add((no, v))
                pos = line.find(cells[j]) if cells[j] else 0
                flag(no, pos, v, line, pos, pos + len(cells[j]))


def _check_table_sums(lines, tables, col: _Collector) -> None:
    for t in tables:
        rows = t["rows"]
        totals = [(no, cells) for no, cells in rows if cells and _label(cells[0]) in _TOTAL_LABELS]
        if not totals:
            continue
        body = [(no, cells) for no, cells in rows
                if cells and _label(cells[0]) not in _TOTAL_LABELS
                and not any("소계" in _label(c) for c in cells[:2])]
        for tno, tcells in totals:
            for j in range(1, len(tcells)):
                want = _cell_number(tcells[j])
                if want is None:
                    continue
                nums = [_cell_number(c[j]) for _, c in body if j < len(c)]
                nums = [n for n in nums if n is not None]
                if not nums or sum(nums) == want:
                    continue
                head = t["header"][j] if j < len(t["header"]) else f"{j + 1}번째 열"
                col.add(("표 합계", tno, j), Finding(
                    level="오류", kind="표 합계",
                    message=f"'{head}' 열의 합계가 {want:,}로 적혀 있으나 나머지 행의 합은 {sum(nums):,}입니다.",
                    excerpt=excerpt(lines[tno - 1]), line=tno,
                ))


def people_allowed(event, extra_people: Iterable[int] = ()) -> set[int]:
    """문서에 나와도 되는 인원: 행사 정원 + 허용 인원(7단계 extra_people — 결과보고·사후형 보도자료의 신청·출석·
    응답 수 등, 질문 14). 비면 인원 대조를 하지 않는다."""
    out = {int(n) for n in extra_people if n is not None}
    if event.audience.capacity is not None:
        out.add(event.audience.capacity)
    return out


def people_message(n: int, event, allowed: set[int], *, approx: str | None = None) -> str:
    """인원 주의 문구. 허용 인원이 정원뿐이면 1~6단계 문구 그대로."""
    cap = event.audience.capacity
    head = f"어림 인원 '{approx}'의 {n}명이" if approx is not None else f"문서의 인원 {n}명이"
    if allowed == ({cap} if cap is not None else set()):
        return f"{head} 행사 정원 {cap}명과 다릅니다."
    known = ", ".join(f"{x}명" for x in sorted(allowed))
    return f"{head} 행사 정원·실제 인원({known}) 어느 것과도 다릅니다."


def _check_people(lines, event, col: _Collector, skip: set[tuple[int, int]] = frozenset(),
                  extra_people: Iterable[int] = ()) -> None:
    """skip: (줄, 위치) — 2단계 '어림 인원' 검사가 이미 본 인원. extra_people: 정원 밖 허용 인원(7단계)."""
    allowed = people_allowed(event, extra_people)
    if not allowed:
        return
    for no, line in enumerate(lines, start=1):
        for m in _PEOPLE.finditer(line):
            if (no, m.start()) in skip:
                continue
            before = line[max(0, m.start() - 10):m.start()]
            at = max((before.rfind(k) for k in _PEOPLE_CTX), default=-1)
            if at < 0:
                continue
            # '참석 대상 50명 중 30명 응답'의 30명처럼 맥락어 뒤에 다른 인원이 끼면 정원 이야기가 아니다.
            if _PEOPLE.search(before, at):
                continue
            n = _int(m.group(1))
            if n not in allowed:
                col.add(("인원", no, m.start()), Finding(
                    level="주의", kind="인원",
                    message=people_message(n, event, allowed),
                    excerpt=excerpt(line, m.start(), m.end()), line=no,
                ))


def _check_symbols(lines, col: _Collector) -> None:
    for no, line in enumerate(lines, start=1):
        for m in _SYMBOL.finditer(line):
            col.add(("남은 기호", no, m.start()), Finding(
                level="오류", kind="남은 기호",
                message=f"자리 기호 {m.group(0)}가 남아 있습니다 — 실제 값으로 바꾸거나 지우세요.",
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


def _number_in(text: str, n: int) -> bool:
    # 쉼표 유무 무관, 더 큰 수의 일부는 제외
    return re.search(rf"(?<![\d,])(?:{n:,}|{n})(?!\d|,\d)", text) is not None


def _check_required(markdown, event, options: CheckOptions, found: set[date], col: _Collector) -> None:
    flat = _norm(markdown)
    dv = derived(event)

    def missing(fact: str, what: str) -> None:
        col.add(("필수 사실 누락", fact), Finding(
            level="오류", kind="필수 사실 누락",
            message=f"문서에 {what}이(가) 없습니다.",
        ))

    for fact in options.required_facts:
        if fact == "title":
            if _norm(event.title) and _norm(event.title) not in flat:
                missing(fact, f"행사명 '{event.title}'")
        elif fact == "date":
            if event.start_date not in found:
                missing(fact, f"행사일 '{dv['date_text']}'")
        elif fact == "time":
            if not re.search(rf"(?<!\d){dv['start_time']}(?!\d)", markdown):
                missing(fact, f"시작 시각 '{dv['start_time']}'")
        elif fact == "venue":
            if _norm(event.venue.name) and _norm(event.venue.name) not in flat:
                missing(fact, f"장소 '{event.venue.name}'")
        elif fact == "capacity":
            cap = event.audience.capacity
            if cap is not None and not re.search(
                rf"(?<![\d,])(?:{cap:,}|{cap})\s*명", markdown
            ):
                missing(fact, f"인원 '{cap}명'")
        elif fact == "organizer":
            dept = event.organizer.department
            if _norm(dept) and _norm(dept) not in flat:
                missing(fact, f"주최 부서 '{dept}'")
        elif fact == "budget_total":
            total = event.budget.total
            written = {money_value(m.group(1)) for m in _MONEY.finditer(markdown)}
            if total and total not in written and not _number_in(markdown, total):
                missing(fact, f"예산 합계 '{total:,}원'")


def check_document(
    markdown: str,
    event: Event,
    options: CheckOptions = CheckOptions(),
    extra_dates: list[date] = (),
    *,
    bundle: BundleOptions | None = None,
    module_id: str | None = None,
    extra_amounts: Iterable[int] = (),
    extra_people: Iterable[int] = (),
) -> list[Finding]:
    """문서의 사실 오류·주의 항목. 필수 사실 누락이 맨 앞, 나머지는 줄 순서.

    앞에 이스케이프 정규화·경계 주석 벗기기를 거친다(줄 번호는 원고와 같다).
    서식 프로필(options.profile)은 늘 적용한다. 기본 프로필은 1단계 동작과 같다.
    bundle(양식 묶음 options)을 넘기면 2단계 규칙(docs/stage2-design.md 6장)도 돈다.
    module_id는 묶음 설정 중 모듈별 값(금액 한글 병기 등)을 고르는 데 쓴다.
    extra_amounts는 문서에 나와도 되는 금액(예: 시상금)을 더한다.
    extra_people은 정원 밖에 문서에 나와도 되는 인원(7단계: 결과보고의 신청·출석·응답 수 — 질문 14)이다.
    """
    markdown = normalize_for_check(markdown)
    extra_people = list(extra_people)
    extra_amounts = list(extra_amounts)   # 1단계 금액 대조와 보도자료 금액 검사가 함께 쓴다
    lines = markdown.splitlines()
    tables = _tables(lines)
    col = _Collector()
    found: set[date] = set()
    stage2 = bundle is not None
    prof = options.profile

    _check_dates(lines, event, list(extra_dates), col, found)
    _check_required(markdown, event, options, found, col)
    if not (stage2 and module_id == "press"):
        # 보도자료는 2단계 '보도자료 금액'(quality.check_press_money)이 금액을 모두 알린다. 1단계 '금액'까지 돌면
        # 같은 구절에 주의가 두 번 나온다
        _check_money(lines, tables, event, col, extra_amounts)
    _check_table_sums(lines, tables, col)
    approx_spans: set[tuple[int, int]] = set()
    if stage2:
        from app.checks import budget, quality
        approx_spans = quality.check_approx_people(lines, event, col, extra_people)
    _check_people(lines, event, col, approx_spans, extra_people)
    _check_symbols(lines, col)
    if stage2:
        budget.check_budget_tables(lines, tables, event, bundle.unit_limits, col)
        quality.check_quality(lines, tables, event, options, bundle, module_id, col, extra_amounts)
    items = col.items
    if options.check_format_rules:
        end_rules = EndRules(after_table=bundle.end_after_table) if stage2 else None
        items = items + check_format(markdown, options.require_end_mark, prof, end_rules)
    return sorted(items, key=lambda f: (f.line is not None, f.line or 0))
