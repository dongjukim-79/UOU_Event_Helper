"""파이프라인(H) 통합 시험 — 대본 공급자로 문서 6종 생성·검토·재작성·가림·사용자 수정 보호·다시 채우기·내보내기.

main.create_app이 등록한 라우터·훅을 그대로 쓴다(시험 앱에 라우터를 따로 끼우지 않는다).
작업은 httpx.AsyncClient + ASGITransport로 같은 루프에서 돌고 JobManager.drain()으로 기다린다(8장 전제).
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import asyncio
import json

from app.contracts import BudgetSuggestion
from app.docs import store as ds
from app.exporter import ExportedFile, ExportResult
from app.pipeline import export as export_mod
from app.pipeline.names import find_candidates

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import CONTEST, NOT_APPROVED, SHARING, auto_draft, auto_rewrite, facts_of


def change_texts(doc: dict) -> list[str]:
    """DocView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in doc["changes"]["items"]]

SIX = ("budget_table", "plan", "coop_letter", "venue", "scenario", "press")
# 외부 공급자 요청에 나가면 안 되는 값(이름·연락처) — pipeline_support의 지어낸 값
SECRETS = ["가나다", "라마바", "사아자", "가상공학연구소", "하나둘", "셋넷다", "여섯일", "김가상",
           "052-000-1234", "kim@example.com"]


def _texts(req) -> str:
    return "\n".join([req.system, *(m.content for m in req.messages), json.dumps(req.json_schema or {},
                                                                                  ensure_ascii=False)])


# ---- 라우터·훅 연결 -------------------------------------------------------------------

async def test_main_registers_stage2_routers(env):
    for path in ("/api/venue-rules", "/api/bundles", "/api/events/x/jobs"):
        r = await env.client.get(path)
        assert r.status_code == 200, (path, r.text)
    r = await env.client.get("/api/jobs/j_none")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert env.app.state.bundle_sha("example-default")
    assert callable(env.app.state.doc_job_lookup)


# ---- 서술 문서만 검토·재작성 ---------------------------------------------------------------

async def test_six_documents_and_review_only_for_narrative(env):
    eid = await env.create_event(SHARING)
    for mid in SIX:
        done = await env.run(eid, mid)
        assert done["generation_id"]
    assert env.calls("budget_table") == []                       # 예산표 문서는 AI를 부르지 않는다
    for mid in ("plan", "coop_letter", "press"):
        assert len(env.calls(mid, "review")) == 1 and env.calls(mid, "rewrite") == []
    for mid in ("venue", "scenario"):
        assert [c[1] for c in env.calls(mid)] == ["draft"]
    # AI 요청은 모두 표식 원고 — 검토 요청에 표·이름 값이 없다
    for c in env.calls(stage="review"):
        assert "<!-- block:" not in _texts(c[2])
    plan = await env.doc(eid, "plan")
    assert plan["generations"][-1]["review_failed"] is False
    assert [f for f in plan["findings"] if f["level"] == "오류"] == []
    ab = await env.doc(eid, "plan", "approval_body")
    assert ab["markdown"].startswith("수신  내부결재") and "결재하여 주시기 바랍니다." in ab["markdown"]
    assert "〔기안 전문〕" not in plan["markdown"]


async def test_rewrite_limit_one(env):
    eid = await env.create_event(SHARING)
    env.script[("plan", "review")] = NOT_APPROVED     # 늘 고칠 것이 있다고 답해도
    done = await env.run(eid, "plan")
    assert len(env.calls("plan", "review")) == 1 and len(env.calls("plan", "rewrite")) == 1
    rec = (await env.doc(eid, "plan"))["generations"][-1]
    assert rec["id"] == done["generation_id"] and rec["rewrite_rounds"] == 1 and not rec["rejected_rewrite"]
    assert rec["review"][0]["comment"] == "전문을 한 문장으로 줄일 것"
    # 재작성 지시에는 검토 의견이 들어간다
    assert "전문을 한 문장으로 줄일 것" in env.calls("plan", "rewrite")[0][2].messages[-1].content


async def test_rewrite_rounds_from_provider_option(env):
    from pipeline_fixtures import ONPREM
    env.settings(providers=[ONPREM.model_copy(update={"options": {"rewrite_rounds": 0}})])
    eid = await env.create_event(SHARING)
    env.script[("plan", "review")] = NOT_APPROVED
    await env.run(eid, "plan")
    assert len(env.calls("plan", "review")) == 1 and env.calls("plan", "rewrite") == []


async def test_code_errors_merge_into_feedback(env):
    eid = await env.create_event(SHARING)
    # 초안에 행사명·일시·장소가 없다 → 필수 사실 누락 '오류'. 검토는 통과해도 재작성한다.
    env.script[("press", "draft")] = (
        "〔머리〕\n\n# 가상대학교, 행사 연다\n## 교류 넓혀\n\n행사가 열린다.\n\n※ 추가취재: 〔연락처〕\n")

    def fix(req):
        f = facts_of(req)
        return auto_rewrite(req) + f"\n{f['행사명']}은(는) {f['일시']} {f['장소']}에서 열린다.\n"

    env.script[("press", "rewrite")] = fix
    await env.run(eid, "press")
    rewrite = env.calls("press", "rewrite")
    assert len(rewrite) == 1
    fb = rewrite[0][2].messages[-1].content
    assert "[검사 오류]" in fb and "필수 사실 누락" in fb
    assert "052-000-1234" not in fb and "김가상" not in fb        # 블록 안 값은 지시에 넣지 않는다
    doc = await env.doc(eid, "press")
    assert not [f for f in doc["findings"] if f["kind"] == "필수 사실 누락"]
    assert doc["generations"][-1]["rewrite_rounds"] == 1


async def test_worse_rewrite_is_rejected_and_archived(env):
    eid = await env.create_event(SHARING)
    env.script[("plan", "review")] = NOT_APPROVED
    env.script[("plan", "rewrite")] = lambda req: auto_rewrite(req) + "\n〔표:모름〕\n"   # 꼴이 틀린 표식 → 오류 늘어남
    done = await env.run(eid, "plan")
    doc = await env.doc(eid, "plan")
    assert "표:모름" not in doc["markdown"] and "〘" not in doc["markdown"]
    main = next(g for g in doc["generations"] if g["id"] == done["generation_id"])
    assert main["rejected_rewrite"] and main["rewrite_rounds"] == 1
    archived = [g for g in doc["generations"] if g["id"] != main["id"]]
    assert len(archived) == 1 and archived[0]["rejected_rewrite"]
    r = await env.client.get(f"/api/events/{eid}/docs/plan/generations/{archived[0]['id']}")
    assert "〔표:모름〕" in r.json()["markdown"]                  # 버린 재작성본도 볼 수 있다
    assert not doc["has_newer_generation"]                         # 버린 판은 '새 초안'이 아니다


async def test_truncated_review_is_review_failed_without_rewrite(env):
    eid = await env.create_event(SHARING)
    env.script[("coop_letter", "review")] = '{"approved": false, "score": 40, "feedback": [{"severity": "고칠'
    await env.run(eid, "coop_letter")
    assert env.calls("coop_letter", "rewrite") == []
    rec = (await env.doc(eid, "coop_letter"))["generations"][-1]
    assert rec["review_failed"] and rec["review"] == []


# ---- 가림 ---------------------------------------------------------------------------

async def test_external_provider_never_sees_names_or_contacts(env):
    env.settings(default_provider="claude")
    eid = await env.create_event(SHARING)
    env.script[("coop_letter", "review")] = NOT_APPROVED
    for mid in ("plan", "coop_letter", "scenario", "press"):
        await env.run(eid, mid, {"names_confirmed": True})
    assert env.log and all(c[3] == "claude" for c in env.log)
    for c in env.log:
        text = _texts(c[2])
        for s in SECRETS:
            assert s not in text, (c[0], c[1], s)
    # 검토·재작성 요청의 연락처·이름 칸은 표식으로만 나간다
    rw = env.calls("coop_letter", "rewrite")[0][2].messages[-1].content
    assert "〔연락처〕" in rw
    # 끼운 문서에는 실제 값이 들어간다(로컬)
    scen = await env.doc(eid, "scenario")
    assert "하나둘" in scen["markdown"] and "셋넷다" in scen["markdown"]
    assert scen["generations"][-1]["masked_counts"].get("이름", 0) >= 1
    coop = await env.doc(eid, "coop_letter")
    assert "052-000-1234" in coop["markdown"]


async def test_onprem_is_not_masked(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "scenario")
    assert "가나다" in _texts(env.calls("scenario", "draft")[0][2])   # 진행 순서 담당(온프레미스는 가리지 않음)


async def test_name_candidates_confirm_and_register(env):
    env.settings(default_provider="claude")
    eid = await env.create_event(SHARING)
    body = {"extra_instruction": "발표 소개는 홍길동 교수 순서로 한다"}
    r = await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json=body)
    view = r.json()
    assert view["external"] and [c["name"] for c in view["candidates"]] == ["홍길동"]
    assert view["candidates"][0]["source"] == "이번 요청 추가 지침"
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json=body)
    assert r.status_code == 422 and r.json()["code"] == "mask_check" and "홍길동" in r.json()["error"]
    assert env.log == []                                            # 아무것도 보내지 않았다
    # 가림 사전에 넣으면 후보에서 빠지고 외부 요청에서 가려진다
    names = (await env.client.get(f"/api/events/{eid}/private/names")).json()
    names["mask"].append("홍길동")
    assert (await env.client.put(f"/api/events/{eid}/private/names", json=names)).status_code == 200
    r = await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json=body)
    assert r.json()["candidates"] == []
    await env.run(eid, "plan", body)
    assert all("홍길동" not in _texts(c[2]) for c in env.log)


async def test_mask_check_onprem_not_external(env):
    eid = await env.create_event(SHARING)
    r = await env.client.post(f"/api/events/{eid}/docs/plan/mask-check",
                              json={"extra_instruction": "홍길동 교수"})
    assert r.json()["external"] is False and r.json()["candidates"] == []


def test_find_candidates_skips_titles_and_orgs():
    got = find_candidates([("x", "연구처장 인사, 가상학과 교수, 가상대학교 총장, 박가상 팀장께서")], known=["김가상"])
    assert [c.name for c in got] == ["박가상"]
    assert find_candidates([("x", "김가상 팀장")], known=["김가상"]) == []


# ---- 사용자 수정 보호 -------------------------------------------------------------------

async def test_user_edit_protection(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    d1 = await env.doc(eid, "plan")
    edited = d1["markdown"].replace("구성원이 성과를", "구성원 모두가 성과를")
    r = await env.client.put(f"/api/events/{eid}/docs/plan", json={"markdown": edited, "base_sha256": d1["sha256"]})
    assert r.status_code == 200 and r.json()["user_edited"]
    # 다시 생성(내용이 다른 초안): 고친 현재본은 그대로, 새 초안 있음 표시
    env.script[("plan", "draft")] = lambda req: auto_draft(req).replace("협업을 넓히고자", "협업을 키우고자")
    await env.run(eid, "plan")
    d2 = await env.doc(eid, "plan")
    assert d2["markdown"] == edited and d2["has_newer_generation"] and d2["user_edited"]
    # 읽은 뒤 바뀐 원고에 옛 해시로 저장 → 409
    r = await env.client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "x", "base_sha256": d1["sha256"]})
    assert r.status_code == 409 and r.json()["code"] == "doc_conflict"
    d2 = await env.doc(eid, "plan")
    # replace_current: 바로 바꾸고 고친 현재본은 사용자판으로 남긴다
    env.script[("plan", "draft")] = lambda req: auto_draft(req).replace("협업을 넓히고자", "협업을 더하고자")
    await env.run(eid, "plan", {"replace_current": True})
    d3 = await env.doc(eid, "plan")
    assert d3["markdown"] != d2["markdown"] and not d3["user_edited"] and not d3["has_newer_generation"]
    users = [g for g in d3["generations"] if g["kind"] == "user"]
    assert users
    r = await env.client.get(f"/api/events/{eid}/docs/plan/generations/{users[-1]['id']}")
    assert r.json()["markdown"] == d2["markdown"]


async def test_same_document_job_conflict_and_running_job(env):
    eid = await env.create_event(SHARING)
    gate = env.gates[("plan", "draft")] = asyncio.Event()
    job = await env.generate(eid, "plan")
    for _ in range(50):
        if env.calls("plan", "draft"):
            break
        await asyncio.sleep(0.01)
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json={})
    assert r.status_code == 409 and r.json()["code"] == "job"
    view = await env.doc(eid, "plan")
    assert view["running_job"]["id"] == job["id"] and view["running_job"]["state"] == "drafting"
    gate.set()
    done = await env.wait(job["id"])
    assert done["state"] == "done"


async def test_cancel_running_generation_writes_nothing(env):
    eid = await env.create_event(SHARING)
    env.gates[("scenario", "draft")] = asyncio.Event()
    job = await env.generate(eid, "scenario")
    for _ in range(50):
        if env.calls("scenario", "draft"):
            break
        await asyncio.sleep(0.01)
    r = await env.client.delete(f"/api/jobs/{job['id']}")
    assert r.json()["state"] == "cancelled"
    assert (await env.doc(eid, "scenario"))["markdown"] == ""


# ---- 입력 검사·정밀 모드 ------------------------------------------------------------------

async def test_missing_requires_is_422(env):
    data = {k: v for k, v in SHARING.items() if k != "program"}
    eid = await env.create_event(data, "공유회")
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/generate", json={})
    assert r.status_code == 422 and "program" in r.json()["error"]


async def test_post_press_without_results_is_422(env):
    eid = await env.create_event(SHARING)
    await env.client.put(f"/api/events/{eid}/docs/press/inputs", json={"mode": "사후"})
    r = await env.client.post(f"/api/events/{eid}/docs/press/generate", json={})
    assert r.status_code == 422 and "사후" in r.json()["error"]


async def test_precise_mode(env):
    eid = await env.create_event(SHARING)
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/generate", json={"precise": True})
    assert r.status_code == 422                                     # 시나리오는 막는다
    await env.run(eid, "coop_letter", {"precise": True})
    req = env.calls("coop_letter", "draft")[0][2]
    assert req.thinking is True and req.timeout_s == 600 and req.max_tokens >= 16000
    assert (await env.doc(eid, "coop_letter"))["generations"][-1]["thinking"] is True
    # CLI 공급자는 생각 모드를 반영하지 못한다 → 422. 정밀 모드 공급자를 따로 정하면 그쪽으로 간다
    env.settings(default_provider="claude")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json={"precise": True,
                                                                              "names_confirmed": True})
    assert r.status_code == 422 and "정밀 모드" in r.json()["error"]
    env.settings(default_provider="claude", precise_provider="dgx")
    await env.run(eid, "plan", {"precise": True})
    assert env.calls("plan", "draft")[-1][3] == "dgx"


# ---- 일정 연동 -----------------------------------------------------------------------

async def test_first_generation_marks_tasks_and_venue_manager_task(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    await env.run(eid, "venue")
    sched = (await env.client.get(f"/api/events/{eid}/schedule")).json()
    status = {t["key"]: t["status"] for t in sched["tasks"]}
    assert status["plan_draft"] == "진행 중" and status["venue_request"] == "진행 중"
    assert "venue_manager_check" in status                         # 규정·등록값 없는 강의실 → 관리부서 확인 할 일


async def test_plan_admin_dates_follow_schedule_and_manual_dates(env):
    eid = await env.create_event(SHARING)
    r = await env.client.patch(f"/api/events/{eid}/schedule/internal_approval",
                               json={"manual_date": "2026-11-05"})
    assert r.status_code == 200
    await env.run(eid, "plan")
    doc = await env.doc(eid, "plan")
    assert "ㅇ 2026. 11. 5.(목): 내부결재 상신" in doc["markdown"]
    assert not [f for f in doc["findings"] if f["kind"] == "근거 없는 날짜"]
    # 저장 뒤 다시 검사해도 옮긴 날짜는 근거 날짜다(ds.EXTRA_DATES 훅)
    r = await env.client.put(f"/api/events/{eid}/docs/plan",
                             json={"markdown": doc["markdown"] + "\n", "base_sha256": doc["sha256"]})
    assert not [f for f in r.json()["findings"] if f["kind"] == "근거 없는 날짜"]


async def test_plan_admin_drops_past_undone_and_marks_done(env):
    """행정사항: 오늘(시험 11-02) 전 날짜의 미완료 일정은 빼고, '완료' 업무는 지난 날짜여도 ' (완료)'로 남긴다."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    md = (await env.doc(eid, "plan"))["markdown"]
    assert "ㅇ 2026. 10. 30.(금)" not in md
    r = await env.client.patch(f"/api/events/{eid}/schedule/internal_approval", json={"status": "완료"})
    assert r.status_code == 200
    await env.run(eid, "plan")
    md = (await env.doc(eid, "plan"))["markdown"]
    assert "ㅇ 2026. 10. 30.(금): 내부결재 상신 (완료)" in md


# ---- 6종 모두 만들기 ---------------------------------------------------------------------

async def test_generate_all_waits_for_plan(env):
    eid = await env.create_event(CONTEST)
    gate = env.gates[("plan", "draft")] = asyncio.Event()
    r = await env.client.post(f"/api/events/{eid}/generate-all", json={})
    view = r.json()
    jobs = {j["module_id"]: j for j in view["jobs"]}
    assert set(jobs) == set(SIX) and view["skipped"] == {}
    for mid in ("coop_letter", "scenario", "press"):
        assert jobs[mid]["depends_on"] == [jobs["plan"]["id"]] and jobs[mid]["state"] == "blocked"
    assert jobs["venue"]["depends_on"] == []
    gate.set()
    await env.manager.drain(timeout=20)
    for j in view["jobs"]:
        assert (await env.client.get(f"/api/jobs/{j['id']}")).json()["state"] == "done"
    plan_done = [i for i, c in enumerate(env.log) if c[0] == "plan" and c[1] == "review"][0]
    first_coop = [i for i, c in enumerate(env.log) if c[0] == "coop_letter"][0]
    assert first_coop > plan_done                                  # 계획서 AI 단계가 끝난 뒤 시작


# ---- 예산 항목 제안 ---------------------------------------------------------------------

async def test_budget_suggest_tidies_with_unit_limits(env):
    r = await env.client.post("/api/bundles", json={"name": "가상 묶음", "from": "example-default"})
    bid = r.json()["bundle"]["id"]
    opts = r.json()["bundle"]["options"]
    opts["unit_limits"] = {"회의비": 7000}
    assert (await env.client.put(f"/api/bundles/{bid}", json={"options": opts})).status_code == 200
    data = {**CONTEST, "template_bundle": bid,
            "budget": {"items": [{"name": "시상금", "unit_price": 300000, "quantity": 3, "unit": "팀"}]}}
    eid = await env.create_event(data, "경진대회")
    job = (await env.client.post(f"/api/events/{eid}/budget/suggest", json={})).json()
    assert job["module_id"] == "budget_suggest"
    done = await env.wait(job["id"])
    assert done["state"] == "done"
    sug = BudgetSuggestion.model_validate(
        (await env.client.get(f"/api/events/{eid}/budget/suggest/{job['id']}")).json())
    by = {i.name: i for i in sug.items}
    assert by["다과비"].unit_price == 7000 and "한도" in by["다과비"].note        # 한도로 낮춤
    assert by["현수막"].unit_price == 0 and "[확인 필요]" in by["현수막"].note    # 한도 없는 항목
    assert sug.rationale
    # 제안은 저장하지 않는다
    ev = (await env.client.get(f"/api/events/{eid}")).json()["event"]
    assert [i["name"] for i in ev["budget"]["items"]] == ["시상금"]
    r = await env.client.get(f"/api/events/{eid}/budget/suggest/j_nope")
    assert r.status_code == 404


# ---- 표 다시 채우기 ---------------------------------------------------------------------

async def test_refill_after_program_change(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "scenario")
    d1 = await env.doc(eid, "scenario")
    ev = (await env.client.get(f"/api/events/{eid}")).json()["event"]
    data = {k: ev[k] for k in ("title", "kind", "purpose", "summary", "starts_at", "ends_at", "venue", "audience",
                               "organizer", "program", "budget", "template_bundle", "modules", "notes")}
    data["program"][1]["note"] = "발표 화면 전환"
    r = await env.client.put(f"/api/events/{eid}", json={"revision": ev["revision"], "data": data})
    assert r.status_code == 200, r.text
    d2 = await env.doc(eid, "scenario")
    assert any("진행표" in s for s in change_texts(d2))
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/refill", json={"base_sha256": d2["sha256"]})
    body = r.json()
    assert r.status_code == 200 and body["saved"] and "표:진행" in body["replaced"]
    assert "발표 화면 전환" in body["doc"]["markdown"]
    assert not any("진행표" in s for s in change_texts(body["doc"]))
    # 비고는 AI 지침에 나가지 않는다(표에만 나옴) → 다시 채우면 '기본정보 바뀜'도 사라진다
    assert any(s.startswith("기본정보 바뀜") for s in change_texts(d2))
    assert change_texts(body["doc"]) == []
    # 고치지 않은 생성본을 다시 채운 원고는 '직접 고침'이 아니다
    assert d2["user_edited"] is False and body["doc"]["user_edited"] is False
    # 경계 밖 글자는 그대로
    outside = lambda md: md.split("## 사회자 대본")[1]   # noqa: E731
    assert outside(body["doc"]["markdown"]) == outside(d1["markdown"])


async def test_refill_confirm_and_refuse(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    d = await env.doc(eid, "plan")
    edited = d["markdown"].replace("| 가상관 101호 세미나실 |", "| 가상관 101호(변경) |", 1)
    r = await env.client.put(f"/api/events/{eid}/docs/plan", json={"markdown": edited, "base_sha256": d["sha256"]})
    sha = r.json()["sha256"]
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": sha})
    assert r.json()["saved"] is False and r.json()["needs_confirm"] == ["표:개요"]
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": sha, "confirm": True})
    assert r.json()["saved"] and "가상관 101호(변경)" not in r.json()["doc"]["markdown"]
    sha = r.json()["doc"]["sha256"]
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": "0" * 64})
    assert r.status_code == 409 and r.json()["code"] == "doc_conflict"
    broken = (await env.doc(eid, "plan"))["markdown"].replace("<!-- /block -->", "", 1)
    r = await env.client.put(f"/api/events/{eid}/docs/plan", json={"markdown": broken, "base_sha256": sha})
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": r.json()["sha256"]})
    assert r.status_code == 422 and r.json()["code"] == "refill_refused"


async def _edit_event(env, eid, fn):
    ev = (await env.client.get(f"/api/events/{eid}")).json()["event"]
    data = {k: ev[k] for k in ("title", "kind", "purpose", "summary", "starts_at", "ends_at", "venue", "audience",
                               "organizer", "program", "budget", "template_bundle", "modules", "notes")}
    fn(data)
    r = await env.client.put(f"/api/events/{eid}", json={"revision": ev["revision"], "data": data})
    assert r.status_code == 200, r.text


async def test_refill_keeps_prose_stale(env):
    """AI 서술에도 나가는 필드(진행 순서 제목)가 바뀌면 표는 새 값이 되지만 '기본정보 바뀜'은 남는다."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "scenario")
    await _edit_event(env, eid, lambda d: d["program"][3].update(title="종합 토론"))
    d = await env.doc(eid, "scenario")
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/refill", json={"base_sha256": d["sha256"]})
    body = r.json()
    assert body["saved"] and "종합 토론" in body["doc"]["markdown"]
    labels = change_texts(body["doc"])
    assert any(s.startswith("기본정보 바뀜") for s in labels)
    assert not any("진행표" in s for s in labels)
    assert body["doc"]["user_edited"] is False


async def test_refill_user_edited_stays_edited(env):
    """사용자가 고친 원고는 다시 채운 뒤에도 '직접 고침'이다."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "scenario")
    d = await env.doc(eid, "scenario")
    r = await env.client.put(f"/api/events/{eid}/docs/scenario",
                             json={"markdown": d["markdown"] + "\n덧붙인 메모\n", "base_sha256": d["sha256"]})
    await _edit_event(env, eid, lambda x: x["program"][1].update(note="화면 전환"))
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/refill", json={"base_sha256": r.json()["sha256"]})
    doc = r.json()["doc"]
    assert r.json()["saved"] and doc["user_edited"] is True and "덧붙인 메모" in doc["markdown"]
    assert change_texts(doc) == []          # 블록 전용 필드 바뀜은 꺼진다


async def test_budget_table_kind_code_and_refill_regenerates(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "budget_table")
    d1 = await env.doc(eid, "budget_table")
    assert [g["kind"] for g in d1["generations"]] == ["code"]        # AI를 쓰지 않는 생성 기록
    assert [g["kind"] for g in (await env.doc(eid, "plan"))["generations"]] == []

    def change(d):
        d["title"] = "2026 가상 연구성과 공유회(변경)"
        d["budget"]["items"][0]["unit_price"] = 6000

    await _edit_event(env, eid, change)
    d2 = await env.doc(eid, "budget_table")
    assert change_texts(d2)
    r = await env.client.post(f"/api/events/{eid}/docs/budget_table/refill", json={"base_sha256": d2["sha256"]})
    body = r.json()
    doc = body["doc"]
    assert body["saved"] and change_texts(doc) == [] and doc["user_edited"] is False
    assert doc["markdown"].startswith("# 2026 가상 연구성과 공유회(변경) 예산표")    # 제목 줄도 다시 만든다
    assert "6,000" in doc["markdown"]
    assert [g["kind"] for g in doc["generations"]] == ["code", "code"]
    # 그대로 다시 누르면 기록을 늘리지 않는다
    r = await env.client.post(f"/api/events/{eid}/docs/budget_table/refill", json={"base_sha256": doc["sha256"]})
    assert r.json()["saved"] is False and len(r.json()["doc"]["generations"]) == 2


async def test_budget_table_edited_refill_keeps_user_text(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "budget_table")
    d = await env.doc(eid, "budget_table")
    r = await env.client.put(f"/api/events/{eid}/docs/budget_table",
                             json={"markdown": d["markdown"] + "\n※ 가상 메모\n", "base_sha256": d["sha256"]})
    await _edit_event(env, eid, lambda x: x["budget"]["items"][1].update(quantity=50))
    r = await env.client.post(f"/api/events/{eid}/docs/budget_table/refill", json={"base_sha256": r.json()["sha256"]})
    doc = r.json()["doc"]
    assert r.json()["saved"] and "※ 가상 메모" in doc["markdown"] and doc["user_edited"] is True
    assert change_texts(doc) == [] and len(doc["generations"]) == 1


async def test_refill_plan_approval_body(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    ab1 = await env.doc(eid, "plan", "approval_body")
    lead = ab1["markdown"].splitlines()[3]
    await _edit_event(env, eid, lambda x: x["budget"]["items"][0].update(unit_price=6000))
    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    assert r.status_code == 200, r.text
    ab2 = await env.doc(eid, "plan", "approval_body")
    assert ab2["markdown"] != ab1["markdown"] and "400,000원" in ab2["markdown"]     # 6000*40 + 4000*40
    assert ab2["markdown"].splitlines()[3] == lead                                   # AI 전문은 그대로
    assert ab2["user_edited"] is False and r.json()["doc"]["user_edited"] is False
    # 사용자가 전문 밖 줄을 고쳤으면 확인을 받는다
    edited = ab2["markdown"].replace("5. 재원 상세 내용:", "5. 재원 상세 내용(고침):")
    r = await env.client.put(f"/api/events/{eid}/docs/plan", params={"part": "approval_body"},
                             json={"markdown": edited, "base_sha256": ab2["sha256"]})
    assert r.status_code == 200, r.text
    await _edit_event(env, eid, lambda x: x["budget"]["items"][0].update(unit_price=7000))
    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    assert r.json()["saved"] is False and r.json()["needs_confirm"] == ["approval_body"]
    assert (await env.doc(eid, "plan", "approval_body"))["markdown"] == edited
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill",
                              json={"base_sha256": d["sha256"], "confirm": True})
    ab3 = await env.doc(eid, "plan", "approval_body")
    assert "440,000원" in ab3["markdown"] and "(고침)" not in ab3["markdown"]
    assert ab3["user_edited"] is True


async def test_refill_approval_lead_only_edit_needs_no_confirm(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    ab = await env.doc(eid, "plan", "approval_body")
    lines = ab["markdown"].splitlines(keepends=True)
    lines[3] = "가상 공유회를 아래와 같이 열고자 합니다.  - 아 래 -\n"
    edited = "".join(lines)
    r = await env.client.put(f"/api/events/{eid}/docs/plan", params={"part": "approval_body"},
                             json={"markdown": edited, "base_sha256": ab["sha256"]})
    assert r.status_code == 200, r.text
    await _edit_event(env, eid, lambda x: x["budget"]["items"][0].update(unit_price=6000))
    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    assert r.json()["needs_confirm"] == []
    ab2 = await env.doc(eid, "plan", "approval_body")
    assert ab2["markdown"].splitlines()[3] == lines[3].rstrip("\n") and "400,000원" in ab2["markdown"]


async def test_refill_approval_without_lead_line_refused(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    ab = await env.doc(eid, "plan", "approval_body")
    r = await env.client.put(f"/api/events/{eid}/docs/plan", params={"part": "approval_body"},
                             json={"markdown": ab["markdown"].replace("- 아 래 -", "아래"),
                                   "base_sha256": ab["sha256"]})
    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    assert r.status_code == 422 and r.json()["code"] == "refill_refused" and "아 래" in r.json()["error"]


# ---- 내보내기 -------------------------------------------------------------------------

def _fake_export(calls):
    def fake(markdown, out_dir, opts, **kw):
        calls.append(opts)
        out_dir.mkdir(parents=True, exist_ok=True)
        files = []
        for fmt in opts.formats:
            p = out_dir / f"{opts.stem}.{fmt}"
            p.write_text(markdown[:20], encoding="utf-8")
            files.append(ExportedFile(fmt, "main", p))
        if opts.approval_body is not None:
            p = out_dir / f"{opts.stem}_내부결재_본문.txt"
            p.write_text(opts.approval_body, encoding="utf-8")
            files.append(ExportedFile("txt", "approval_body", p))
        return ExportResult(files=files, kordoc_version="0-test")
    return fake


async def test_export_job_records_files(env, monkeypatch):
    calls = []
    monkeypatch.setattr(export_mod, "EXPORT_FN", _fake_export(calls))
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/export", json={"formats": ["hwpx"]})
    assert r.status_code == 202 and r.json()["state"] in ("queued", "exporting")
    done = await env.wait(r.json()["id"])
    assert done["state"] == "done", done
    doc = await env.doc(eid, "plan")
    got = {(e["format"], e["role"]): e for e in doc["exports"]}
    assert set(got) == {("hwpx", "main"), ("txt", "approval_body")}
    ab = await env.doc(eid, "plan", "approval_body")
    assert got[("txt", "approval_body")]["from_sha256"] == ab["sha256"]
    assert got[("hwpx", "main")]["from_sha256"] == doc["sha256"]
    assert calls[0].stem == "plan_1" and calls[0].doc_kind == "report"
    r = await env.client.get(f"/api/events/{eid}/docs/plan/files/{got[('hwpx', 'main')]['file']}")
    assert r.status_code == 200
    # 원고를 고치면 내보낸 파일이 오래됨
    r = await env.client.put(f"/api/events/{eid}/docs/plan",
                             json={"markdown": doc["markdown"] + "\n추가\n", "base_sha256": doc["sha256"]})
    assert any("오래됨" in s for s in change_texts(r.json()))


async def test_export_refuses_leftover_markers(env, monkeypatch):
    monkeypatch.setattr(export_mod, "EXPORT_FN", _fake_export([]))
    eid = await env.create_event(SHARING)
    r = await env.client.post(f"/api/events/{eid}/docs/press/export", json={})
    assert r.status_code == 422 and r.json()["code"] == "exporter"            # 원고 없음
    await env.client.put(f"/api/events/{eid}/docs/press", json={"markdown": "본문 〔연락처〕\n", "base_sha256": ""})
    r = await env.client.post(f"/api/events/{eid}/docs/press/export", json={})
    assert r.status_code == 422 and "〔연락처〕" in r.json()["error"]


# ---- 양식 묶음 견본 시험 -------------------------------------------------------------------

async def test_bundle_try(env, monkeypatch):
    monkeypatch.setattr(export_mod, "EXPORT_FN", _fake_export([]))
    r = await env.client.post("/api/bundles/example-default/try/plan", json={})
    assert r.status_code == 202
    job = r.json()
    done = await env.wait(job["id"])
    assert done["state"] == "done", done
    view = (await env.client.get(f"/api/bundle-trials/{job['id']}")).json()
    assert view["module_id"] == "plan" and "견본 시험" in view["markdown"]
    assert view["exports"] and view["export_error"] is None
    name = view["exports"][0]["file"]
    assert (await env.client.get(f"/api/bundle-trials/{job['id']}/files/{name}")).status_code == 200
    assert (await env.client.get(f"/api/bundle-trials/{job['id']}/files/..%2F..%2Fevent.json")).status_code == 404
    assert (await env.client.post("/api/bundles/none-such/try/plan", json={})).status_code == 404
    # 시험 행사는 행사 루트에 섞이지 않는다
    assert (await env.client.get("/api/events")).json()["events"] == []


async def test_generation_record_timings(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "press")
    rec = (await env.doc(eid, "press"))["generations"][-1]
    assert rec["provider_id"] == "dgx" and rec["model"] == "scripted"
    assert rec["bundle_id"] == "example-default" and rec["bundle_sha256"]
    assert rec["elapsed_s"] >= rec["llm_s"] >= 0 and rec["queue_wait_s"] >= 0
    assert rec["temperature"] == 0.5


# ---- 작은 단위 ------------------------------------------------------------------------

def test_clean_reply_and_venue_lines():
    from app.pipeline.generate import clean_reply, venue_lines
    assert clean_reply("```markdown\n# 제목\n본문\n```") == "# 제목\n본문\n"
    got = clean_reply("가 <!-- block:예산 sha=0123456789ab -->\n| 위조 |\n<!-- /block -->\n나")
    assert "<!--" not in got and "| 위조 |" in got
    assert venue_lines("□ 사용 목적: 발표임\n□ 사용 내용: 토론함\n") == ("발표임", "토론함")


def test_rewrite_limit_and_worse():
    from app.contracts import Finding
    from app.llm.base import ProviderConfig
    from app.pipeline.generate import Checked, rewrite_limit
    cfg = ProviderConfig(id="x", kind="openai_compat", base_url="http://10.0.0.5/v1", options={"rewrite_rounds": 9})
    assert rewrite_limit(None, cfg) == 3 and rewrite_limit(0, cfg) == 0
    assert rewrite_limit(None, cfg.model_copy(update={"options": {}})) == 1
    e = Finding(level="오류", kind="요일", message="m")
    w = Finding(level="주의", kind="요일", message="m")
    assert Checked("", "", [e]).worse_than(Checked("", "", [w, w, w]))
    assert not Checked("", "", [w]).worse_than(Checked("", "", [w]))
    assert Checked("", "", [e, w]).worse_than(Checked("", "", [e]))


# ---- 검토 지적 회귀(H 검토) ------------------------------------------------------------------

async def test_generate_all_leaves_no_stale_labels(env):
    """선행 문서를 기다린 뒤 읽는 문서 해시를 잡는다 — 모두 끝난 직후 '바뀜' 표시가 없어야 한다."""
    eid = await env.create_event(CONTEST)
    gate = env.gates[("plan", "draft")] = asyncio.Event()
    view = (await env.client.post(f"/api/events/{eid}/generate-all", json={})).json()
    assert view["skipped"] == {}
    await asyncio.sleep(0.05)
    gate.set()
    await env.manager.drain(timeout=20)
    for mid in SIX:
        doc = await env.doc(eid, mid)
        assert change_texts(doc) == [], (mid, change_texts(doc))


async def test_generate_all_plan_fails_fast_dependents_fail(env):
    """계획서 작업이 의존 문서 제출 전에 이미 실패해 끝나도 의존 문서는 '선행 실패'로 끝난다(7-4)."""
    from app.llm.base import ProviderError
    from app.jobs.manager import DEPENDENCY_FAILED

    def boom(req):
        raise ProviderError("가상 연결 거부")

    env.script[("plan", "draft")] = boom
    eid = await env.create_event(CONTEST)
    view = (await env.client.post(f"/api/events/{eid}/generate-all", json={})).json()
    jobs = {j["module_id"]: j for j in view["jobs"]}
    for mid in ("coop_letter", "scenario", "press"):
        assert jobs[mid]["depends_on"] == [jobs["plan"]["id"]]
    await env.manager.drain(timeout=20)
    states = {m: (await env.client.get(f"/api/jobs/{j['id']}")).json() for m, j in jobs.items()}
    assert states["plan"]["state"] == "failed"
    for mid in ("coop_letter", "scenario", "press"):
        assert states[mid]["state"] == "failed" and states[mid]["error"] == DEPENDENCY_FAILED, states[mid]
    assert env.calls("coop_letter") == [] and env.calls("press") == []


async def test_generate_all_dependency_already_failed_before_submit(env):
    """계획서 작업이 이미 inactive(실패)여도 이번 호출에서 받은 작업이면 depends_on으로 넘겨 '선행 실패'가 된다."""
    from app.jobs.manager import DEPENDENCY_FAILED
    from app.pipeline import api as papi

    eid = await env.create_event(CONTEST)
    real = papi._submit_generate

    def submit(request, store, event_id, prep, depends_on=None):
        view = real(request, store, event_id, prep, depends_on=depends_on)
        if prep.module_id == "plan":     # 계획서가 곧바로 실패해 끝난 상황을 만든다
            job = env.manager._jobs[view.id]
            job.task.cancel()
            env.manager._finish(job, "failed", "가상 연결 거부")
        return view

    papi._submit_generate = submit
    try:
        view = (await env.client.post(f"/api/events/{eid}/generate-all",
                                      json={"modules": ["plan", "press"]})).json()
    finally:
        papi._submit_generate = real
    jobs = {j["module_id"]: j for j in view["jobs"]}
    assert jobs["press"]["depends_on"] == [jobs["plan"]["id"]]
    await env.manager.drain(timeout=20)
    press = (await env.client.get(f"/api/jobs/{jobs['press']['id']}")).json()
    assert press["state"] == "failed" and press["error"] == DEPENDENCY_FAILED


async def test_mask_check_follows_precise_provider(env):
    from app.llm.base import ProviderConfig
    from pipeline_fixtures import EXTERNAL, ONPREM
    public = ProviderConfig(id="pub", name="가상 공개", kind="openai_compat", base_url="https://api.example.com/v1",
                            model="m")
    env.settings(providers=[ONPREM, EXTERNAL, public], precise_provider="pub")
    eid = await env.create_event(SHARING)
    body = {"extra_instruction": "홍길동 교수님 소개를 넣는다"}
    r = (await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json=body)).json()
    assert r["external"] is False and r["candidates"] == []
    r = (await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json={**body, "precise": True})).json()
    assert r["external"] is True and r["provider_id"] == "pub" and [c["name"] for c in r["candidates"]] == ["홍길동"]
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json={**body, "precise": True})
    assert r.status_code == 422 and r.json()["code"] == "mask_check"


async def test_budget_suggest_names_gate(env):
    env.settings(default_provider="claude")
    data = {**CONTEST, "budget": {"items": [{"name": "강사료", "unit_price": 100000, "quantity": 1, "unit": "회",
                                             "note": "정수빈 강사 사례 포함"}]}}
    eid = await env.create_event(data, "경진대회")
    body = {"extra_instruction": "홍길동 교수 강사료 넣어줘"}
    r = (await env.client.post(f"/api/events/{eid}/docs/budget_table/mask-check", json=body)).json()
    assert r["external"] and {c["name"] for c in r["candidates"]} == {"홍길동", "정수빈"}
    r = await env.client.post(f"/api/events/{eid}/budget/suggest", json=body)
    assert r.status_code == 422 and r.json()["code"] == "mask_check"
    assert env.log == []
    names = (await env.client.get(f"/api/events/{eid}/private/names")).json()
    names["mask"] += ["홍길동", "정수빈"]
    await env.client.put(f"/api/events/{eid}/private/names", json=names)
    job = (await env.client.post(f"/api/events/{eid}/budget/suggest", json=body)).json()
    assert (await env.wait(job["id"]))["state"] == "done"
    sent = _texts(env.calls("budget_table")[0][2])
    assert "홍길동" not in sent and "정수빈" not in sent


async def test_bundle_try_names_gate(env, monkeypatch):
    monkeypatch.setattr(export_mod, "EXPORT_FN", _fake_export([]))
    env.settings(default_provider="claude")
    body = {"extra_instruction": "오세훈 교수 인사말 넣기"}
    r = (await env.client.post("/api/bundles/example-default/try/plan/mask-check", json=body)).json()
    assert r["external"] and [c["name"] for c in r["candidates"]] == ["오세훈"]
    r = await env.client.post("/api/bundles/example-default/try/plan", json=body)
    assert r.status_code == 422 and r.json()["code"] == "mask_check"
    assert env.log == []
    r = await env.client.post("/api/bundles/example-default/try/plan", json={**body, "names_confirmed": True})
    assert r.status_code == 202
    assert (await env.wait(r.json()["id"]))["state"] == "done"


async def test_name_candidates_cover_all_event_text_fields(env):
    env.settings(default_provider="claude")
    data = {**SHARING, "audience": {"description": "교직원(이영희 교수 연구실)", "capacity": 40},
            "venue": {"name": "윤서준 교수 연구실", "kind": "강의실"},
            "notes": "강평 한지민 박사"}
    data["program"] = [dict(p) for p in SHARING["program"]]
    data["program"][1]["affiliation"] = "가상공학과 최민준 교수"
    eid = await env.create_event(data, "공유회")
    r = (await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json={})).json()
    got = {c["name"]: c["source"] for c in r["candidates"]}
    assert set(got) == {"이영희", "윤서준", "최민준", "한지민"}, got
    assert got["윤서준"] == "장소" and got["최민준"] == "진행 순서 2 소속"
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json={})
    assert r.status_code == 422 and r.json()["code"] == "mask_check"
    assert env.log == []


async def test_phone_variants_never_reach_external(env):
    env.settings(default_provider="claude")
    variants = ["052)259-0000", "0522590000", "내선 7000", "+82-52-259-0000", "(052) 259-0001"]
    data = {**SHARING, "summary": "문의 " + ", ".join(variants)}
    eid = await env.create_event(data, "공유회")
    for mid in ("plan", "press"):
        await env.run(eid, mid, {"names_confirmed": True})
    job = (await env.client.post(f"/api/events/{eid}/budget/suggest", json={"names_confirmed": True})).json()
    await env.wait(job["id"])
    assert env.log
    for c in env.log:
        text = _texts(c[2])
        for v in variants + ["259-0000", "2590000", "259-0001"]:
            assert v not in text, (c[0], c[1], v)


async def test_rewrite_losing_markers_is_rejected(env):
    # 종단 확인(2026-11-16): 재작성본이 표식을 모두 버리고 표를 직접 그렸는데 오류 수만 보고 받아들였다
    eid = await env.create_event(SHARING)
    # 초안에는 꼴이 틀린 표식(오류)이 있고, 재작성본은 그 오류를 없앴지만 〔표:개요〕를 표로 풀어 썼다 → 오류는 줄어도 버린다
    env.script[("plan", "draft")] = lambda req: auto_draft(req) + "\n〔표:모름〕\n"
    env.script[("plan", "review")] = NOT_APPROVED
    env.script[("plan", "rewrite")] = lambda req: (auto_rewrite(req).replace("〔표:모름〕", "")
                                                   .replace("〔표:개요〕", "| 구분 | 내용 |\n| --- | --- |"))
    done = await env.run(eid, "plan")
    doc = await env.doc(eid, "plan")
    main = next(g for g in doc["generations"] if g["id"] == done["generation_id"])
    assert main["rejected_rewrite"] and main["rewrite_rounds"] == 1
    assert not [f for f in doc["findings"] if "고정 블록 보충" in f["message"]]
