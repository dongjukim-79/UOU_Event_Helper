"""골든 파일(8장) — 문서 6종 × 예시 행사 2건(공유회·경진대회)의 대본 응답 → 최종 Markdown을 tests/golden/과 비교.

값은 모두 지어낸 것이다. 골든을 다시 만들 때(지침·블록·검사 규칙을 일부러 바꾼 뒤):
    UPDATE_GOLDEN=1 .venv/bin/python -m pytest -q tests/test_pipeline_golden.py
바뀐 골든 파일은 사람이 diff로 확인한 뒤 남긴다.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import CONTEST, SHARING

GOLDEN = Path(__file__).parent / "golden"
EVENTS = {"sharing": SHARING, "contest": CONTEST}
SIX = ("budget_table", "plan", "coop_letter", "venue", "scenario", "press")


def _compare(name: str, got: str) -> None:
    path = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.mkdir(exist_ok=True)
        path.write_text(got, encoding="utf-8")
        return
    assert path.is_file(), f"골든 파일이 없습니다: {path} (UPDATE_GOLDEN=1로 만드세요)"
    want = path.read_text(encoding="utf-8")
    assert got == want, f"{name}이(가) 골든 파일과 다릅니다"


@pytest.mark.parametrize("key", list(EVENTS))
async def test_golden_six_documents(env, key):
    eid = await env.create_event(EVENTS[key])
    for mid in SIX:
        await env.run(eid, mid)
        doc = await env.doc(eid, mid)
        assert not [f for f in doc["findings"] if f["level"] == "오류"], (mid, doc["findings"])
        _compare(f"{key}_{mid}.md", doc["markdown"])
    ab = await env.doc(eid, "plan", "approval_body")
    assert not [f for f in ab["findings"] if f["level"] == "오류"], ab["findings"]
    _compare(f"{key}_plan.approval_body.md", ab["markdown"])
