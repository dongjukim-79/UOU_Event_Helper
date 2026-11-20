"""금액 표기 — 숫자 표기와 한글 병기.

한글 병기 꼴은 「행정업무의 운영 및 혁신에 관한 규정 시행규칙」 제2조②의 예
'금113,560원(금일십일만삼천오백육십원)'을 따른다(학교 규정에는 없음, 양식 묶음 money_hangul로 켜고 끔).
자릿수 앞의 1도 '일'로 쓴다(일십·일백·일천·일만).
"""
from __future__ import annotations

_DIGITS = "영일이삼사오육칠팔구"
_SMALL = ("", "십", "백", "천")
_BIG = ("", "만", "억", "조", "경")


def hangul_number(n: int) -> str:
    """113560 → '일십일만삼천오백육십', 0 → '영'."""
    if n < 0:
        raise ValueError("음수 금액은 한글로 쓰지 않습니다")
    if n == 0:
        return "영"
    out: list[str] = []
    group = 0
    while n > 0:
        n, chunk = divmod(n, 10_000)
        if chunk:
            if group >= len(_BIG):
                raise ValueError("금액이 너무 큽니다")
            s = ""
            for pos in range(3, -1, -1):
                d = chunk // (10 ** pos) % 10
                if d:
                    s += _DIGITS[d] + _SMALL[pos]
            out.append(s + _BIG[group])
        group += 1
    return "".join(reversed(out))


def won(n: int) -> str:
    """1234000 → '1,234,000원'"""
    return f"{n:,}원"


def money_text(n: int, hangul: bool = False) -> str:
    """본문 금액. hangul이면 '금113,560원(금일십일만삼천오백육십원)', 아니면 '113,560원'."""
    if not hangul:
        return won(n)
    return f"금{n:,}원(금{hangul_number(n)}원)"


def money_hangul_on(options_money_hangul: dict[str, bool], module_id: str, in_table: bool) -> bool:
    """양식 묶음 money_hangul 설정에서 이 자리에 한글 병기를 켤지. 표 안은 'in_tables'를 따른다."""
    if in_table:
        return bool(options_money_hangul.get("in_tables", False))
    return bool(options_money_hangul.get(module_id, False))


def times_text(unit_price: int, quantity: int, unit: str = "") -> str:
    """산출근거 곱셈 표기(문서용 ×). '5,000원 × 40명'. 회계 시스템용 '*' 표기는 쓰지 않는다."""
    return f"{unit_price:,}원 × {quantity:,}{unit}"
