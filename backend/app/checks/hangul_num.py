"""한글 수사 파서 — 금액 한글 병기('금이십팔만원정')를 숫자로 읽는다(docs/stage2-design.md 6-2).

'이십팔만', '일백이십삼만사천원', '금 삼천오백만 원정', '십만'(일 생략), '백오십'처럼 쓴다.
'28만'처럼 아라비아 숫자가 섞인 것은 facts.money_value가 읽으므로 여기서는 한글만 받는다.
"""
from __future__ import annotations

import re

DIGITS = {"영": 0, "공": 0, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5,
          "육": 6, "륙": 6, "칠": 7, "팔": 8, "구": 9}
SMALL = {"십": 10, "백": 100, "천": 1000}
BIG = {"만": 10**4, "억": 10**8, "조": 10**12}

HANGUL_NUM_CHARS = "".join(DIGITS) + "".join(SMALL) + "".join(BIG)

# 병기 괄호: '(금이십팔만원)', '(금 이십팔만 원정)', '(일금 이십팔만원정)', '(이십팔만원)'
HANGUL_AMOUNT = re.compile(
    rf"\(\s*(?:일?금\s*)?([{HANGUL_NUM_CHARS}][{HANGUL_NUM_CHARS}\s]*?)\s*원?\s*정?\s*\)"
)


def parse_hangul_number(text: str) -> int | None:
    """한글 수사를 정수로. 읽을 수 없으면 None.

    >>> parse_hangul_number("이십팔만")
    280000
    """
    s = re.sub(r"\s+", "", text)
    s = s.removeprefix("일금").removeprefix("금")
    s = s.removesuffix("정").removesuffix("원")
    if not s or any(ch not in HANGUL_NUM_CHARS for ch in s):
        return None
    total = 0       # 만·억·조 단위까지 확정된 값
    section = 0     # 만 단위 아래 묶음
    digit: int | None = None
    last_big = None
    for ch in s:
        if ch in DIGITS:
            if digit is not None:      # '이삼'처럼 숫자가 연달아 오면 읽지 않는다
                return None
            digit = DIGITS[ch]
        elif ch in SMALL:
            section += (1 if digit is None else digit) * SMALL[ch]
            digit = None
        else:
            unit = BIG[ch]
            if last_big is not None and unit >= last_big:   # '만…만', '만…억' 순서 오류
                return None
            group = section + (digit or 0)
            total += (group or 1) * unit
            section, digit, last_big = 0, None, unit
    return total + section + (digit or 0)
