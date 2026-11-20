"""표 파일(CSV·XLSX) 수식 주입 막기 — 모든 내보내기 지점이 쓰는 공용 함수.

docs/stage5-design.md 질문 31·보안 규칙 R18. 3단계 `notice/service._cell`은 `= + - @ \\t \\r`만 막아
`\\n=1`·` =1+1`(앞 공백)·`＝1+1`·`＋1`(전각)이 그대로 통과했다(_local/research/stage5/security.md 9장 실측).
5단계부터 학외 사람이 쓴 값이 명단을 거쳐 CSV로 흘러가므로 여기서 한 규칙으로 막는다.

규칙: 값이 탭·CR·LF로 시작하거나, 앞 공백류(공백·탭·줄바꿈·세로 탭·폼 피드·전각 공백·줄바꿈 없는 공백 등)를
걷어 낸 첫 글자가 `= + - @` 또는 전각 `＝ ＋ － ＠`이면 앞에 작은따옴표(')를 붙인다.
이미 '로 시작하는 값은 수식이 아니므로 그대로 둔다(웹 앱이 붙인 '를 떼지 않는다, 6-5).
"""
from __future__ import annotations

FORMULA_HEADS = frozenset("=+-@＝＋－＠")
CONTROL_HEADS = frozenset("\t\r\n")


def is_formula_like(value: object) -> bool:
    """표 프로그램이 수식(또는 수식 앞머리)으로 읽을 수 있는 값인가."""
    v = "" if value is None else str(value)
    if not v or v.startswith("'"):
        return False
    if v[0] in CONTROL_HEADS:
        # 탭·CR·LF로 시작하는 값은 그 자체로 막는다(OWASP CSV Injection, 3단계가 \t·\r을 막던 것과 같은 결)
        return True
    s = v.lstrip()
    return bool(s) and s[0] in FORMULA_HEADS


def neutralize_formula(value: object) -> str:
    """CSV·XLSX 칸 값. 수식처럼 읽힐 수 있으면 앞에 작은따옴표를 붙인다. None은 빈 문자열."""
    v = "" if value is None else str(value)
    return "'" + v if is_formula_like(v) else v


def set_text_cell(cell, value: object) -> None:
    """openpyxl 칸에 문자열로 넣는다(수식 무력화 + 문자열 형식 강제 + XML 금지 제어 문자 제거)."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    v = ILLEGAL_CHARACTERS_RE.sub("", neutralize_formula(value))
    cell.value = v
    cell.data_type = "s"
