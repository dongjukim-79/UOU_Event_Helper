"""예산 표 검사(docs/stage2-design.md 6-2) — 행 계산·소계·단가 한도.

- 행마다 단가×수량=금액, 산출근거 문자열('5,000원 × 40명')의 계산값=금액: 오류 '예산 계산'
- 소계 행=그 위 묶음(직전 소계 뒤) 항목 합: 오류 '예산 계산'
- 표 머리나 바로 위 줄의 '(단위: 천원)'은 facts._tables가 읽어 scale로 넘긴다
- 단가가 묶음 options.unit_limits의 1인당 상한을 넘음: 주의 '단가 한도'

합계 행=항목 합(소계 행 제외)은 1단계 '표 합계' 검사가 본다. 소계가 맞으면 합계=소계 합과 같다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from app.checks.facts import _AMOUNT, _TOTAL_LABELS, _cell_number, _label, _norm, money_value
from app.checks.format_rules import _Collector, excerpt
from app.contracts import Finding
from app.events.schema import BudgetItem, Event

# 곱셈 기호: ×, *, ✕, 그리고 숫자·공백 사이의 x/X
_OP = r"\s*(?:[×*✕]|(?<=[\d\s가-힣])[xX](?=[\s\d]))\s*"
_FACTOR = rf"(?:{_AMOUNT})\s*[가-힣]{{0,3}}"
_CHAIN = re.compile(rf"(?<![\d,.]){_FACTOR}(?:{_OP}{_FACTOR})+")
_OP_SPLIT = re.compile(_OP)
_FACTOR_NUM = re.compile(_AMOUNT)

_NAME_HEADS = ("항목", "품목", "세목", "내용", "구분")
_CATEGORY_HEADS = ("비목",)


def _chain(text: str) -> tuple[int, list[int], tuple[int, int], int | None] | None:
    """첫 곱셈식 → (곱, [인수…], (시작, 끝), '원'이 붙은 첫 인수 번호 또는 None)."""
    m = _CHAIN.search(text)
    if not m:
        return None
    factors: list[int] = []
    won: int | None = None
    for k, piece in enumerate(_OP_SPLIT.split(m.group(0))):
        n = _FACTOR_NUM.search(piece)
        if not n:
            return None
        factors.append(money_value(n.group(0)))
        if won is None and piece[n.end():].lstrip().startswith("원"):
            won = k
    if len(factors) < 2:
        return None
    prod = 1
    for f in factors:
        prod *= f
    return prod, factors, m.span(), won


def calc_expression(text: str) -> tuple[int, list[int], tuple[int, int]] | None:
    """문자열 안의 첫 곱셈식 '5,000원 × 40명 × 2회' → (곱, [인수…], (시작, 끝)). 없으면 None."""
    c = _chain(text)
    return c[:3] if c else None


_PLUS = re.compile(r"\s*\+\s*")
_WON_ONLY = re.compile(rf"^\s*({_AMOUNT})\s*원\s*[가-힣]{{0,3}}\s*$")


def basis_value(text: str) -> tuple[int, int | None] | None:
    """산출근거 칸의 계산값과 단가 → (계산값, 첫 '원' 인수). 대조할 수 없으면 None.

    - 곱셈식에 '원' 금액 인수가 하나도 없으면 대조하지 않는다('40명 × 1회', '3 x 1m').
    - '5,000원 × 40명 + 2,000원 × 40부'처럼 '+'로 이으면 각 항을 더한다. 항 하나라도
      곱셈식이나 'N원'으로 읽을 수 없으면 대조하지 않는다.
    """
    if "+" not in text:
        c = _chain(text)
        if not c or c[3] is None:
            return None
        return c[0], c[1][c[3]]
    total, price, any_won = 0, None, False
    for piece in _PLUS.split(text.strip()):
        c = _chain(piece)
        if c:
            rest = (piece[:c[2][0]] + piece[c[2][1]:]).strip(" =,.")
            if rest and re.search(r"\d", rest):
                return None
            total += c[0]
            if c[3] is not None:
                any_won = True
                price = price if price is not None else c[1][c[3]]
            continue
        m = _WON_ONLY.match(piece)
        if not m:
            return None
        total += money_value(m.group(1))
        any_won = True
    return (total, price) if any_won else None


def _col(header: list[str], keys: Iterable[str]) -> int | None:
    for j, h in enumerate(header):
        if any(k in _norm(h) for k in keys):
            return j
    return None


def is_subtotal(cells: list[str]) -> bool:
    return any("소계" in _label(c) for c in cells[:2])


def is_total(cells: list[str]) -> bool:
    return any(_label(c) in _TOTAL_LABELS for c in cells[:2])


def _cell(cells: list[str], j: int | None) -> str:
    return cells[j] if j is not None and j < len(cells) else ""


def _limit_for(name: str, category: str, limits: dict[str, int]) -> tuple[str, int] | None:
    """한도 찾기: 항목명·비목이 같으면 먼저, 없으면 한쪽이 다른 쪽을 품을 때(두 글자 이상)."""
    nn, cn = _norm(name), _norm(category)
    norm_limits = [(k, _norm(k), v) for k, v in limits.items() if v and v > 0]
    for k, kn, v in norm_limits:
        if kn and kn in (nn, cn):
            return k, v
    for k, kn, v in norm_limits:
        if len(kn) < 2:
            continue
        for x in (nn, cn):
            if len(x) >= 2 and (kn in x or x in kn):
                return k, v
    return None


def unit_limit_violations(items: list[BudgetItem], unit_limits: dict[str, int]) -> list[tuple[int, str, int]]:
    """기본정보 화면용: 한도를 넘는 예산 항목 (항목 번호, 한도 키, 한도)."""
    out: list[tuple[int, str, int]] = []
    for i, it in enumerate(items):
        hit = _limit_for(it.name, it.category, unit_limits)
        if hit and it.unit_price > hit[1]:
            out.append((i, hit[0], hit[1]))
    return out


def _basis_cols(header, unit, qty, money_cols, name_col, cat_col) -> list[int]:
    """곱셈식을 찾을 열: 머리에 '산출'·'근거'·'내역'이 든 열. 없으면 단가·수량 열이 없는 표의
    설명 열(금액·항목명·비목·연번·수량 열이 아닌 열)."""
    named = [j for j, h in enumerate(header) if any(k in _norm(h) for k in ("산출", "근거", "내역"))]
    if named or unit is not None or qty is not None:
        return named
    skip = set(money_cols) | {name_col, cat_col}
    return [j for j, h in enumerate(header)
            if j not in skip and not any(k in _norm(h) for k in ("연번", "번호", "수량", "인원"))]


def check_budget_tables(
    lines: list[str], tables: list[dict], event: Event, unit_limits: dict[str, int], col: _Collector
) -> None:
    item_category = {_norm(i.name): i.category for i in event.budget.items}
    for t in tables:
        header = t["header"]
        amt = _col(header, ("금액",))
        if amt is None:
            continue
        scale = t.get("scale", 1)
        unit = _col(header, ("단가",))
        qty = _col(header, ("수량",))
        name_col = _col(header, _NAME_HEADS)
        cat_col = _col(header, _CATEGORY_HEADS)
        money_cols = {j for j, h in enumerate(header)
                      if any(k in _norm(h) for k in ("금액", "단가", "합계", "소계", "예산"))}
        basis_cols = _basis_cols(header, unit, qty, money_cols, name_col, cat_col)
        group: list[int] = []          # 직전 소계 뒤 항목들의 금액
        for no, cells in t["rows"]:
            line = lines[no - 1]
            if is_total(cells):
                group = []
                continue
            a = _cell_number(_cell(cells, amt))
            if is_subtotal(cells):
                if a is not None and group and sum(group) != a:
                    col.add(("예산 계산", no, "소계"), Finding(
                        level="오류", kind="예산 계산",
                        message=f"소계가 {a:,}로 적혀 있으나 위 항목 금액의 합은 {sum(group):,}입니다.",
                        excerpt=excerpt(line), line=no,
                    ))
                group = []
                continue
            if a is None:
                continue
            group.append(a)
            # 단가 × 수량 = 금액
            u = _cell_number(_cell(cells, unit))
            q = _cell_number(_cell(cells, qty))
            if u is not None and q is not None and u * q != a and u * q != a * scale:
                col.add(("예산 계산", no, "단가"), Finding(
                    level="오류", kind="예산 계산",
                    message=f"단가 {u:,} × 수량 {q:,} = {u * q:,}인데 금액은 {a:,}로 적혀 있습니다.",
                    excerpt=excerpt(line), line=no,
                ))
            # 산출근거 칸의 계산값 = 금액 (산출근거 열에서만 찾는다)
            basis = None
            for j in basis_cols:
                basis = basis_value(_cell(cells, j))
                if basis:
                    break
            if basis and basis[0] not in (a, a * scale):
                col.add(("예산 계산", no, "산출근거"), Finding(
                    level="오류", kind="예산 계산",
                    message=f"산출근거의 계산값 {basis[0]:,}원이 금액 {a * scale:,}원과 다릅니다.",
                    excerpt=excerpt(line), line=no,
                ))
            # 단가 한도(1인당 상한)
            if unit_limits:
                name = _label(_cell(cells, name_col)) if name_col is not None else ""
                cat = _label(_cell(cells, cat_col)) if cat_col is not None else item_category.get(name, "")
                price = u * scale if u is not None else (basis[1] if basis else None)
                hit = _limit_for(name, cat, unit_limits) if name or cat else None
                if hit and price is not None and price > hit[1]:
                    col.add(("단가 한도", no, 0), Finding(
                        level="주의", kind="단가 한도",
                        message=f"'{name or cat}' 단가 {price:,}원이 1인당 한도 {hit[1]:,}원('{hit[0]}')을 넘습니다.",
                        excerpt=excerpt(line), line=no,
                    ))
