"""종단 확인(2026-11-16 2차) — 보도자료 재작성본이 머리 줄을 빠뜨린 일. 코드가 머리 줄을 되돌린다.

값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from app.pipeline.generate import pin_press_head, pin_recipient

HEAD = "보도자료  가상학과 / 배포일 2026. 12. 3.(목)"
VALUES = {"press_head": HEAD}


def test_missing_head_is_put_back_on_top():
    body = "# 가상학과, 공유회 개최\n## 부제\n\n가상학과는 오는 12월 10일(목) 공유회를 연다.\n"
    out = pin_recipient("press", VALUES, body)
    lines = out.splitlines()
    assert lines[0] == HEAD and lines[1] == "" and lines[2] == "# 가상학과, 공유회 개최"
    assert out.endswith(body)


def test_changed_head_is_restored_in_place():
    body = "보도자료  가상팀 / 배포일 2026. 12. 1.(화)\n\n# 제목\n본문\n"
    out = pin_press_head(VALUES, body)
    assert out.splitlines()[0] == HEAD
    assert out.splitlines()[1:] == body.splitlines()[1:]


def test_head_line_after_title_is_not_touched_and_head_added():
    """제목 뒤 본문의 '보도자료' 낱말은 머리 줄이 아니다."""
    body = "# 제목\n보도자료 배포는 대외홍보팀이 한다.\n"
    out = pin_press_head(VALUES, body)
    assert out.splitlines()[0] == HEAD and "보도자료 배포는 대외홍보팀이 한다." in out


def test_no_head_value_leaves_body():
    body = "# 제목\n본문\n"
    assert pin_press_head({}, body) == body
    assert pin_recipient("press", {"recipient": "x"}, body) == body
