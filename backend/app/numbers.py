"""행정 문서 숫자 반올림(docs/stage7-design.md 1-3 '만족도 반올림', 질문 22).

파이썬 round()는 은행가 반올림(짝수 쪽)이라 응답률 0.8125가 0.812(81.2%)가 된다. 행정 문서 관행은 사사오입이다.
5단계 만족도(_r·score100)와 7단계 결과보고(출석률·응답률·집행률)가 모두 이 함수를 쓴다.

부동소수 이진 표현(2.675 = 2.67499…)에 끌려가지 않도록 **사람이 보는 십진 표기(repr)** 를 기준으로 자른다.
나눗셈·환산이 끼면 부동소수로 계산한 뒤 자르지 말고 십진으로 계산한다(ratio·to_decimal) — (3.01 − 1) ÷ 4 × 100이
부동소수로는 50.24999…라 50.2가 되지만 십진으로는 50.25 → 50.3이다.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def to_decimal(v: float | int | Decimal | None) -> Decimal | None:
    """십진 값. float은 repr(사람이 보는 표기)로, int·Decimal은 그대로. None·NaN·무한대는 None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = v if isinstance(v, Decimal) else Decimal(v) if isinstance(v, int) else Decimal(repr(float(v)))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def round_half_up(v: float | int | Decimal | None, nd: int) -> float | None:
    """사사오입. None·NaN·무한대는 None. nd는 소수 자리 수(0 이상)."""
    d = to_decimal(v)
    if d is None:
        return None
    q = Decimal(1).scaleb(-nd)      # nd=3 → 0.001
    return float(d.quantize(q, rounding=ROUND_HALF_UP))


def ratio(n: int | float | None, d: int | float | None, nd: int = 3) -> float | None:
    """n ÷ d를 십진으로 나눠 사사오입(응답률·출석률·집행률). 분모가 없거나 0이면 None."""
    dn, dd = to_decimal(n), to_decimal(d)
    if dn is None or dd is None or dd == 0:
        return None
    return round_half_up(dn / dd, nd)


__all__ = ["ratio", "round_half_up", "to_decimal"]
