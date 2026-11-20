"""장소 기한 주의(venue_deadline_notice)의 대상 문서 회귀 시험.

서버(stale.VENUE_NOTICE_MODULES = 장소 확보만)와 화면(DocPage가 협조 공문에서도 띄우려 함)이 어긋났던 것을
고쳤다. 서버가 단일 원본이고, 화면은 모듈을 따로 거르지 않고 서버가 준 notice만 그린다.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from app.docs import stale as doc_stale

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING

DOC_PAGE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "pages" / "DocPage.tsx"


def test_notice_modules_is_venue_only():
    assert doc_stale.VENUE_NOTICE_MODULES == {"venue"}
    assert "coop_letter" not in doc_stale.VENUE_NOTICE_MODULES


async def test_coop_letter_has_no_notice_even_near_deadline(env):  # noqa: F811
    """기한 당일이어도 협조 공문 화면에는 notice가 없고, 장소 확보 화면에만 있다."""
    eid = await env.create_event(SHARING)
    real = doc_stale.VENUE_DEADLINE
    seen: list[date] = []

    def spy(event, folder):
        d = real(event, folder)
        seen.append(d)
        return d

    doc_stale.VENUE_DEADLINE = spy
    try:
        await env.doc(eid, "venue")
        assert seen and seen[0] is not None
        env.app.state.today = lambda: seen[0]
        assert (await env.doc(eid, "venue"))["venue_deadline_notice"] is not None
        assert (await env.doc(eid, "coop_letter"))["venue_deadline_notice"] is None
    finally:
        doc_stale.VENUE_DEADLINE = real


def test_doc_page_does_not_gate_notice_by_module():
    """화면이 다시 모듈 목록을 갖지 않게 — notice 표시는 서버 값만 따른다."""
    src = DOC_PAGE.read_text(encoding="utf-8")
    m = re.search(r"const venueNotice = (.+)", src)
    assert m, "DocPage.tsx에서 venueNotice 정의를 찾지 못함"
    expr = m.group(1)
    assert "module" not in expr and "coop_letter" not in expr
    assert "venueDeadlineText(doc)" in expr
