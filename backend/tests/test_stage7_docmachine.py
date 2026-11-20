"""7단계 P-10 글 문서 기계 넓히기 시험(docs/stage7-design.md 1-3 '부속 part'·'표 다시 채우기'·'검사 이음매',
2-2, 3-1-5, 3-1-8, 질문 7-1·14·16).

결과보고 자체 지침·블록·사실 묶음은 결과보고 갈래가 만든다. 여기서는 확장 지점(pipeline.ext)에 가짜 결과보고를
등록하고(지어낸 값), 지침 폴더를 시험 폴더로 바꿔 기계만 시험한다:
- 한 작업 안에서 켜진 AI part를 main → summary 차례로(409 없음), part 지정 생성, 상세를 끈 프로필
- part별 meta(블록·prose·필드·산출물 해시, 검토 기록), part별 '고정 블록 오래됨' → part별 표 다시 채우기
- '산출물 바뀜 해소'(@fact:* 같으면 artifact_hashes·@roster 갱신, 다르면 남김, 옛 meta는 안 끔)
- 검사 이음매: extra_people·extra_amounts·폴더 날짜와 검사 지문
- 내보내기: 1장 요약 role 'summary'·쪽수·쪽수 경고
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from app.checks.facts import check_document
from app.contracts import CheckOptions, GenerateRequest
from app.docs import store as ds
from app.events.artifacts import _hash_value
from app.exporter import ExportedFile, ExportResult
from app.pipeline import export as export_mod
from app.pipeline import ext
from app.pipeline import generate as gen
from app.pipeline import hooks
from app.prompting import STAGES
from app.prompting import template

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import APPROVED, NOT_APPROVED, SHARING


def change_texts(doc: dict) -> list[str]:
    """DocView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in doc["changes"]["items"]]

FACTS_FILE = "fake_report_facts.json"   # 시험용 — 가짜 사실 원천(행사 폴더 outputs/ 아래)


# ---- 가짜 결과보고(확장 지점 등록) ------------------------------------------------------------

def _facts_path(folder: Path) -> Path:
    return Path(folder) / "outputs" / FACTS_FILE


def write_facts(folder: Path, **kw) -> None:
    base = {"checked_in": 30, "note": "가상 결과 서술 재료", "plan_note": "계획 요지 그대로"}
    if _facts_path(folder).is_file():
        base.update(json.loads(_facts_path(folder).read_text(encoding="utf-8")))
    base.update(kw)
    _facts_path(folder).parent.mkdir(parents=True, exist_ok=True)
    _facts_path(folder).write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")


def fake_facts(event, folder, inputs):
    p = _facts_path(folder)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"checked_in": None, "note": "",
                                                                         "plan_note": ""}


def fake_values(event, inp, base_rows, *, part, facts, options, today, external):
    # AI에는 서술 재료(note·plan_note)만 간다. 출석 수는 표(블록)에만 쓴다
    return {"part_name": part}, [("결과 사실", f"- 서술 재료: {facts['note']}\n- 계획 요지: {facts['plan_note']}")]


def fake_prose(facts, part):
    return {"@fact:attendance": _hash_value(facts["note"]), "@fact:plan": _hash_value(facts["plan_note"])}


def fake_blocks(ctx):
    n = ctx.report_facts["checked_in"] if ctx.report_facts else None
    return ({"표:개요": f"| 항목 | 값 |\n| --- | --- |\n| 출석 | {n}명 |",
             "표:진행": f"| 성과 | 값 |\n| --- | --- |\n| 출석 | {n}명 |"}, [])


def fake_approval(ctx):
    n = ctx.report_facts["checked_in"] if ctx.report_facts else None
    return f"{ctx.event.title} 결과를 아래와 같이 보고합니다.\n\n  - 아 래 -\n\n  1. 출석: {n}명.  끝.\n"


MAIN_BODY = "# 2026 가상 연구성과 공유회 결과보고\n\n## 1. 행사 개요\n\n〔표:개요〕\n\nㅇ 상세 서술을 적음\n"
SUMMARY_BODY = "# 2026 가상 연구성과 공유회 결과보고(요약)\n\n## 1. 주요 성과\n\n〔표:진행〕\n\nㅇ 요약 서술을 적음\n"


def part_of(req) -> str:
    return "summary" if "PART=summary" in req.system else "main"


@pytest.fixture
def fake_report(tmp_path, monkeypatch):
    dst = tmp_path / "prompts"
    shutil.copytree(template.PROMPTS_DIR, dst)
    for key, name in (("report", "main"), ("report_summary", "summary")):
        shutil.rmtree(dst / key, ignore_errors=True)   # 결과보고 갈래의 실제 지침·골격을 걷고 시험 지침만 둔다
        (dst / key).mkdir()
        (dst / key / "writer.md").write_text(f"<!-- 시험 -->\nPART={name} 결과보고 {{{{part_name}}}} 원고를 쓴다.\n",
                                             encoding="utf-8")
        (dst / key / "review.md").write_text(f"<!-- 시험 -->\nPART={name} 검토\n", encoding="utf-8")
        (dst / key / "revise.md").write_text(f"<!-- 시험 -->\nPART={name} 재작성\n", encoding="utf-8")
    monkeypatch.setattr(template, "PROMPTS_DIR", dst)
    # 실제 결과보고 골격(결과보고 갈래)을 쓰지 않는다 — 기계만 시험. 실제 패키지를 먼저 가져와 둔다(그 뒤 가짜로 덮고,
    # 시험이 끝나면 monkeypatch가 실제 등록으로 되돌린다)
    ext.load_package("report")
    import importlib
    for modname in ("app.prompting.skeleton", "app.prompting.assembler", "app.prompting", "app.pipeline.context",
                    "app.pipeline.generate", "app.pipeline.api"):
        mod = importlib.import_module(modname)
        if hasattr(mod, "SKELETON_MODULES"):
            monkeypatch.setattr(mod, "SKELETON_MODULES",
                                tuple(k for k in mod.SKELETON_MODULES if k not in ("report", "report_summary")))
    for table in (ext.BLOCK_DATES, ext.CHECKS, ext.CHECK_FP, ext.SAVE_CHECK, ext.EXTRA_AMOUNTS, ext.EXTRA_DATES):
        monkeypatch.setitem(table, "report", lambda *a, **k: [] if table is not ext.CHECK_FP else None)
    for key in ("report", "report_summary"):
        monkeypatch.setitem(STAGES, key, frozenset({"draft", "review", "rewrite"}))
    monkeypatch.setitem(ext.FACTS, "report", fake_facts)
    monkeypatch.setitem(ext.VALUES, "report", fake_values)
    monkeypatch.setitem(ext.SECTIONS, "report", lambda event, inp, *, part, facts, options: {f"part:{part}"})
    monkeypatch.setitem(ext.FACT_PROSE, "report", fake_prose)
    monkeypatch.setitem(ext.ARTIFACT_FACT_KEYS, "report", {"plan": "@fact:plan", "@roster": "@fact:attendance"})
    monkeypatch.setitem(ext.BLOCKS, "report", fake_blocks)
    monkeypatch.setitem(ext.CODE_PARTS, ("report", "approval_body"), fake_approval)
    monkeypatch.setitem(ext.EXTRA_PEOPLE, "report", lambda e, f: [fake_facts(e, f, None)["checked_in"]])
    return dst


def script_report(env, main: str = MAIN_BODY, summary: str = SUMMARY_BODY):
    env.script[("report", "draft")] = lambda req: summary if part_of(req) == "summary" else main
    env.script[("report", "review")] = APPROVED


async def new_report(env, profile: str = "사업단", **inputs) -> tuple[str, Path]:
    eid = await env.create_event(SHARING)
    r = await env.client.put(f"/api/events/{eid}/docs/report/inputs", json={"profile": profile, **inputs})
    assert r.status_code == 200, r.text
    folder = next(env.root.iterdir())
    write_facts(folder)
    return eid, folder


# ---- 한 작업 안에서 part 차례로 ------------------------------------------------------------------

async def test_two_ai_parts_in_one_job_main_then_summary(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "사업단")      # 사업단 = summary + main(질문 7)
    done = await env.run(eid, "report")
    drafts = [part_of(c[2]) for c in env.calls("report", "draft")]
    reviews = [part_of(c[2]) for c in env.calls("report", "review")]
    assert drafts == ["main", "summary"] and reviews == ["main", "summary"]   # main → summary 차례
    assert done["state"] == "done"
    main = await env.doc(eid, "report")
    summ = await env.doc(eid, "report", "summary")
    assert "〔" not in main["markdown"] and "| 출석 | 30명 |" in main["markdown"]
    assert "| 출석 | 30명 |" in summ["markdown"] and "요약 서술" in summ["markdown"]
    meta = ds.read_meta(folder, "report")
    st = meta.parts["summary"]
    assert st.own_meta and st.generation_id == meta.latest_generation
    assert set(st.block_hashes) == {"표:진행"} and set(meta.block_hashes) == {"표:개요"}
    assert st.prose_hashes["@fact:attendance"] == meta.prose_hashes["@fact:attendance"]
    assert st.artifact_hashes == meta.artifact_hashes      # 같은 작업 — 같은 판정 근거
    assert "approval_body" not in meta.parts               # 사업단은 기안 본문을 켜지 않는다
    assert not summ["user_edited"] and not summ["has_newer_generation"]


async def test_part_summary_only_regenerates_summary(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await env.run(eid, "report")
    meta0 = ds.read_meta(folder, "report")
    main0 = ds.read_part(folder, "report").sha256
    env.log.clear()
    script_report(env, summary=SUMMARY_BODY.replace("요약 서술을 적음", "다시 쓴 요약 서술을 적음"))
    await env.run(eid, "report", {"part": "summary"})
    assert [part_of(c[2]) for c in env.calls("report", "draft")] == ["summary"]
    meta1 = ds.read_meta(folder, "report")
    assert ds.read_part(folder, "report").sha256 == main0                      # main 원고 그대로
    assert meta1.generated_sha256 == meta0.generated_sha256 and meta1.block_hashes == meta0.block_hashes
    assert meta1.latest_part_sha["main"] == meta0.latest_part_sha["main"]      # main '새 초안' 표시도 그대로
    assert "다시 쓴 요약" in ds.read_part(folder, "report", "summary").text
    assert meta1.parts["summary"].generation_id == meta1.latest_generation != meta0.latest_generation
    gen1 = meta1.generations[-1]
    assert gen1.sha256 == ""                                                   # main 없는 생성본
    with pytest.raises(ds.DocNotFound):
        ds.read_generation(folder, "report", gen1.id)
    # 그 생성본을 다시 채택해도 main은 건드리지 않는다
    ds.adopt_generation(await _event(env, eid), folder, "report", gen1.id)
    assert ds.read_part(folder, "report").sha256 == main0


async def _event(env, eid):
    from app.events.store import EventStore
    return EventStore(env.root).get(eid)[0]


async def test_basic_profile_summary_and_code_approval_without_main(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "기본")       # 기본 = summary + approval_body(상세 꺼 둠)
    await env.run(eid, "report")
    assert [part_of(c[2]) for c in env.calls("report", "draft")] == ["summary"]
    assert ds.read_part(folder, "report").sha256 is None                  # 상세(main) 원고 없음
    ab = ds.read_part(folder, "report", "approval_body").text
    assert ab == fake_approval(type("C", (), {"event": await _event(env, eid),
                                              "report_facts": fake_facts(None, folder, None)})())
    view = await env.doc(eid, "report", "approval_body")
    assert view["markdown"] == ab and not view["user_edited"]
    meta = ds.read_meta(folder, "report")
    assert meta.parts["approval_body"].own_meta is False and meta.parts["summary"].own_meta


async def test_approval_only_profile_needs_no_ai(env, fake_report):
    eid, folder = await new_report(env, "기본", parts=["approval_body"])
    await env.run(eid, "report")
    assert env.calls("report") == []
    assert "1. 출석: 30명" in ds.read_part(folder, "report", "approval_body").text


async def test_part_requests_are_checked(env, fake_report):
    script_report(env)
    eid, _ = await new_report(env, "사업단")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json={"part": "summary"})
    assert r.status_code == 422
    r = await env.client.post(f"/api/events/{eid}/docs/report/generate", json={"part": "approval_body"})
    assert r.status_code == 422                       # 계약: AI part만(main·summary)


async def test_part_order_comes_from_registry_not_inputs(env, fake_report):
    script_report(env)
    eid, _ = await new_report(env, "사업단", parts=["summary", "main"])
    await env.run(eid, "report")
    assert [part_of(c[2]) for c in env.calls("report", "draft")] == ["main", "summary"]


# ---- part별 바뀜·표 다시 채우기 ------------------------------------------------------------------

async def test_summary_block_stale_and_part_refill(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await env.run(eid, "report")
    write_facts(folder, checked_in=31)       # 표에만 쓰이는 값이 바뀜
    summ = await env.doc(eid, "report", "summary")
    main = await env.doc(eid, "report")
    assert any("진행표" in s for s in change_texts(summ)) and not any("개요 표" in s for s in change_texts(summ))
    assert any("개요 표" in s for s in change_texts(main))
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={"part": "summary"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["saved"] and body["replaced"] == ["표:진행"]
    assert "| 출석 | 31명 |" in body["doc"]["markdown"] and not body["doc"]["user_edited"]
    assert not any("진행표" in s for s in change_texts(body["doc"]))
    # main은 그대로 오래됨(part 단위)
    main = await env.doc(eid, "report")
    assert any("개요 표" in s for s in change_texts(main)) and "| 출석 | 30명 |" in main["markdown"]
    meta = ds.read_meta(folder, "report")
    assert meta.parts["summary"].refilled_sha256 == ds.read_part(folder, "report", "summary").sha256


async def test_refill_approval_body_part_rebuilds_code_text(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "기본")
    await env.run(eid, "report")
    write_facts(folder, checked_in=33)
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={"part": "approval_body"})
    assert r.status_code == 200, r.text
    assert r.json()["parts_saved"] == ["approval_body"]
    assert "33명" in ds.read_part(folder, "report", "approval_body").text
    # 사람이 고친 기안 본문은 확인을 받는다
    disk = ds.read_part(folder, "report", "approval_body")
    ev = await _event(env, eid)
    ds.save_doc(ev, folder, "report", disk.text + "\n덧붙임\n", disk.sha256, part="approval_body")
    write_facts(folder, checked_in=34)
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={"part": "approval_body"})
    assert r.json()["needs_confirm"] == ["approval_body"] and not r.json()["saved"]
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill",
                              json={"part": "approval_body", "confirm": True})
    assert r.json()["saved"] and "34명" in ds.read_part(folder, "report", "approval_body").text


async def _plan_doc(env, eid: str, text: str) -> None:
    cur = await env.doc(eid, "plan")
    r = await env.client.put(f"/api/events/{eid}/docs/plan", json={"markdown": text, "base_sha256": cur["sha256"]})
    assert r.status_code == 200, r.text


async def test_artifact_change_resolved_when_fact_prose_same(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 첫 판\n")
    await env.run(eid, "report")
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 둘째 판(표에만 영향)\n")
    main = await env.doc(eid, "report")
    assert any("계획서" in s and "바뀜" in s for s in change_texts(main))
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={})
    assert r.status_code == 200, r.text
    assert r.json()["cleared_artifacts"] == ["plan"]
    assert not any("계획서" in s and "바뀜" in s for s in change_texts(r.json()["doc"]))
    # summary는 자기 판정 근거 — 아직 남아 있다가 그 part를 다시 채우면 꺼진다
    summ = await env.doc(eid, "report", "summary")
    assert any("계획서" in s and "바뀜" in s for s in change_texts(summ))
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={"part": "summary"})
    assert r.json()["cleared_artifacts"] == ["plan"]


async def test_artifact_change_kept_when_fact_prose_changed(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 첫 판\n")
    await env.run(eid, "report")
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 둘째 판(서술에도 영향)\n")
    write_facts(folder, plan_note="계획 요지가 바뀜")      # AI에 간 사실도 바뀜 → 서술도 낡음
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={})
    assert r.json()["cleared_artifacts"] == []
    assert any("계획서" in s and "바뀜" in s for s in change_texts(r.json()["doc"]))


async def test_old_meta_without_fact_keys_is_not_resolved(env, fake_report, monkeypatch):
    monkeypatch.setitem(ext.FACT_PROSE, "report", lambda facts, part: {})   # 옛 meta 흉내(@fact 없음)
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 첫 판\n")
    await env.run(eid, "report")
    assert not any(k.startswith("@fact:") for k in ds.read_meta(folder, "report").prose_hashes)
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 둘째 판\n")
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={})
    assert r.json()["cleared_artifacts"] == []


def test_roster_change_resolved_by_fact_key(tmp_path, fake_report):
    """'@roster'도 같은 규칙: '@fact:attendance'가 같으면 지금 HMAC으로 끈다(refillable — 표 다시 채우기가 쓰는 판정)."""
    from app.changes import doc as ch_doc
    from app.contracts import Attendee, RosterFile
    from app.roster import hashing
    from app.roster import store as rs

    roster = RosterFile(attendees=[Attendee(id="a_1", name="가상01", category="참석자")])
    rs.ensure_salt(tmp_path)
    facts = {"checked_in": 30, "note": "가", "plan_note": "나"}
    meta = ds.DocMeta(module_id="report", created_at="2026-12-05T10:00:00+09:00", files=[],
                      field_hashes={"@roster": "old"}, prose_hashes=fake_prose(facts, "main"))
    now = hashing.module_hashes(tmp_path, "report", roster)["@roster"]
    assert ch_doc.refillable(None, tmp_path, meta, "report", facts=facts, roster=roster) == {"@roster": now}
    changed = {**facts, "note": "달라짐"}
    assert ch_doc.refillable(None, tmp_path, meta, "report", facts=changed, roster=roster) == {}


# ---- 재작성 회귀(summary) ---------------------------------------------------------------------

async def test_summary_rewrite_worse_is_archived_and_draft_kept(env, fake_report):
    script_report(env)
    env.script[("report", "review")] = lambda req: NOT_APPROVED if part_of(req) == "summary" else APPROVED
    env.script[("report", "rewrite")] = lambda req: "# 요약\n\nㅇ 표식을 잃은 재작성본\n"
    eid, folder = await new_report(env, "사업단")
    done = await env.run(eid, "report")
    assert "요약 서술을 적음" in ds.read_part(folder, "report", "summary").text
    meta = ds.read_meta(folder, "report")
    st = meta.parts["summary"]
    assert st.rewrite_rounds == 1 and st.rejected_rewrite and st.review   # 검토 기록은 part 자리에
    archived = [g for g in meta.generations if g.rejected_rewrite]
    assert archived and archived[-1].sha256 == ""                        # main 없는 보관본
    assert "표식을 잃은" in ds.read_generation(folder, "report", archived[-1].id, "summary")
    view = await env.doc(eid, "report", "summary")
    assert view["review"] and view["review"][0]["comment"]
    assert done["state"] == "done"


# ---- 사용자 저장·채택 ----------------------------------------------------------------------------

async def test_user_edit_summary_kept_on_regeneration_and_preserved_on_replace(env, fake_report):
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await env.run(eid, "report")
    cur = await env.doc(eid, "report", "summary")
    r = await env.client.put(f"/api/events/{eid}/docs/report", params={"part": "summary"},
                             json={"markdown": cur["markdown"] + "\nㅇ 사람이 더함\n", "base_sha256": cur["sha256"]})
    assert r.status_code == 200 and r.json()["user_edited"]
    script_report(env, summary=SUMMARY_BODY.replace("요약 서술을 적음", "새 요약 서술을 적음"))
    await env.run(eid, "report", {"part": "summary"})
    view = await env.doc(eid, "report", "summary")
    assert "사람이 더함" in view["markdown"] and view["has_newer_generation"]   # 고친 원고 보호
    await env.run(eid, "report", {"part": "summary", "replace_current": True})
    meta = ds.read_meta(folder, "report")
    users = [g for g in meta.generations if g.kind == "user"]
    assert users and "사람이 더함" in ds.read_generation(folder, "report", users[-1].id, "summary")
    assert meta.parts["summary"].own_meta and meta.parts["summary"].block_hashes   # 판정 근거 유지


# ---- 검사 이음매 ---------------------------------------------------------------------------------

def _event_obj(capacity=40):
    from app.events.schema import Event
    data = {**SHARING, "id": "ev_aaaaaaaa", "schema_version": 2,
            "audience": {**SHARING["audience"], "capacity": capacity}}
    data.setdefault("created_at", "2026-11-02T10:00:00+09:00")
    data.setdefault("updated_at", "2026-11-02T10:00:00+09:00")
    return Event.model_validate(data)


def _people(found) -> list:
    return [f for f in found if f.kind in ("인원", "어림 인원")]


def test_check_document_extra_people():
    ev = _event_obj()
    opts = CheckOptions(required_facts=[], check_format_rules=False)
    md = "# 결과\n\nㅇ 참석 인원 30명\n"
    found = _people(check_document(md, ev, opts))
    assert [f.kind for f in found] == ["인원"] and found[0].message == "문서의 인원 30명이 행사 정원 40명과 다릅니다."
    assert _people(check_document(md, ev, opts, extra_people=[30])) == []
    found = _people(check_document(md, ev, opts, extra_people=[28, 31]))
    assert found and "28명, 31명, 40명" in found[0].message
    from app.contracts import BundleOptions
    approx = "# 결과\n\nㅇ 약 30명 참석\n"
    assert [f.kind for f in _people(check_document(approx, ev, opts, bundle=BundleOptions()))] == ["어림 인원"]
    assert _people(check_document(approx, ev, opts, bundle=BundleOptions(), extra_people=[30])) == []
    # 정원이 없어도 허용 인원이 있으면 대조한다
    ev2 = _event_obj(capacity=None)
    assert _people(check_document(md, ev2, opts)) == []
    assert [f.kind for f in _people(check_document(md, ev2, opts, extra_people=[25]))] == ["인원"]


def test_module_check_extra_amounts():
    from app.checks.module_check import check_module_document
    ev = _event_obj()
    md = "# 결과\n\nㅇ 집행액 123,000원\n"
    base = [f.kind for f in check_module_document("plan", md, ev, {})]
    with_amt = [f.kind for f in check_module_document("plan", md, ev, {}, extra_amounts=[123000])]
    assert "금액" in base and "금액" not in with_amt


def test_fingerprint_includes_extra_people_and_amounts_only_when_present(tmp_path, monkeypatch):
    ev = _event_obj()
    ext.load_package("report")   # 실제 결과보고 등록(결과보고 갈래)을 시험 값으로 덮는다
    monkeypatch.setitem(ext.EXTRA_AMOUNTS, "report", lambda e, f: [])
    monkeypatch.setitem(ext.CHECK_FP, "report", lambda e, f: None)
    monkeypatch.setitem(ext.EXTRA_PEOPLE, "report", lambda e, f: [])
    fp0 = ds.check_fingerprint(ev, tmp_path, "report")                # 비면 지문 그대로(1~6단계 지문 불변)
    monkeypatch.setitem(ext.EXTRA_PEOPLE, "report", lambda e, f: [30])
    fp1 = ds.check_fingerprint(ev, tmp_path, "report")
    monkeypatch.setitem(ext.EXTRA_PEOPLE, "report", lambda e, f: [31])
    fp2 = ds.check_fingerprint(ev, tmp_path, "report")
    monkeypatch.setitem(ext.EXTRA_AMOUNTS, "report", lambda e, f: [500000])
    fp3 = ds.check_fingerprint(ev, tmp_path, "report")
    assert len({fp0, fp1, fp2, fp3}) == 4
    # 훅이 실패해도 지문·검사는 돈다(허용 값만 빠짐)
    monkeypatch.setitem(ext.EXTRA_PEOPLE, "report", lambda e, f: 1 / 0)
    assert ds.extra_people(ev, tmp_path, "report") == []
    # ds 훅을 등록하면 그것이 이긴다
    monkeypatch.setattr(ds, "EXTRA_PEOPLE", lambda e, f, m: [7, 7, None])
    assert ds.extra_people(ev, tmp_path, "report") == [7]
    # 다른 모듈의 지문은 확장 표와 무관
    monkeypatch.setattr(ds, "EXTRA_PEOPLE", None)
    assert ds.check_fingerprint(ev, tmp_path, "plan") == ds.check_fingerprint(ev, tmp_path, "plan")


def test_default_checker_uses_extra_people_and_folder_dates(tmp_path, monkeypatch):
    ev = _event_obj()
    md = "# 2026 가상 연구성과 공유회 결과보고\n\nㅇ 참석 인원 30명\nㅇ 만족도 마감 2026. 12. 15.\n"
    before = {f.kind for f in ds.default_checker(ev, tmp_path, "report", ds.MAIN, md)}
    assert "인원" in before
    monkeypatch.setitem(ext.EXTRA_PEOPLE, "report", lambda e, f: [30])
    monkeypatch.setitem(ext.EXTRA_DATES, "report", lambda e, f: [date(2026, 12, 15)])
    after = ds.default_checker(ev, tmp_path, "report", ds.MAIN, md)
    assert "인원" not in {f.kind for f in after}
    assert not any("12. 15" in (f.excerpt or "") for f in after)
    assert "2026-12-15" in json.dumps(ds._extra_dates(ev, tmp_path, "report"), default=str)


def test_fact_dates_has_report_and_hooks_register_report_blocks(env):
    from app.changes import doc as ch_doc
    from app.modules import registry
    assert "report" in registry.FACT_DATES and "report" in hooks.DOC_MODULES
    assert "report" in ch_doc.BLOCK_HASHERS


# ---- 확장 지점 ------------------------------------------------------------------------------------

def test_ext_lookup_without_package_is_none(monkeypatch):
    monkeypatch.setitem(ext.PACKAGES, "zz_fake", "app.zz_not_a_package")
    assert ext.lookup(ext.VALUES, "zz_fake") is None
    assert ext.lookup(ext.CODE_PARTS, ("zz_fake", "approval_body")) is None
    assert ext.lookup(ext.VALUES, "plan") is None


def test_ext_lookup_imports_package_once(tmp_path, monkeypatch):
    pkg = tmp_path / "zz_extpkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from app.pipeline import ext\next.VALUES['zz_mod'] = lambda *a, **k: ({}, [])\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(ext.PACKAGES, "zz_mod", "zz_extpkg")
    try:
        assert ext.lookup(ext.VALUES, "zz_mod") is not None
    finally:
        ext.VALUES.pop("zz_mod", None)


def test_plan_parts_by_request_and_profile(fake_report):
    """part='summary'면 그 part 하나, 프로필 국가R&D는 main + 코드 기안 본문, 켠 part가 없으면 422."""
    from app.contracts import ReportInputs
    req = GenerateRequest(part="summary")
    ai, code = gen.plan_parts(type("C", (), {"module_id": "report", "inputs": ReportInputs()})(), req)
    assert (ai, code) == (["summary"], [])
    ai, code = gen.plan_parts(type("C", (), {"module_id": "report",
                                             "inputs": ReportInputs(profile="국가R&D")})(), GenerateRequest())
    assert (ai, code) == (["main"], ["approval_body"])
    with pytest.raises(gen.PipelineError):
        gen.plan_parts(type("C", (), {"module_id": "report", "inputs": ReportInputs(parts=[])})(),
                       GenerateRequest())


# ---- 내보내기 -------------------------------------------------------------------------------------

async def test_export_summary_role_pages_and_warning(env, fake_report, monkeypatch):
    script_report(env)
    eid, folder = await new_report(env, "사업단")
    await env.run(eid, "report")
    seen = []

    def fake_export(markdown, out_dir, opts, node_path=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        seen.append((opts.stem, opts.title, opts.approval_body is not None))
        files = []
        for fmt in ("hwpx", "pdf"):
            p = out_dir / f"{opts.stem}.{fmt}"
            p.write_bytes(b"x")
            files.append(ExportedFile(fmt, "main", p))
        pages = 2 if opts.stem.endswith("_summary") else 4
        return ExportResult(files=files, kordoc_version="4.24.80", pages=pages)

    monkeypatch.setattr(export_mod, "EXPORT_FN", fake_export)
    r = await env.client.post(f"/api/events/{eid}/docs/report/export", json={})
    assert r.status_code == 202, r.text
    await env.wait(r.json()["id"])
    assert [s[0] for s in seen] == ["report_1", "report_1_summary"]
    assert seen[1][1].endswith("(요약)")
    meta = ds.read_meta(folder, "report")
    by = {(e.format, e.role): e for e in meta.exports}
    assert by[("pdf", "main")].pages == 4 and by[("pdf", "summary")].pages == 2
    assert any("요약 쪽수" in w for w in by[("pdf", "summary")].warnings)
    assert not any("요약 쪽수" in w for w in by[("pdf", "main")].warnings)
    assert by[("hwpx", "summary")].from_sha256 == ds.read_part(folder, "report", "summary").sha256
    # 요약을 고치면 요약 내보내기만 오래됨
    cur = await env.doc(eid, "report", "summary")
    await env.client.put(f"/api/events/{eid}/docs/report", params={"part": "summary"},
                         json={"markdown": cur["markdown"] + "\nㅇ 덧붙임\n", "base_sha256": cur["sha256"]})
    labels = change_texts((await env.doc(eid, "report", "summary")))
    assert any(s.startswith("내보낸 파일 오래됨(") and "1장 요약 PDF" in s for s in labels)
    assert not any("(PDF" in s or ", PDF" in s for s in labels)


async def test_export_without_main_uses_summary_and_approval(env, fake_report, monkeypatch):
    script_report(env)
    eid, folder = await new_report(env, "기본")
    await env.run(eid, "report")
    seen = []

    def fake_export(markdown, out_dir, opts, node_path=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        seen.append(opts.stem)
        p = out_dir / f"{opts.stem}.hwpx"
        p.write_bytes(b"x")
        files = [ExportedFile("hwpx", "main", p)]
        if opts.approval_body is not None:
            t = out_dir / f"{opts.stem}_approval.txt"
            t.write_text(opts.approval_body, encoding="utf-8")
            files.append(ExportedFile("txt", "approval_body", t))
        return ExportResult(files=files, kordoc_version="4.24.80")

    monkeypatch.setattr(export_mod, "EXPORT_FN", fake_export)
    r = await env.client.post(f"/api/events/{eid}/docs/report/export", json={"formats": ["hwpx"]})
    await env.wait(r.json()["id"])
    assert seen == ["report_1_summary"]
    roles = {(e.format, e.role) for e in ds.read_meta(folder, "report").exports}
    assert roles == {("hwpx", "summary"), ("txt", "approval_body")}


# ---- 1~6단계 회귀(같은 기계) ---------------------------------------------------------------------

async def test_plan_still_one_main_part_with_approval_body(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    folder = next(env.root.iterdir())
    meta = ds.read_meta(folder, "plan")
    assert set(meta.parts) == {"approval_body"} and not meta.parts["approval_body"].own_meta
    assert meta.generations[-1].sha256 == meta.generated_sha256
    assert ds.read_part(folder, "plan", "approval_body").sha256 is not None
    assert all(not c[2].system.startswith("PART=") for c in env.calls("plan"))
