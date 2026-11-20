"""2단계 남은 문제(stale 갈래) 회귀 시험 — 값은 모두 지어낸 것이다.

1) 문서별 입력 바뀜: 표·기안 본문에만 쓰이는 입력이면 '표 다시 채우기'로 꺼지고, AI 지침에 나간 입력이면 남는다.
2) 검사 입력 지문에 검사 규칙 판(CHECKS_VERSION)이 들어가, 판을 올리면 저장된 대조 결과 대신 다시 검사한다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.checks import version as checks_version
from app.contracts import Finding
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events.schema import Budget, BudgetItem, EventInput, Venue
from app.events.store import EventStore

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING


def change_texts(doc: dict) -> list[str]:
    """DocView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in doc["changes"]["items"]]

KST = timezone(timedelta(hours=9))
INPUTS_LABEL = "문서별 입력 바뀜"


# ---- 1) 문서별 입력 바뀜 해소 -----------------------------------------------------------

async def _put_inputs(env, eid: str, mid: str, data: dict) -> None:
    r = await env.client.put(f"/api/events/{eid}/docs/{mid}/inputs", json=data)
    assert r.status_code == 200, r.text


async def _refill(env, eid: str, mid: str) -> dict:
    d = await env.doc(eid, mid)
    r = await env.client.post(f"/api/events/{eid}/docs/{mid}/refill", json={"base_sha256": d["sha256"]})
    assert r.status_code == 200, r.text
    return r.json()


async def test_plan_block_only_inputs_cleared_by_refill(env):
    """계획서 운영기간·주요내용은 기안 본문(코드 줄)에만 나온다 → 다시 채우면 '문서별 입력 바뀜'이 꺼진다."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    plan_in = (await env.doc(eid, "plan"))["inputs"]
    await _put_inputs(env, eid, "plan", {**plan_in, "operation_period": "가상 운영기간 12월 한 달",
                                         "main_content": "가상 주요내용 요약"})
    d = await env.doc(eid, "plan")
    assert INPUTS_LABEL in change_texts(d)
    body = await _refill(env, eid, "plan")
    assert "@inputs" in body["cleared_fields"] and "approval_body" in body["parts_saved"]
    assert INPUTS_LABEL not in change_texts(body["doc"])
    ab = await env.doc(eid, "plan", "approval_body")
    assert "가상 운영기간 12월 한 달" in ab["markdown"] and "가상 주요내용 요약" in ab["markdown"]


async def test_plan_prose_inputs_stay_stale_after_refill(env):
    """시상 내역은 AI 지침(awards_lines)에 나간다 → 다시 채워도 남는다(다시 만들기 권함)."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    plan_in = (await env.doc(eid, "plan"))["inputs"]
    await _put_inputs(env, eid, "plan", {**plan_in, "operation_period": "가상 기간",
                                         "awards": [{"name": "가상상", "teams": 1, "prize": 100000}]})
    body = await _refill(env, eid, "plan")
    assert "@inputs" not in body["cleared_fields"]
    assert INPUTS_LABEL in change_texts(body["doc"])


async def test_scenario_mc_position_stays_stale(env):
    """사회자 소속·직위는 시나리오 지침의 '행사 기본 사실'에 나간다 → 다시 채워도 남는다."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "scenario")
    sc_in = (await env.doc(eid, "scenario"))["inputs"]
    await _put_inputs(env, eid, "scenario", {**sc_in, "mc": {"affiliation": "가상학과", "position": "가상직위"}})
    body = await _refill(env, eid, "scenario")
    assert "@inputs" not in body["cleared_fields"]
    assert INPUTS_LABEL in change_texts(body["doc"])


async def test_coop_letter_venue_inputs_only_equipment_is_prose(env):
    """협조 공문은 장소 확보 입력 중 장비 요청만 지침에 쓴다. 다른 값(신청자 신분)이 바뀐 것은 다시 채우면 꺼진다."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "coop_letter")
    v_in = (await env.doc(eid, "venue"))["inputs"]
    await _put_inputs(env, eid, "venue", {**v_in, "applicant_role": "학생"})
    d = await env.doc(eid, "coop_letter")
    assert "문서별 입력 바뀜(장소 확보)" in change_texts(d)
    body = await _refill(env, eid, "coop_letter")
    assert "@inputs:venue" in body["cleared_fields"]
    assert "문서별 입력 바뀜(장소 확보)" not in change_texts(body["doc"])
    # 장비 요청이 바뀌면 지침(협조 요청 표·수신)에 나간 값이라 남는다
    v_in = (await env.doc(eid, "venue"))["inputs"]
    await _put_inputs(env, eid, "venue", {**v_in, "equipment": [
        {"department": "가상시설팀", "request": "가상 빔프로젝터 1대", "reply_method": ""}]})
    body = await _refill(env, eid, "coop_letter")
    assert "@inputs:venue" not in body["cleared_fields"]
    assert "문서별 입력 바뀜(장소 확보)" in change_texts(body["doc"])


async def test_old_meta_without_inputs_prose_hash_is_not_cleared(env):
    """생성 때 입력의 prose 해시가 없는 옛 meta는 끄지 않는다(보수적으로)."""
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    folder = next(p for p in env.root.iterdir() if p.is_dir())
    meta = ds.read_meta(folder, "plan")
    meta.prose_hashes = {k: v for k, v in meta.prose_hashes.items() if not k.startswith("@")}
    ds._write_meta(folder, meta)
    plan_in = (await env.doc(eid, "plan"))["inputs"]
    await _put_inputs(env, eid, "plan", {**plan_in, "operation_period": "가상 기간"})
    body = await _refill(env, eid, "plan")
    assert "@inputs" not in body["cleared_fields"]
    assert INPUTS_LABEL in change_texts(body["doc"])


# ---- 저장소 단위 --------------------------------------------------------------------

def _make_input(**kw) -> EventInput:
    base = dict(
        title="가상 연구성과 공유회", kind="공유회", purpose="성과 공유",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST),
        venue=Venue(name="가상관 101호", kind="강의실"),
        budget=Budget(source="가상사업비", items=[BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명")]),
    )
    base.update(kw)
    return EventInput(**base)


@pytest.fixture
def ev(tmp_path):
    store = EventStore(tmp_path / "행사")
    event, name = store.create(_make_input())
    return event, store.root / name


def test_inputs_prose_hashes_follow_prompt_evidence(ev):
    event, folder = ev
    snap = ds.take_snapshot(event, folder, "plan")
    assert "@inputs" in snap.prose_hashes
    before = ds.inputs_prose_hashes(folder, "plan")["@inputs"]
    ds.save_inputs(event, folder, "plan", {"operation_period": "가상 기간", "main_content": "가상 내용"})
    assert ds.inputs_prose_hashes(folder, "plan")["@inputs"] == before          # 기안 본문 전용
    ds.save_inputs(event, folder, "plan", {"extra_sections": ["기대효과"]})
    assert ds.inputs_prose_hashes(folder, "plan")["@inputs"] != before          # 지침 구획
    # 예산표: 서술 없음 / 협조 공문 ← 장소 확보: 장비 요청만
    bt = ds.inputs_prose_hashes(folder, "budget_table")["@inputs"]
    ds.save_inputs(event, folder, "budget_table", {"funding_detail": "가상 회계"})
    assert ds.inputs_prose_hashes(folder, "budget_table")["@inputs"] == bt
    co = ds.inputs_prose_hashes(folder, "coop_letter")
    assert set(co) == {"@inputs", "@inputs:venue"}
    ds.save_inputs(event, folder, "venue", {"external_org_user": True})
    assert ds.inputs_prose_hashes(folder, "coop_letter")["@inputs:venue"] == co["@inputs:venue"]
    ds.save_inputs(event, folder, "venue", {"equipment": [{"department": "가상팀", "request": "가상 요청"}]})
    assert ds.inputs_prose_hashes(folder, "coop_letter")["@inputs:venue"] != co["@inputs:venue"]
    # 시나리오 입력은 모두 지침에 나간다
    sc = ds.inputs_prose_hashes(folder, "scenario")["@inputs"]
    ds.save_inputs(event, folder, "scenario", {"mc": {"position": "가상직위"}})
    assert ds.inputs_prose_hashes(folder, "scenario")["@inputs"] != sc


# ---- 2) 검사 규칙 판 ------------------------------------------------------------------

def test_check_fingerprint_includes_checks_version(ev, monkeypatch):
    event, folder = ev
    before = ds.check_fingerprint(event, folder, "plan")
    monkeypatch.setattr(checks_version, "CHECKS_VERSION", checks_version.CHECKS_VERSION + "-가상")
    assert ds.check_fingerprint(event, folder, "plan") != before


def test_stored_findings_rechecked_after_checks_version_bump(ev, monkeypatch):
    event, folder = ev
    old = [Finding(level="주의", kind="상투구", message="옛 규칙 주의", line=1)]
    new = [Finding(level="오류", kind="필수 사실 누락", message="새 규칙 오류", line=1)]
    calls: list[str] = []

    def checker(result):
        def run(e, f, m, part, md):
            calls.append(part)
            return result
        return run

    s = ds.save_doc(event, folder, "plan", "# 가상 계획\n", None, checker=checker(old))
    meta = ds.read_meta(folder, "plan")
    disk = ds.read_part(folder, "plan")
    assert disk.sha256 == s.sha256
    calls.clear()
    # 판이 같으면 저장된 결과를 그대로 쓴다(검사기를 부르지 않음)
    assert doc_stale.current_findings(event, folder, "plan", meta, disk, checker=checker(new)) == old
    assert calls == []
    # 판을 올리면 다시 검사한다
    monkeypatch.setattr(checks_version, "CHECKS_VERSION", checks_version.CHECKS_VERSION + "-가상")
    assert doc_stale.current_findings(event, folder, "plan", meta, disk, checker=checker(new)) == new
    assert calls == ["main"]
