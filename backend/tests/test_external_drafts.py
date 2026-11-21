"""MCP 커넥터 백엔드(docs/mcp-design.md 7장·10-1) — 지침·검사·바깥 초안·표식 원고 보기·범위 토큰.

값은 모두 지어낸 것이다(가상 학교·가상 부서·가상 이름). 실제 사용자 설정·행사 폴더는 쓰지 않는다
(pipeline_fixtures.env가 임시 설정 폴더·행사 폴더를 쓴다).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from app import mcp_access
from app.blocks import insert_blocks
from app.blocks.fill import BoundariesBroken, unfill_blocks
from app.contracts import GenerateRequest
from app.docs import store as ds
from app.llm.base import GenRequest, Message
from app.main import HEADER, _write_session
from app.pipeline import external as ext_mod
from app.pipeline import generate as gen
from app.pipeline.context import load_context

from pipeline_fixtures import BASE, TOKEN, env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import NAMES, SHARING, TODAY, auto_draft

MCP = "mcp_test-token-abcdefghijklmnop"


# ---- 도우미 ---------------------------------------------------------------------------

def _folder(env, eid: str) -> Path:
    hits = [p for p in env.root.iterdir() if p.is_dir() and (p / "event.json").is_file()
            and json.loads((p / "event.json").read_text(encoding="utf-8")).get("id") == eid]
    assert len(hits) == 1, hits
    return hits[0]


def _tree(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


async def _brief(env, eid: str, mid: str = "plan") -> dict:
    r = await env.client.get(f"/api/events/{eid}/docs/{mid}/brief")
    assert r.status_code == 200, r.text
    return r.json()


def _markdown_from_brief(brief: dict, mid: str = "plan") -> str:
    """바깥 Claude 대신: 앱 대본 공급자가 초안을 쓰는 것과 같은 규칙으로 지침에서 표식 원고를 만든다."""
    req = GenRequest(system=brief["brief"]["system"], messages=[Message(role="user", content=brief["brief"]["user"])],
                     module_id=mid)
    return auto_draft(req)


async def _submit(env, eid: str, mid: str, markdown: str, token: str, *, note: str = "", expect: int = 202) -> dict:
    r = await env.client.post(f"/api/events/{eid}/docs/{mid}/drafts",
                              json={"markdown": markdown, "brief_token": token, "note": note})
    assert r.status_code == expect, r.text
    return r.json()


async def _submit_and_wait(env, eid: str, mid: str, markdown: str, token: str, **kw) -> dict:
    acc = await _submit(env, eid, mid, markdown, token, **kw)
    await env.manager.drain(timeout=20)
    r = await env.client.get(acc["status_path"])
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["done"] and st["job"]["state"] == "done", st
    return st


# ---- 지침 ---------------------------------------------------------------------------

async def test_brief_matches_app_prepare_byte_for_byte(env):
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    from app.events.store import EventStore
    s = env.settings()
    ctx = load_context(EventStore(env.root), s, env.cfg, eid, "plan", today=TODAY)
    prep = gen.prepare(ctx, GenerateRequest())
    assert brief["brief"]["system"] == prep.draft_prompt.system
    assert brief["brief"]["user"] == prep.draft_prompt.user
    assert brief["brief_token"] == ext_mod.brief_token(prep)
    assert "〔표:개요〕" in brief["required_markers"] and "〔표:예산〕" in brief["required_markers"]
    assert len(brief["required_markers"]) == len(set(brief["required_markers"]))   # 예비 자리는 지침에 한 번만
    assert "〔쪽나눔〕" in brief["allowed_markers"] and "〔기안 전문〕" in brief["allowed_markers"]
    assert brief["current"] == {"exists": False, "user_edited": False, "has_newer_generation": False}
    assert brief["on_submit"] == "became_current" and brief["review_after_submit"] is True


async def test_brief_missing_inputs(env):
    data = {k: v for k, v in SHARING.items() if k != "purpose"}
    eid = await env.create_event(data, kind_key="공유회")
    r = await env.client.get(f"/api/events/{eid}/docs/plan/brief")
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "missing_inputs" and "purpose" in body["fields"]


async def test_write_routes_only_for_first_modules(env):
    eid = await env.create_event(SHARING)
    r = await env.client.get(f"/api/events/{eid}/docs/scenario/brief")
    assert r.status_code == 404 and r.json()["code"] == "module_not_open"
    r = await env.client.post(f"/api/events/{eid}/docs/venue/check", json={"markdown": "# x\n"})
    assert r.status_code == 404 and r.json()["code"] == "module_not_open"
    # 열리지 않은 모듈(7단계 결과보고)은 읽기도 막는다
    r = await env.client.get(f"/api/events/{eid}/docs/report", params={"view": "markers"})
    assert r.status_code == 404 and r.json()["code"] == "module_not_open"
    r = await env.client.get(f"/api/events/{eid}/docs/plan/brief", params={"part": "approval_body"})
    assert r.status_code == 422


# ---- 검사 ---------------------------------------------------------------------------

async def test_check_writes_nothing_and_reports(env):
    eid = await env.create_event(SHARING)
    folder = _folder(env, eid)
    brief = await _brief(env, eid)
    md = "```markdown\n" + _markdown_from_brief(brief) + "\n```"
    before = _tree(folder)
    r = await env.client.post(f"/api/events/{eid}/docs/plan/check", json={"markdown": md})
    assert r.status_code == 200, r.text
    res = r.json()
    assert _tree(folder) == before                       # 디스크 쓰기 0
    assert res["ok"] is True and res["counts"].get("오류", 0) == 0, res["findings"]
    assert any("울타리" in c for c in res["cleanup"])
    assert any("기안 전문" in c for c in res["cleanup"])
    assert res["invalid_markers"] == [] and res["remaining_markers"] == []
    assert res["brief_token"] == brief["brief_token"]
    assert "markdown" not in res                          # 끼운 최종 본문은 돌려주지 않는다
    # 표식을 빼면 코드가 보충할 필수 표식으로 알린다
    r = await env.client.post(f"/api/events/{eid}/docs/plan/check",
                              json={"markdown": md.replace("〔표:예산〕", "")})
    assert "〔표:예산〕" in r.json()["missing_markers"]
    # 모르는 표식은 오류
    r = await env.client.post(f"/api/events/{eid}/docs/plan/check", json={"markdown": md + "\n〔이름〕 님\n"})
    res = r.json()
    assert res["ok"] is False and res["invalid_markers"] == ["〔이름〕"]


async def test_check_and_markers_never_show_dictionary_names(env):
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    md = _markdown_from_brief(brief) + "\n\n하나둘 처장님과 여섯일 교수가 참석한다.\n"
    r = await env.client.post(f"/api/events/{eid}/docs/plan/check", json={"markdown": md})
    text = r.text
    for name in ("하나둘", "여섯일", "셋넷다", "가나다", "라마바", "김가상"):
        assert name not in text, name
    assert r.json()["names_in_prose"] == 2
    st = await _submit_and_wait(env, eid, "plan", md, brief["brief_token"])
    r = await env.client.get(f"/api/events/{eid}/docs/plan", params={"view": "markers"})
    assert r.status_code == 200, r.text
    view = r.json()
    for name in ("하나둘", "여섯일", "셋넷다", "가나다", "라마바", "사아자", "김가상", "052-000-1234"):
        assert name not in r.text, name
    assert "〔이름〕 처장님" in view["markdown"] and view["names_replaced"] >= 2
    assert "〔표:진행〕" in view["markdown"] and "<!-- block:" not in view["markdown"]
    gid = st["result"]["generation_id"]
    r = await env.client.get(f"/api/events/{eid}/docs/plan/generations/{gid}", params={"view": "markers"})
    assert r.status_code == 200 and "라마바" not in r.text and "〔표:개요〕" in r.json()["markdown"]


def test_name_filter_two_letter_names_are_conservative():
    f = ext_mod.NameFilter(ext_mod._name_regex(["이상", "가나다"]))
    assert f.apply("이상으로 마칩니다. 이상 님, 가나다교수")[0] == "이상으로 마칩니다. 〔이름〕 님, 〔이름〕교수"
    assert f.apply("〔내빈:1〕 이상")[0] == "〔내빈:1〕 〔이름〕"


# ---- 저장 ---------------------------------------------------------------------------

async def test_first_draft_becomes_current_with_review(env):
    eid = await env.create_event(SHARING)
    folder = _folder(env, eid)
    brief = await _brief(env, eid)
    md = _markdown_from_brief(brief)
    acc = await _submit(env, eid, "plan", md, brief["brief_token"], note="2차 공유회 초안")
    assert acc["expected_outcome"] == "became_current" and acc["review_after_submit"] is True
    await env.manager.drain(timeout=20)
    st = (await env.client.get(acc["status_path"])).json()
    res = st["result"]
    assert res["outcome"] == "became_current" and res["reviewed"] is True
    assert any("현재본이 됨" in x for x in res["side_effects"])
    assert env.calls("plan", "review") and not env.calls("plan", "draft")   # 초안 AI 호출 없음, 검토는 앱 공급자
    doc = await env.doc(eid, "plan")
    gen_rec = next(g for g in doc["generations"] if g["id"] == res["generation_id"])
    assert gen_rec["kind"] == "external" and gen_rec["author"] == "external:claude-mcp"
    assert gen_rec["note"] == "2차 공유회 초안" and gen_rec["provider_id"] == "dgx"
    assert doc["user_edited"] is False and doc["has_newer_generation"] is False
    assert (folder / "outputs" / "plan" / "approval_body.md").is_file()     # 기안 본문은 코드가 지음
    # 일정 '진행 중'(현재본이 새로 생김)
    sched = (await env.client.get(f"/api/events/{eid}/schedule")).json()
    assert any(t["key"] == "plan_draft" and t["status"] == "진행 중" for t in sched["tasks"])
    # 기록: 본문 없이 한 줄
    lines = ext_mod.read_log(folder)
    assert len(lines) == 1 and lines[0]["generation_id"] == res["generation_id"] and lines[0]["state"] == "done"
    assert lines[0]["bytes"] == len(md.encode("utf-8")) and "markdown" not in lines[0]
    assert md[:30] not in json.dumps(lines, ensure_ascii=False)


async def test_existing_current_is_never_replaced(env):
    eid = await env.create_event(SHARING)
    folder = _folder(env, eid)
    await env.run(eid, "plan")                                   # 앱 [만들기]로 현재본(사용자가 안 고침)
    doc_path = folder / "outputs" / "plan" / "document.md"
    ab_path = folder / "outputs" / "plan" / "approval_body.md"
    before = (doc_path.read_bytes(), ab_path.read_bytes())
    brief = await _brief(env, eid)
    assert brief["on_submit"] == "kept_as_new_draft" and brief["current"]["exists"] is True
    base = _markdown_from_brief(brief)
    head, rest = base.split("\n", 1)
    md = head + "\n\n바깥에서 다시 쓴 문장임.\n" + rest
    st = await _submit_and_wait(env, eid, "plan", md, brief["brief_token"])
    assert st["result"]["outcome"] == "kept_as_new_draft"
    assert (doc_path.read_bytes(), ab_path.read_bytes()) == before    # 덮어쓰기 금지(5-2)
    doc = await env.doc(eid, "plan")
    assert doc["has_newer_generation"] is True and doc["user_edited"] is False
    rec = next(g for g in doc["generations"] if g["id"] == st["result"]["generation_id"])
    assert rec["kind"] == "external"
    snap = json.loads((folder / "outputs" / "plan" / "generations" / f"{rec['id']}.json").read_text(encoding="utf-8"))
    assert snap["field_hashes"] and "budget_table" in snap["artifact_hashes"] and snap["block_hashes"]
    # 사람이 앱에서 채택하면 현재본이 된다
    r = await env.client.post(f"/api/events/{eid}/docs/plan/adopt/{rec['id']}")
    assert r.status_code == 200 and "바깥에서 다시 쓴 문장임" in r.json()["markdown"]


async def test_golden_external_equals_app_run(env):
    """같은 표식 원고를 앱 run(대본 공급자가 그 원고를 초안으로 돌려줌)과 /drafts에 넣은 결과가 같다."""
    a = await env.create_event(SHARING)
    b = await env.create_event({**SHARING, "title": SHARING["title"]}, kind_key="공유회")
    brief = await _brief(env, b)
    md = _markdown_from_brief(brief)
    env.script[("plan", "draft")] = md
    done = await env.run(a, "plan")
    st = await _submit_and_wait(env, b, "plan", md, brief["brief_token"])
    fa, fb = _folder(env, a), _folder(env, b)
    ga, gb = done["generation_id"], st["result"]["generation_id"]
    gdir = Path("outputs") / "plan" / "generations"
    assert (fa / gdir / f"{ga}.md").read_text(encoding="utf-8") == (fb / gdir / f"{gb}.md").read_text(encoding="utf-8")
    assert ((fa / gdir / f"{ga}.approval_body.md").read_text(encoding="utf-8")
            == (fb / gdir / f"{gb}.approval_body.md").read_text(encoding="utf-8"))
    sa = json.loads((fa / gdir / f"{ga}.json").read_text(encoding="utf-8"))
    sb = json.loads((fb / gdir / f"{gb}.json").read_text(encoding="utf-8"))
    for k in ("block_hashes", "findings", "field_hashes", "prose_hashes"):
        assert sa[k] == sb[k], k


async def test_golden_with_rewrite_round(env):
    """검토가 고칠 것을 내면 바깥 초안도 앱과 같이 재작성을 거친다."""
    from pipeline_support import APPROVED, NOT_APPROVED
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    env.script[("plan", "review")] = [NOT_APPROVED, APPROVED]
    st = await _submit_and_wait(env, eid, "plan", _markdown_from_brief(brief), brief["brief_token"])
    assert st["result"]["rewrite_rounds"] == 1 and env.calls("plan", "rewrite")


async def test_coop_letter_external_draft(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    brief = await _brief(env, eid, "coop_letter")
    md = _markdown_from_brief(brief, "coop_letter")
    st = await _submit_and_wait(env, eid, "coop_letter", md, brief["brief_token"])
    assert st["result"]["outcome"] == "became_current"
    assert st["result"]["counts"].get("오류", 0) == 0, st["result"]["findings"]


async def test_stale_brief(env):
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    r = await env.client.put(f"/api/events/{eid}/docs/plan/inputs",
                             json={"attachments": [{"name": "다른 자료", "count": 2}]})
    assert r.status_code == 200
    body = await _submit(env, eid, "plan", _markdown_from_brief(brief), brief["brief_token"], expect=409)
    assert body["code"] == "stale_brief" and body["brief_token"] != brief["brief_token"]


async def test_invalid_markers_too_large_and_note(env):
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    md = _markdown_from_brief(brief)
    body = await _submit(env, eid, "plan", md + "\n〔내빈〕 말씀\n", brief["brief_token"], expect=422)
    assert body["code"] == "invalid_markers" and body["markers"] == ["〔내빈〕"]
    body = await _submit(env, eid, "plan", "가" * (ext_mod.MAX_BYTES // 3 + 10), brief["brief_token"], expect=413)
    assert body["code"] == "too_large"
    r = await env.client.post(f"/api/events/{eid}/docs/plan/check", json={"markdown": "가" * 70000})
    assert r.status_code == 413
    body = await _submit(env, eid, "plan", md, brief["brief_token"], note="두\n줄", expect=422)
    assert body["code"] == "invalid"
    folder = _folder(env, eid)
    assert not (folder / "outputs" / "plan" / "generations").exists()


async def test_job_busy(env):
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    gate = asyncio.Event()
    env.gates[("plan", "draft")] = gate
    job = await env.generate(eid, "plan")
    body = await _submit(env, eid, "plan", _markdown_from_brief(brief), brief["brief_token"], expect=409)
    assert body["code"] == "job_busy"
    gate.set()
    await env.wait(job["id"])


async def test_rate_limited(env):
    eid = await env.create_event(SHARING)
    md = None
    for i in range(ext_mod.RATE_LIMIT):
        brief = await _brief(env, eid)
        md = md or _markdown_from_brief(brief)
        await _submit_and_wait(env, eid, "plan", md, brief["brief_token"])
    brief = await _brief(env, eid)
    r = await env.client.post(f"/api/events/{eid}/docs/plan/drafts",
                              json={"markdown": md, "brief_token": brief["brief_token"]})
    assert r.status_code == 429 and r.json()["code"] == "rate_limited" and int(r.headers["Retry-After"]) > 0


def test_rate_limiter_window():
    now = [0.0]
    rl = ext_mod.RateLimiter(limit=2, window_s=60, clock=lambda: now[0])
    rl.take("e", "plan")
    rl.take("e", "plan")
    rl.take("e", "coop_letter")
    with pytest.raises(ext_mod.ExternalError):
        rl.take("e", "plan")
    now[0] = 61.0
    rl.take("e", "plan")


async def test_changes_flow_after_adopt(env):
    """submit → 채택 → 기본정보 수정 → 바뀜 처방 → 표 다시 채우기는 경계 사이만 바꿈 → 남은 표식 없음."""
    eid = await env.create_event(SHARING)
    brief = await _brief(env, eid)
    st = await _submit_and_wait(env, eid, "plan", _markdown_from_brief(brief), brief["brief_token"])
    assert st["result"]["outcome"] == "became_current"
    ev = (await env.client.get(f"/api/events/{eid}")).json()["event"]
    budget = dict(SHARING["budget"])
    items = [dict(x) for x in budget["items"]]
    items[0]["quantity"] = 45
    budget["items"] = items
    r = await env.client.put(f"/api/events/{eid}", json={"data": {**SHARING, "budget": budget},
                                                          "revision": ev["revision"]})
    assert r.status_code == 200, r.text
    doc = await env.doc(eid, "plan")
    assert doc["changes"]["items"], doc["changes"]
    before = doc["markdown"]
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": doc["sha256"]})
    assert r.status_code == 200, r.text
    after = r.json()["doc"]["markdown"]
    assert after != before
    # 경계 밖 글은 그대로(표식으로 접으면 같다)
    assert unfill_blocks(after) == unfill_blocks(before)
    from app.blocks.fill import find_markers
    assert not find_markers(after)


# ---- 블록 접기 -------------------------------------------------------------------------

def test_unfill_roundtrip_and_broken():
    md = "# 계획\n\n## 1. 행사 개요\n\n〔표:개요〕\n\n사회: 〔사회자〕 진행\n\n〔내빈:1〕님 인사\n"
    blocks = {"표:개요": "| 항목 | 내용 |\n|---|---|\n| 행사명 | 가상 행사 |", "사회자": "가상팀 팀원 셋넷다",
              "내빈:1": "가상대학교 연구처장 하나둘"}
    filled = insert_blocks(md, blocks, wrap_boundaries=True).markdown
    folded = unfill_blocks(filled)
    assert "셋넷다" not in folded and "하나둘" not in folded and "<!--" not in folded
    assert insert_blocks(folded, blocks, wrap_boundaries=True).markdown == filled
    assert "〔표:개요〕" in folded and "〔사회자〕 진행" in folded
    with pytest.raises(BoundariesBroken):
        unfill_blocks(filled.replace("<!-- /block -->", "", 1))


async def test_markers_view_rejects_broken_boundaries(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    doc = await env.doc(eid, "plan")
    broken = doc["markdown"].replace("<!-- /block -->", "", 1)
    r = await env.client.put(f"/api/events/{eid}/docs/plan", json={"markdown": broken, "base_sha256": doc["sha256"]})
    assert r.status_code == 200
    r = await env.client.get(f"/api/events/{eid}/docs/plan", params={"view": "markers"})
    assert r.status_code == 422 and r.json()["code"] == "boundaries_broken"
    assert "가나다" not in r.text and "markdown" not in r.json()


# ---- 범위 제한 토큰 ---------------------------------------------------------------------

def _mcp_client(env, token: str = MCP) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url=BASE, headers={HEADER: token})


@pytest.mark.parametrize("level,brief_ok,write_ok", [("read", False, False), ("brief", True, False),
                                                     ("write", True, True)])
async def test_scoped_token_levels(env, level, brief_ok, write_ok):
    eid = await env.create_event(SHARING)
    env.app.state.mcp = mcp_access.McpAccess(level=level, token=MCP)
    brief = await _brief(env, eid)
    md = _markdown_from_brief(brief)
    async with _mcp_client(env) as c:
        assert (await c.get("/api/events")).status_code == 200
        assert (await c.get("/api/modules")).status_code == 200
        assert (await c.get(f"/api/events/{eid}")).status_code == 200
        assert (await c.get(f"/api/events/{eid}/schedule")).status_code == 200
        assert (await c.get(f"/api/events/{eid}/artifacts")).status_code == 200
        assert (await c.get(f"/api/events/{eid}/docs/plan", params={"view": "markers"})).status_code == 200
        # 막는 것: 설정·원문 문서·저장·채택·생성·내보내기·행사 수정·커넥터 설정
        for method, path, kw in [
            ("GET", "/api/settings", {}), ("GET", f"/api/events/{eid}/docs/plan", {}),
            ("PUT", f"/api/events/{eid}/docs/plan", {"json": {"markdown": "x", "base_sha256": ""}}),
            ("POST", f"/api/events/{eid}/docs/plan/adopt/g_x", {}),
            ("POST", f"/api/events/{eid}/docs/plan/generate", {"json": {}}),
            ("POST", f"/api/events/{eid}/docs/plan/export", {"json": {}}),
            ("PUT", f"/api/events/{eid}", {"json": {}}), ("GET", f"/api/events/{eid}/private/names", {}),
            ("GET", "/api/mcp/access", {}), ("PUT", "/api/mcp/access", {"json": {"level": "write"}}),
            ("GET", f"/api/events/{eid}/docs/plan", {"params": {"view": "other"}}),
        ]:
            r = await c.request(method, path, **kw)
            assert r.status_code == 403, (method, path, r.status_code)
        r = await c.get(f"/api/events/{eid}/docs/plan/brief")
        assert (r.status_code == 200) is brief_ok, r.text
        r = await c.post(f"/api/events/{eid}/docs/plan/check", json={"markdown": md})
        assert (r.status_code == 200) is brief_ok, r.text
        r = await c.post(f"/api/events/{eid}/docs/plan/drafts", json={"markdown": md, "brief_token": brief["brief_token"]})
        assert (r.status_code == 202) is write_ok, r.text
        if write_ok:
            await env.manager.drain(timeout=20)
            st = await c.get(r.json()["status_path"])
            assert st.status_code == 200 and st.json()["result"]["outcome"] == "became_current"
            assert (await c.get(f"/api/jobs/{r.json()['job_id']}")).status_code == 200
    # 쿠키로 MCP 토큰을 보내도 받지 않는다
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url=BASE,
                                 cookies={"ueh_session": MCP}) as c:
        assert (await c.get("/api/events")).status_code == 403


async def test_access_api_rotates_and_persists(env, tmp_path):
    env.app.state.session_file = tmp_path / "session.json"
    env.app.state.session_info = {"port": 8765, "pid": 4242}
    r = await env.client.get("/api/mcp/access")
    assert r.status_code == 200 and r.json()["level"] == "read" and r.json()["enabled"] is True
    assert "uou-event-helper-mcp" in r.json()["registration"]["command"]
    old = env.app.state.mcp.token
    r = await env.client.put("/api/mcp/access", json={"level": "write"})
    assert r.status_code == 200 and r.json()["level"] == "write"
    assert "mcp_token" not in r.text and env.app.state.mcp.token != old
    sess = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert sess["mcp_token"] == env.app.state.mcp.token and sess["mcp_level"] == "write"
    assert sess["token"] == TOKEN and sess["port"] == 8765
    assert mcp_access.load_level(env.cfg) == "write"
    async with _mcp_client(env, old) as c:                    # 옛 토큰은 바로 못 쓴다
        assert (await c.get("/api/events")).status_code == 403
    r = await env.client.put("/api/mcp/access", json={"level": "off"})
    assert r.json()["enabled"] is False and env.app.state.mcp.token is None
    assert json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))["mcp_token"] is None
    r = await env.client.put("/api/mcp/access", json={"level": "admin"})
    assert r.status_code == 422


def test_register_hint_carries_config_dir(monkeypatch, tmp_path):
    """앱이 UOU_EVENT_HELPER_CONFIG_DIR로 켜졌으면 등록 문구 env에도 넣는다(다리가 같은 session.json을 읽게). 비밀값 없음."""
    from app.api.mcp import register_hint
    from app.settings import ENV_CONFIG_DIR
    monkeypatch.delenv(ENV_CONFIG_DIR, raising=False)
    h = register_hint("write")
    assert json.loads(h.desktop_json)["mcpServers"]["uou-event-helper"]["env"] == {"UOU_EVENT_HELPER_MCP_LEVEL": "draft"}
    cfg = tmp_path / "설정 폴더"
    monkeypatch.setenv(ENV_CONFIG_DIR, str(cfg))
    h = register_hint("read")
    env_ = json.loads(h.desktop_json)["mcpServers"]["uou-event-helper"]["env"]
    assert env_ == {"UOU_EVENT_HELPER_MCP_LEVEL": "read", ENV_CONFIG_DIR: str(cfg)}
    import shlex
    argv = shlex.split(h.claude_code)
    assert argv[:5] == ["claude", "mcp", "add", "uou-event-helper", "-s"] and argv[-1] == h.command
    assert f"{ENV_CONFIG_DIR}={cfg}" in argv and "mcp_" not in h.claude_code + h.desktop_json


def test_session_file_has_mcp_token(tmp_path):
    m = mcp_access.McpAccess.start(tmp_path)
    path = tmp_path / "session.json"
    _write_session(path, 8792, "browser-token", m)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mcp_token"] == m.token and data["mcp_token"].startswith("mcp_") and data["mcp_level"] == "read"
    assert data["token"] == "browser-token" and data["port"] == 8792 and isinstance(data["pid"], int)
    import os
    import stat
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_allowlist_unit():
    q: dict[str, str] = {}
    assert mcp_access.allowed("read", "GET", "/api/events", q)
    assert not mcp_access.allowed("read", "POST", "/api/events", q)
    assert not mcp_access.allowed("off", "GET", "/api/events", q)
    assert mcp_access.allowed("read", "GET", "/api/events/e_1/docs/plan", {"view": "markers"})
    assert not mcp_access.allowed("read", "GET", "/api/events/e_1/docs/plan", {})
    assert not mcp_access.allowed("read", "GET", "/api/events/e_1/docs/plan/inputs", {})
    assert not mcp_access.allowed("write", "POST", "/api/events/e_1/docs/plan/adopt/g_1", {})
    assert mcp_access.allowed("write", "POST", "/api/events/e_1/docs/plan/drafts", {})
    assert not mcp_access.allowed("brief", "POST", "/api/events/e_1/docs/plan/drafts", {})
    assert not mcp_access.allowed("write", "GET", "/api/events/e_1/private/names", {})


# ---- 채택 규칙 단위 ---------------------------------------------------------------------

def test_commit_adopt_never_rules(tmp_path):
    from app.events.store import EventStore
    store = EventStore(tmp_path)
    event, name = store.create(_event_input())
    folder = tmp_path / name
    r1 = ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 바깥 1\n", kind="external"),
                              adopt="never")
    assert r1.adopted and r1.first_created                     # 첫 생성은 현재본
    r2 = ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 바깥 2\n", kind="external"),
                              adopt="never")
    assert not r2.adopted and r2.kept_parts == ["main"]
    assert ds.read_part(folder, "plan").text == "# 바깥 1\n"
    meta = ds.read_meta(folder, "plan")
    assert ds.has_newer_generation(meta, ds.current_sha(folder, "plan"))
    with pytest.raises(ValueError):
        ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# x\n"), True, adopt="never")


def _event_input():
    from app.events.schema import EventInput
    return EventInput.model_validate(SHARING)
