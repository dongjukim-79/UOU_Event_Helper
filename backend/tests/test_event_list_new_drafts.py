"""행사 목록의 '새 초안 있음' 표시(GET /api/events EventSummary.new_drafts).

클로드 데스크톱 연결(MCP)이 현재본이 있는 문서에 초안을 보내면 현재본은 그대로 두고 새 초안으로만 남는다
(test_external_drafts). 그 초안을 사용자가 행사 목록에서도 찾을 수 있게 문서 이름을 싣는다.
값은 모두 지어낸 것이다. 실제 설정·행사 폴더·AI는 쓰지 않는다(pipeline_fixtures.env).
"""
from __future__ import annotations

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING

from test_external_drafts import _brief, _markdown_from_brief, _submit_and_wait


async def _row(env, eid: str) -> dict:
    r = await env.client.get("/api/events")
    assert r.status_code == 200, r.text
    return next(e for e in r.json()["events"] if e["id"] == eid)


async def test_event_list_marks_new_external_draft(env):
    eid = await env.create_event(SHARING)
    assert (await _row(env, eid))["new_drafts"] == []                 # 문서가 없으면 비어 있다
    await env.run(eid, "plan")                                        # 앱 [만들기] — 현재본이 곧 최신 생성본
    assert (await _row(env, eid))["new_drafts"] == []
    brief = await _brief(env, eid)
    base = _markdown_from_brief(brief)
    head, rest = base.split("\n", 1)
    st = await _submit_and_wait(env, eid, "plan", head + "\n\n바깥에서 다시 쓴 문장임.\n" + rest, brief["brief_token"])
    assert st["result"]["outcome"] == "kept_as_new_draft"
    assert (await _row(env, eid))["new_drafts"] == ["계획서(안)"]
    # 새 초안을 버리면 목록 표시도 사라진다(행사 화면 카드와 같은 판정)
    gid = st["result"]["generation_id"]
    r = await env.client.post(f"/api/events/{eid}/docs/plan/dismiss/{gid}")
    assert r.status_code == 200, r.text
    assert (await _row(env, eid))["new_drafts"] == []
