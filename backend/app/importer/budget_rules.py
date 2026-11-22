"""예산: 코드 규칙 먼저(docs/event-import-design.md 3-3). 파일별 MD를 받아 AI를 부르기 전에 돈다.

1. 머리행에 {항목·품목·내역·세목·비목} 중 하나와 {금액·단가·산출·소요액·예산} 중 하나가 있는 MD 표만 본다.
2. 첫 칸·항목 칸이 합계·총계·소계·계인 행은 건너뛰고 그 금액을 자료 합계 후보로 둔다(합계·총계 우선).
3. 산출근거 `5,000원 × 40명 × 2회` → 단가 5000, 수량 80(곱), 단위 '명', basis '40명 × 2회'. 단가·수량 칸이 있으면 그것.
4. 금액만 있으면 단가 = 금액, 수량 1.  5. 금액 칸 ≠ 단가×수량이면 행 경고(수식 칸 `=B2*C2`는 비교하지 않음).
6. 비목 칸 → category.  7. `재원: …` 줄 → 재원(method rule).  8. 여러 파일의 같은 행(이름·금액)은 하나로.
9. 합계 대조 ImportBudgetCheck.  10. pipeline/budget.tidy()는 쓰지 않는다(가져온 값은 실제 값이라 0원으로 만들지 않는다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.contracts import ImportBudgetCheck, ImportBudgetRow, ImportBudgetSource

NAME_HEADS = ("항목", "품목", "내역", "세목", "산출내역")
CATEGORY_HEADS = ("비목",)
MONEY_HEADS = ("금액", "단가", "산출", "소요액", "예산")
TOTAL_WORDS = ("합계", "총계", "소계", "계")
_TOTAL_STRONG = ("합계", "총계")

_MUL = r"[×xX*✕]"
_CHAIN_HEAD = re.compile(rf"(\d[\d,]*)\s*원?\s*{_MUL}\s*(\d[\d,]*)\s*([가-힣A-Za-z]*)")
_CHAIN_MORE = re.compile(rf"\s*{_MUL}\s*(\d[\d,]*)\s*([가-힣A-Za-z]*)")
_NUM = re.compile(r"-?\d[\d,]*")
_SOURCE_LINE = re.compile(r"재\s*원\s*[:：]\s*(.+)")


@dataclass
class BudgetFound:
    rows: list[ImportBudgetRow] = field(default_factory=list)
    source: ImportBudgetSource | None = None
    check: ImportBudgetCheck | None = None


def won(n: int) -> str:
    return f"{n:,}원"


def to_int(cell: str) -> int | None:
    s = (cell or "").replace(" ", "")
    if not s or s.startswith("="):
        return None
    m = _NUM.search(s.replace("₩", ""))
    if not m:
        return None
    try:
        v = int(m.group(0).replace(",", ""))
    except ValueError:
        return None
    return v if v >= 0 else None


def _num_unit(cell: str) -> tuple[int | None, str]:
    m = re.search(r"(\d[\d,]*)\s*([가-힣A-Za-z]*)", cell or "")
    if not m:
        return None, ""
    return int(m.group(1).replace(",", "")), m.group(2)


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip().replace("**", "") for c in s.split("|")]


def md_tables(md: str) -> list[tuple[list[str], list[list[str]]]]:
    """MD 표 (머리행, 몸 행들). 구분 줄(|---|)이 있는 것만."""
    lines = md.splitlines()
    out = []
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            head = split_row(lines[i])
            body = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                body.append(split_row(lines[j]))
                j += 1
            out.append((head, body))
            i = j
        else:
            i += 1
    return out


def _col(head: list[str], words: tuple[str, ...], exclude: set[int] = frozenset()) -> int | None:
    for w in words:
        for i, h in enumerate(head):
            if i not in exclude and w in h.replace(" ", ""):
                return i
    return None


def parse_basis(text: str) -> tuple[int, int, str, str] | None:
    """'5,000원 × 40명 × 2회' → (5000, 80, '명', '40명 × 2회'). 못 읽으면 None."""
    m = _CHAIN_HEAD.search(text or "")
    if not m:
        return None
    price = int(m.group(1).replace(",", ""))
    qty = int(m.group(2).replace(",", ""))
    unit = m.group(3)
    parts = [f"{m.group(2)}{m.group(3)}"]
    pos = m.end()
    while True:
        m2 = _CHAIN_MORE.match(text, pos)
        if not m2:
            break
        qty *= int(m2.group(1).replace(",", ""))
        parts.append(f"{m2.group(1)}{m2.group(2)}")
        pos = m2.end()
    basis = " × ".join(parts) if len(parts) > 1 else (text[:m.start()] + " " + text[pos:]).strip(" ,()")
    return price, qty, unit, basis


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("<br>", " ")).strip()


def _table_rows(sid: str, head: list[str], body: list[list[str]]) -> tuple[list[ImportBudgetRow], int | None, bool]:
    """(행, 자료 합계, 이 표가 예산표인가)."""
    cat_i = _col(head, CATEGORY_HEADS)
    name_i = _col(head, NAME_HEADS, {cat_i} if cat_i is not None else set())
    if name_i is None:
        name_i = cat_i
    money_any = _col(head, MONEY_HEADS)
    if name_i is None or money_any is None:
        return [], None, False
    used = {i for i in (name_i, cat_i) if i is not None}
    price_i = _col(head, ("단가",), used)
    qty_i = _col(head, ("수량", "인원", "횟수"), used)
    unit_i = _col(head, ("단위",), used)
    basis_i = _col(head, ("산출근거", "산출 근거", "산출", "근거", "내역"), used | {i for i in (price_i, qty_i) if i is not None})
    amount_i = _col(head, ("금액", "소요액", "예산액", "예산", "합계"), used | {i for i in (price_i, qty_i, basis_i) if i is not None})
    note_i = _col(head, ("비고",), used)
    rows: list[ImportBudgetRow] = []
    strong: int | None = None
    weak: int | None = None

    def cell(r: list[str], i: int | None) -> str:
        return r[i] if i is not None and i < len(r) else ""

    for r in body:
        first = cell(r, 0).replace(" ", "")
        name = _clean(cell(r, name_i))
        key = name.replace(" ", "")
        if first in TOTAL_WORDS or key in TOTAL_WORDS:
            amt = to_int(cell(r, amount_i)) if amount_i is not None else None
            if amt is None:
                amt = next((to_int(c) for c in reversed(r) if to_int(c) is not None), None)
            if amt is not None:
                if first in _TOTAL_STRONG or key in _TOTAL_STRONG:
                    strong = amt if strong is None else strong
                elif weak is None:
                    weak = amt
            continue
        if not name:
            continue
        amount_cell = cell(r, amount_i)
        formula = amount_cell.replace(" ", "").startswith("=")
        amount = to_int(amount_cell)
        price = qty = None
        unit = _clean(cell(r, unit_i))
        basis = ""
        if price_i is not None:
            price = to_int(cell(r, price_i))
        if qty_i is not None:
            qty, u = _num_unit(cell(r, qty_i))
            unit = unit or u
        parsed = parse_basis(cell(r, basis_i)) if basis_i is not None else None
        if parsed is not None:
            p_price, p_qty, p_unit, basis = parsed
            price = price if price is not None else p_price
            qty = qty if qty is not None else p_qty
            unit = unit or p_unit
        elif basis_i is not None:
            basis = _clean(cell(r, basis_i))
            if to_int(basis) is not None and amount is None and price is None:
                amount = to_int(basis)
                basis = ""
        warnings: list[str] = []
        if price is None and qty is None:
            if amount is None:
                continue
            price, qty = amount, 1
        elif price is None:
            price = (amount // qty) if (amount is not None and qty) else 0
            if not price:
                warnings.append("단가를 확인하세요")
        elif qty is None:
            qty = 1
        computed = price * qty
        if amount is not None and not formula and amount != computed:
            warnings.append(f"자료 금액 {won(amount)}과 계산 {won(computed)}이 다릅니다")
        rows.append(ImportBudgetRow(
            category=_clean(cell(r, cat_i)) if cat_i is not None and cat_i != name_i else "",
            name=name[:80], unit_price=price, quantity=qty, unit=unit[:10], basis=basis[:120],
            note=_clean(cell(r, note_i))[:120], source_id=sid,
            evidence=_clean(" | ".join(c for c in r if c))[:160], confidence="high", method="rule",
            source_amount=amount, warnings=warnings))
    return rows, strong if strong is not None else weak, True


def extract(docs: list[tuple[str, str]]) -> BudgetFound:
    """docs: (자료 번호, 읽은 글) — 자료 순서대로."""
    out = BudgetFound()
    seen: set[tuple[str, int]] = set()
    totals: list[int] = []
    for sid, md in docs:
        for head, body in md_tables(md):
            rows, total, is_budget = _table_rows(sid, head, body)
            if not is_budget:
                continue
            fresh = []
            for row in rows:
                k = (row.name.replace(" ", ""), row.unit_price * row.quantity)
                if k in seen:
                    continue
                seen.add(k)
                fresh.append(row)
            if fresh and total is not None:
                totals.append(total)
            out.rows.extend(fresh)
        if out.source is None:
            for line in md.splitlines():
                m = _SOURCE_LINE.search(line.replace("|", " ").replace("*", ""))
                if m:
                    value = _clean(m.group(1))[:80]
                    if value:
                        out.source = ImportBudgetSource(value=value, source_id=sid, evidence=_clean(line)[:160],
                                                        confidence="high", method="rule")
                        break
    if out.rows:
        computed = sum(r.unit_price * r.quantity for r in out.rows)
        src = sum(totals) if totals else None
        if src is None:
            out.check = ImportBudgetCheck(source_total=None, computed_total=computed, ok=True, message="")
        elif src == computed:
            out.check = ImportBudgetCheck(source_total=src, computed_total=computed, ok=True,
                                          message=f"자료 합계 {won(src)}과 계산 합계가 같습니다")
        else:
            out.check = ImportBudgetCheck(source_total=src, computed_total=computed, ok=False,
                                          message=f"자료 합계 {won(src)}과 계산 합계 {won(computed)}이 다릅니다")
    return out
