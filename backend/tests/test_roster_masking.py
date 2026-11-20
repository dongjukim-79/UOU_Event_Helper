"""명단 이름 가림 연결(docs/stage3-design.md 2-5, 9장 '가림').

- mask_names·secret_values가 명단 이름(한글은 공백 없앤 형, 영문 원형)을 받는다.
- 호출처 다섯 곳(generate.py·budget.py·pipeline/api.py 두 곳·secret_values)이 모두 명단을 넘긴다.
- 외부 공급자 요청(추가 지침)에서 명단 이름이 가려지고, 띄어 쓴 이름('가 상 육' 꼴)도 가려진다.
- 이름 후보 확인에서 명단 이름은 다시 묻지 않는다. 검사 문구 지우기(scrub)도 띄어 쓴 이름을 지운다.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from app.contracts import Attendee, PrivateNames, RosterFile, Settings
from app.events.schema import Event
from app.pipeline.names import mask_names, scrub, secret_values
from app.roster import store as rs

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING


def change_texts(doc: dict) -> list[str]:
    """DocView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in doc["changes"]["items"]]

APP = Path(__file__).resolve().parents[1] / "app"
ROSTER = RosterFile(attendees=[
    Attendee(id="a_1", name="파타하", name_en="Pata Ha"),
    Attendee(id="a_2", name="가상육", phone="010-0000-0006"),
])


def _event() -> Event:
    return Event.model_validate({"id": "e_1", "title": "가상 행사", "kind": "공유회",
                                 "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
                                 "venue": {"name": "가상관", "kind": "강의실"},
                                 "created_at": "2026-11-01T09:00:00+09:00", "updated_at": "2026-11-01T09:00:00+09:00"})


def test_mask_names_includes_roster_names():
    ev, names = _event(), PrivateNames(mc="가상사회")
    base = mask_names(ev, names)
    assert "파타하" not in base
    got = mask_names(ev, names, ROSTER)
    assert {"파타하", "Pata Ha", "가상육", "가상사회"} <= set(got)
    assert len(got) == len(set(got))
    sv = secret_values(ev, names, Settings(), ROSTER)
    assert "파타하" in sv and "Pata Ha" in sv


def test_scrub_removes_spaced_names():
    out = scrub("명단 3행의 가 상 육 님 직위가 비었습니다. 파타하·Pata Ha 확인", ["가상육", "파타하", "Pata Ha"])
    assert "가 상 육" not in out and "파타하" not in out and "Pata Ha" not in out
    assert out.count("○○") == 3
    assert scrub("그대로", []) == "그대로"


def test_all_call_sites_pass_roster():
    """mask_names·secret_values를 부르는 곳은 모두 셋째 인자(명단)를 넘긴다 — 빠뜨리면 그 경로에 명단 이름이 안 들어간다."""
    found = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
                if fn in ("mask_names", "secret_values"):
                    want = 3 if fn == "mask_names" else 4
                    n = len(node.args) + len(node.keywords)
                    found.append((path.name, node.lineno, fn, n >= want))
    sites = [f for f in found if f[0] != "names.py" or f[2] == "mask_names"]
    assert len([f for f in sites if f[0] != "names.py"]) >= 5, found
    assert all(ok for *_, ok in found), [f for f in found if not f[3]]


def _texts(req) -> str:
    return "\n".join([req.system, *(m.content for m in req.messages), json.dumps(req.json_schema or {},
                                                                                  ensure_ascii=False)])


async def _folder(env, eid: str) -> Path:
    r = await env.client.get(f"/api/events/{eid}")
    return env.root / r.json()["folder"]


async def test_external_request_masks_roster_names_and_candidates_skip_them(env):
    env.settings(default_provider="claude")
    eid = await env.create_event(SHARING)
    folder = await _folder(env, eid)
    body = {"extra_instruction": "발표 소개는 파타하 교수, 이어서 가 상 육 팀장 순서로 한다"}
    # 명단 전: 이름 후보로 묻는다
    r = await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json=body)
    assert "파타하" in [c["name"] for c in r.json()["candidates"]]
    rs.write(eid, folder, ROSTER, 0)
    r = await env.client.post(f"/api/events/{eid}/docs/plan/mask-check", json=body)
    view = r.json()
    assert view["external"] and "파타하" not in [c["name"] for c in view["candidates"]]
    assert "파타하" in view["masked"]
    await env.run(eid, "plan", {**body, "names_confirmed": True})
    assert env.log
    for c in env.log:
        text = _texts(c[2])
        assert "파타하" not in text and "가 상 육" not in text and "가상육" not in text, c[:2]


async def test_corrupt_roster_blocks_generation(env):
    env.settings(default_provider="claude")
    eid = await env.create_event(SHARING)
    folder = await _folder(env, eid)
    from app import privacy
    p = privacy.roster_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{깨짐", encoding="utf-8")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json={"names_confirmed": True})
    assert r.status_code == 422 and "roster.json" in r.json()["error"]
    assert env.log == []


async def test_scenario_generation_records_roster_hash(env):
    eid = await env.create_event(SHARING)
    folder = await _folder(env, eid)
    rs.write(eid, folder, RosterFile(attendees=[Attendee(id="a_1", name="파타하", category="내빈", guest_no=1)]), 0)
    await env.run(eid, "scenario")
    from app.docs import store as ds
    meta = ds.read_meta(folder, "scenario")
    assert "@roster" in meta.field_hashes and "@roster:order" in meta.field_hashes
    doc = await env.doc(eid, "scenario")
    assert not any(label.startswith("명단 바뀜") for label in change_texts(doc))
    r = rs.read(folder)
    rs.write(eid, folder, r.model_copy(update={"attendees": [r.attendees[0].model_copy(update={"name": "파타카"})]}),
             r.revision)
    doc = await env.doc(eid, "scenario")
    assert "명단 바뀜" in change_texts(doc)
