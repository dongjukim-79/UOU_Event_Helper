"""5단계 첫 작업: CSV·XLSX 수식 주입 무력화(docs/stage5-design.md 질문 31, 보안 규칙 R18).

3단계 `notice/service._cell`은 `= + - @ \\t \\r`만 막아 `\\n=1`·` =1+1`·`＝1+1`·`＋1`이 그대로 통과했다
(_local/research/stage5/security.md 9장 실측). 공용 함수 `app.textsafe.neutralize_formula`로 옮겨 막는다.
"""
from __future__ import annotations

import csv
import io

import pytest

from app import textsafe
from app.notice import service


# 고치기 전에 통과하던 4종(R18 시험 열) + 그 밖의 빈틈
LEAKS = [
    "\n=1",
    " =1+1",
    "＝1+1",
    "＋1",
    "－1",
    "＠SUM(A1)",
    "\r\n=HYPERLINK(\"http://example.com\")",
    "  \t=1",
    "　=1",          # 전각 공백 뒤 =
    " +1",          # 줄바꿈 없는 공백 뒤 +
    "\n\n@x",
    "\v=1",              # 세로 탭
    "\f=1",              # 폼 피드
]

ALREADY = ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1"]

SAFE = ["", "가상01", " 가상01", "　가상기관2", "010-0000-0001", "가상기관1 사무국", "a=b", "1+1", "가상01 - 담당", "제목: 안내\n- 일시: 11월"]


@pytest.mark.parametrize("v", LEAKS + ALREADY)
def test_neutralize_prefixes_quote(v):
    out = textsafe.neutralize_formula(v)
    assert out == "'" + v
    assert textsafe.is_formula_like(v)


@pytest.mark.parametrize("v", SAFE)
def test_safe_values_unchanged(v):
    assert textsafe.neutralize_formula(v) == v
    assert not textsafe.is_formula_like(v)


def test_none_and_non_str():
    assert textsafe.neutralize_formula(None) == ""
    assert textsafe.neutralize_formula(12) == "12"


def test_already_prefixed_not_doubled_but_kept():
    # 웹 앱이 붙인 '는 떼지 않는다(6-5). 다시 붙이지도 않는다 — '로 시작하면 수식이 아니다
    assert textsafe.neutralize_formula("'=1+1") == "'=1+1"


@pytest.mark.parametrize("v", LEAKS + ALREADY)
def test_notice_cell_uses_shared_rule(v):
    """3단계 안내 CSV의 칸 함수가 공용 규칙을 쓴다(회귀)."""
    assert service._cell(v) == "'" + v


def test_notice_cell_keeps_phone_and_text():
    assert service._cell("010-0000-0001") == "010-0000-0001"
    assert service._cell("") == ""


def test_csv_round_trip_has_no_formula_cell():
    """csv 모듈로 쓰고 다시 읽어도 어떤 칸도 수식 첫 글자로 시작하지 않는다."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([textsafe.neutralize_formula(v) for v in LEAKS + ALREADY])
    row = next(csv.reader(io.StringIO(buf.getvalue())))
    for cell in row:
        assert cell.startswith("'")


def test_xlsx_text_cell_forces_string(tmp_path):
    from openpyxl import Workbook, load_workbook

    wb = Workbook()
    ws = wb.active
    for i, v in enumerate(LEAKS + ALREADY + SAFE, start=1):
        textsafe.set_text_cell(ws.cell(row=i, column=1), v)
    p = tmp_path / "t.xlsx"
    wb.save(p)
    ws2 = load_workbook(p, data_only=False).active
    for i, v in enumerate(LEAKS + ALREADY + SAFE, start=1):
        c = ws2.cell(row=i, column=1)
        assert c.data_type != "f"
        got = c.value or ""
        assert not str(got).startswith("=")
        if v in SAFE:
            assert got == v
