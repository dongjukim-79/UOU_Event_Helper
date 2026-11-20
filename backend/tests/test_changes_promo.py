"""바뀜 항목 — 홍보물(포스터·현수막·배너·안내 표시판·진행 슬라이드)(docs/changes-design.md 11장).

공개 인터페이스(app.changes.changes·changes_all, 화면 응답, API)만 거친다. AI는 대본 공급자, 렌더는 가짜다.
완료 기준 장면 (a) 포스터·(c) 현수막·(d) 카드 == 화면 띠. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from app import changes as ch
from app import settings as settings_mod
from app.contracts import PromoExport, PromoFormatResult, PromoMeta, SignageInputs
from app.events.artifacts import _hash_value, list_artifacts
from app.events.store import EventStore
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.promo import banner as bn
from app.promo import store as ps
from promo_poster_support import GOOD, fake_checker, good_inputs, install, make_event, onprem_settings
from tests.test_stage4_poster_api import EVENT, INPUTS, _fake_render, mem_keyring  # noqa: F401 — 픽스처

TOKEN = "test-token-0123456789"
P_INPUTS = {**INPUTS, "formats": ["a4_p"]}          # 출력 판형 하나(A4 세로) — 출력 한 번이 입력의 판형을 모두 덮는다
BASE = "http://127.0.0.1:8765"
PROMO = ["poster", "banner", "signage", "slides"]
ITEMS = {"items": [
    {"id": "a", "kind": "가로 현수막", "w_mm": 5000, "h_mm": 900, "place": "가상관 정문"},
    {"id": "b", "kind": "세로 현수막", "w_mm": 700, "h_mm": 4000, "place": "가상관 로비"},
    {"id": "c", "kind": "X배너", "w_mm": 600, "h_mm": 1800, "place": "가상관 입구"},
]}
OWN_HTML = (
    "<style>:root{--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:bar}"
    "main{display:grid}</style>"
    '<main data-role="poster"><p data-role="eyebrow">가상 품목 시안</p>'
    '<h1 data-role="title"><span data-em>{{행사명}}</span></h1>'
    '<div data-role="facts">{{일시}} {{장소}} {{주최}}</div><div data-slot="logo"></div></main>'
)


@pytest.fixture(autouse=True)
def open_modules(monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", ",".join(PROMO))


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    s = onprem_settings()
    s.events_root = str(root)
    settings_mod.save(s, cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 20)
    a.state.events_root = root
    a.state.promo_checker = fake_checker()
    return a


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app) -> tuple[str, Path]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    return r.json()["event"]["id"], next(p for p in app.state.events_root.iterdir() if p.is_dir())


async def _edit_event(client, eid: str, **upd) -> None:
    ev = (await client.get(f"/api/events/{eid}")).json()["event"]
    data = {k: ev[k] for k in ("title", "kind", "purpose", "summary", "starts_at", "ends_at", "venue", "audience",
                               "organizer", "program", "budget", "template_bundle", "modules", "notes")}
    data.update(upd)
    r = await client.put(f"/api/events/{eid}", json={"revision": ev["revision"], "data": data})
    assert r.status_code == 200, r.text


async def _card(client, eid: str, module: str) -> dict:
    cards = (await client.get(f"/api/events/{eid}/artifacts")).json()
    return next(c["changes"] for c in cards if c["module_id"] == module)


def _texts(changes) -> list[str]:
    items = changes["items"] if isinstance(changes, dict) else [i.model_dump() for i in changes.items]
    return [i["text"] for i in items]


async def _drain_ok(client, app, r) -> None:
    assert r.status_code == 202, r.text
    await manager_for(app).drain(timeout=20)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done


# ---- (a) 포스터 --------------------------------------------------------------------------------

async def _poster(client, app, monkeypatch) -> tuple[str, Path, list[str]]:
    eid, folder = await _event(client, app)
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=P_INPUTS)).status_code == 200
    install(monkeypatch, [GOOD, GOOD])
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/variants", json={}))
    vids = [v["id"] for v in (await client.get(f"/api/events/{eid}/promo/poster")).json()["variants"]]
    assert (await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})).status_code == 200
    app.state.promo_render = _fake_render([])
    return eid, folder, vids


async def _poster_view(client, eid: str) -> dict:
    return (await client.get(f"/api/events/{eid}/promo/poster")).json()


async def test_poster_title_change_same_on_card_and_band_and_reprint_clears(client, app, monkeypatch):
    eid, folder, vids = await _poster(client, app, monkeypatch)
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []

    await _edit_event(client, eid, title="가상 AI 활용 사례 공유회(변경)")
    v = await _poster_view(client, eid)
    assert _texts(v["changes"]) == ["기본정보 바뀜(행사명)"]
    assert v["changes"]["remedies"] == ["reprint"] and v["changes"]["items"][0]["remedy"] == "reprint"
    assert await _card(client, eid, "poster") == v["changes"]                  # (d) 카드 == 띠
    assert "stale" not in v                                                    # 옛 칸(PromoStale)은 없다

    # 띠 처방 [다시 출력] = 출력 작업 → 항목이 꺼진다
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []
    assert (await _card(client, eid, "poster"))["items"] == []


async def test_poster_ai_only_inputs_and_html_edit(client, app, monkeypatch):
    eid, folder, vids = await _poster(client, app, monkeypatch)
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    # 머리 문구는 다음 시안의 AI 입력 — 지금 출력물을 바꾸지 않는다
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs", json={**P_INPUTS, "headline": "가상 머리 문구"})
    assert r.status_code == 200, r.text
    assert (await _poster_view(client, eid))["changes"]["items"] == []
    # 출력에 찍히는 칸(문의처)은 문서별 입력
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs",
                         json={**P_INPUTS, "headline": "가상 머리 문구", "contact": "교무처 052-000-0001"})
    assert _texts((await _poster_view(client, eid))["changes"]) == ["문서별 입력 바뀜"]
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []

    # 대표 HTML을 고치면 그 판형 파일만 오래됨
    v = await _poster_view(client, eid)
    html = ps.read_current(folder, "poster").replace("지금 신청하세요", "가상 신청 안내")
    r = await client.put(f"/api/events/{eid}/promo/poster/current", json={"base_sha256": v["current_sha256"], "html": html})
    assert r.status_code == 200, r.text
    v = await _poster_view(client, eid)
    assert _texts(v["changes"]) == ["내보낸 파일 오래됨(A4 세로)"] and v["changes"]["remedies"] == ["reprint"]
    assert await _card(client, eid, "poster") == v["changes"]
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []

    # 판형 고정 시안이면 그 시안 해시로 잰다(대표 현재본이 아니라)
    meta = ps.read_meta(folder, "poster")
    ps.write_meta(folder, meta.model_copy(update={"format_variants": {"a4_p": vids[1]}}))
    assert _texts((await _poster_view(client, eid))["changes"]) == ["내보낸 파일 오래됨(A4 세로)"]
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []


def _render_outputs():
    """고른 형식(outputs)만 내는 가짜 렌더(test_stage4_poster_api._fake_render는 형식을 가리지 않는다)."""
    from app.promo import convert as cv

    def render(plans, tmp, *, settings, outputs, event, facts, cancel, browser=None):
        files, results = {}, []
        for p in plans:
            for kind in ("pdf", "png"):
                if kind in outputs:
                    f = tmp / f"{p.format_id}.{kind}"
                    f.write_bytes(b"%PDF fake" if kind == "pdf" else b"\x89PNG fake")
                    files[f] = (kind, p.format_id, "f" * 64, 1.0)
            results.append(PromoFormatResult(format_id=p.format_id, frame=p.built.fmt.frame, font_sha256="f" * 64,
                                             source_sha256=p.source_sha256, fit_steps=0, fs_scale=1.0))
        return cv.RenderOutcome(results=results, findings=[], files=files, plans=plans)
    return render


async def test_poster_partial_render_keeps_items_until_every_format_is_reprinted(client, app, monkeypatch):
    """[미리보기 다시 렌더](A4 PNG만)·판형 하나만 출력하면 다른 판형·형식 파일은 바뀌기 전 사실을 담고 있다 —
    항목이 꺼지면 안 된다(검토 2026-11-19). 입력의 출력 판형을 PNG·PDF로 모두 낸 출력만 근거를 새로 찍는다."""
    eid, folder, vids = await _poster(client, app, monkeypatch)
    app.state.promo_render = _render_outputs()
    two = {**P_INPUTS, "formats": ["a4_p", "a3_p"]}
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=two)).status_code == 200
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []

    await _edit_event(client, eid, title="가상 AI 활용 사례 공유회(변경)")
    for body in ({"formats": ["a4_p"], "outputs": ["png"]}, {"formats": ["a4_p"]}, {"outputs": ["png"]}):
        await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json=body))
        v = await _poster_view(client, eid)
        assert _texts(v["changes"]) == ["기본정보 바뀜(행사명)"], body
        assert await _card(client, eid, "poster") == v["changes"]
    # 띠 [다시 출력] = 입력의 출력 판형 전부 PNG·PDF
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render",
                                                   json={"formats": ["a4_p", "a3_p"], "outputs": ["png", "pdf"]}))
    assert (await _poster_view(client, eid))["changes"]["items"] == []


async def test_poster_format_override_makes_that_format_file_stale(client, app, monkeypatch):
    """판형별 문구 덮어쓰기는 그 판형 출력물을 바꾼다 — 판형의 지금 원고 = 원고 + 그 판형 덮어쓰기(검토 2026-11-19)."""
    eid, folder, vids = await _poster(client, app, monkeypatch)
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={}))
    v = await _poster_view(client, eid)
    assert v["changes"]["items"] == []
    last_png = [f for f in v["files"] if f.get("format") == "png" and f.get("format_id") == "a4_p"][-1]
    assert v["format_sources"]["a4_p"] == last_png["from_sha256"]                # 판형 카드 배지도 같은 값으로 잰다

    r = await client.put(f"/api/events/{eid}/promo/poster/formats/a4_p/overrides",
                         json={"roles": [{"role": "eyebrow", "index": 0, "text": "가상 덮어쓴 문구"}]})
    assert r.status_code == 200, r.text
    v = await _poster_view(client, eid)
    assert _texts(v["changes"]) == ["내보낸 파일 오래됨(A4 세로)"] and v["changes"]["remedies"] == ["reprint"]
    assert v["format_sources"]["a4_p"] != last_png["from_sha256"]
    assert await _card(client, eid, "poster") == v["changes"]
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={}))
    v = await _poster_view(client, eid)
    assert v["changes"]["items"] == []
    last_png = [f for f in v["files"] if f.get("format") == "png" and f.get("format_id") == "a4_p"][-1]
    assert v["format_sources"]["a4_p"] == last_png["from_sha256"]


def _poster_on_disk(tmp_path):
    store, event, folder = make_event(tmp_path / "ev")
    inputs = good_inputs()
    ps.write_inputs(folder, "poster", inputs)
    ps.current_path(folder, "poster").write_text("<main data-role=\"poster\"><p>가상</p></main>", encoding="utf-8")
    snap = ps.take_snapshot(event, folder, "poster")
    meta = ps.new_meta("poster").model_copy(update={
        "chosen_variant": "v_abcdef12", "field_hashes": dict(snap.field_hashes),
        "artifact_hashes": dict(snap.artifact_hashes)})
    ps.write_meta(folder, meta)
    return store, event, folder, inputs, meta


def test_poster_old_meta_summary_and_plan_are_not_changes(tmp_path):
    store, event, folder, inputs, meta = _poster_on_disk(tmp_path)
    assert ch.changes(event, folder, "poster").items == []
    # 옛 meta: '@inputs'가 입력 전체 해시(해시 방식을 바꾸기 전)면 입력을 안 바꿨으니 바뀜 아님
    old = {**meta.field_hashes, "@inputs": _hash_value(inputs.model_dump(mode="json")),
           "summary": "옛 요약 해시"}
    ps.write_meta(folder, meta.model_copy(update={"field_hashes": old, "artifact_hashes": {"plan": "옛 계획서"}}))
    plan = folder / "outputs" / "plan"
    plan.mkdir(parents=True)
    (plan / "document.md").write_text("# 가상 계획서\n", encoding="utf-8")
    moved = event.model_copy(update={"summary": "가상 요약을 고쳤다."})
    assert ch.changes(moved, folder, "poster").items == []                       # 요약·계획서는 포스터에 안 찍힘
    ps.write_meta(folder, meta)                                                  # 지금 방식 meta
    ps.write_inputs(folder, "poster", inputs.model_copy(update={"brief": "가상 행사 성격을 고쳤다"}))
    assert ch.changes(moved, folder, "poster").items == []                       # AI 입력
    ps.write_inputs(folder, "poster", inputs.model_copy(update={"apply_text": "가상 신청 안내 고침"}))
    c = ch.changes(moved, folder, "poster")
    assert _texts(c) == ["문서별 입력 바뀜"] and c.remedies == ["reprint"]


def test_poster_without_chosen_variant_or_meta_is_empty(tmp_path):
    store, event, folder, inputs, meta = _poster_on_disk(tmp_path)
    ps.write_meta(folder, meta.model_copy(update={"chosen_variant": None}))
    moved = event.model_copy(update={"title": "가상 행사명 고침"})
    assert ch.changes(moved, folder, "poster").items == []
    (ps.artifact_dir(folder, "poster") / "meta.json").write_text("{깨짐", encoding="utf-8")
    assert ch.changes(moved, folder, "poster").items == []


# ---- (c) 현수막·배너 -------------------------------------------------------------------------------

def _fake_banner_render(calls: list):
    from app.promo import render as R

    def render(event, folder, settings, targets, tmp, *, browser=None, cancel=None, font=None):
        calls.append([n for n, _ in targets])
        inputs = ps.read_inputs(folder, bn.MODULE)
        poster = ps.read_inputs(folder, "poster")
        order = bn.read_order(folder)
        out = []
        for n, it in targets:
            b = bn.build_item(event, folder, n, it, settings, inputs=inputs, poster=poster, order=order)
            fid = b.fmt.id
            pdf, png, txt = tmp / f"{fid}.pdf", tmp / f"{fid}.png", tmp / f"{fid}.txt"
            pdf.write_bytes(b"%PDF fake")
            png.write_bytes(b"\x89PNG fake")
            txt.write_text(bn.manuscript_text(b), encoding="utf-8")
            res = PromoFormatResult(format_id=fid, frame=b.fmt.frame, font_sha256="a" * 64,
                                    source_sha256=b.source.sha256, fit_steps=0, fs_scale=1.0)
            fr = R.FormatRender(result=res, raw={}, pixel=[], files={"pdf": pdf, "png": png})
            out.append(bn.ItemRender(built=b, render=fr, txt=txt))
        return out
    return render


@pytest.fixture
def banner_render(monkeypatch):
    from app.printing import fonts
    calls: list = []
    monkeypatch.setattr(bn, "render_items", _fake_banner_render(calls))
    monkeypatch.setattr(fonts, "resolve_vendor",
                        lambda s: fonts.FontChoice(label="가짜", faces=[], sha256="a" * 64, kind="pretendard"))
    return calls


async def _banner_view(client, eid: str) -> dict:
    return (await client.get(f"/api/events/{eid}/promo/banner")).json()


async def test_banner_one_item_file_stale_then_reprint_clears(client, app, banner_render):
    eid, folder = await _event(client, app)
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)).status_code == 200
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/banner/items/render", json={}))
    assert banner_render == [[1, 2, 3]]
    assert (await _banner_view(client, eid))["changes"]["items"] == []

    # 3번 품목만 시안 고정을 바꾼다 → 그 품목 한 줄만(기본정보·문서별 입력 없음)
    vdir = ps.artifact_dir(folder, bn.MODULE) / ps.VARIANTS_DIR
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "g_abcdef12.html").write_text(OWN_HTML, encoding="utf-8")
    bn.pin_item_variant(folder, "item_c", "g_abcdef12")
    v = await _banner_view(client, eid)
    assert _texts(v["changes"]) == ["내보낸 파일 오래됨(3번 품목)"] and v["changes"]["remedies"] == ["reprint"]
    assert await _card(client, eid, "banner") == v["changes"]
    # 검사 판은 까닭을 더 자세히, 끝말은 띠 단추와 같게
    msgs = [f["message"] for f in v["findings"] if f["message"].startswith("3번 품목 시안 파일")]
    assert msgs and msgs[0].endswith("다시 출력하세요.")

    # 띠 [다시 출력] = 시안 품목 전체 출력
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/banner/items/render", json={}))
    assert (await _banner_view(client, eid))["changes"]["items"] == []

    # 기본정보 바뀜과 품목 줄이 종류당 한 줄로 함께
    await _edit_event(client, eid, venue={"name": "가상관 202호", "kind": "강의실"})
    v = await _banner_view(client, eid)
    assert _texts(v["changes"]) == ["기본정보 바뀜(장소)", "내보낸 파일 오래됨(1번 품목, 2번 품목, 3번 품목)"]
    assert v["changes"]["remedies"] == ["reprint"]
    assert await _card(client, eid, "banner") == v["changes"]


async def test_banner_without_draft_items_has_no_items_to_reprint(client, app, banner_render):
    """시안 품목이 하나도 없으면 다시 낼 시안 파일이 없다 — 띠 [다시 출력]이 막히니 항목도 내지 않는다(검토 2026-11-19)."""
    eid, folder = await _event(client, app)
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)).status_code == 200
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/banner/items/render", json={}))
    only = {"items": [{"id": "p", "kind": "포토존", "w_mm": 2400, "h_mm": 2400, "place": "가상관 로비"}]}
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=only)).status_code == 200
    assert (await _banner_view(client, eid))["changes"]["items"] == []
    await _edit_event(client, eid, title="가상 AI 활용 사례 공유회(변경)")
    v = await _banner_view(client, eid)
    assert v["changes"]["items"] == [] and await _card(client, eid, "banner") == v["changes"]
    r = await client.post(f"/api/events/{eid}/promo/banner/items/render", json={})
    assert r.status_code == 422                                                   # 처리 함수도 없다
    # 시안 품목을 다시 넣으면 그동안의 바뀜이 다시 보인다
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)).status_code == 200
    assert "기본정보 바뀜(행사명)" in _texts((await _banner_view(client, eid))["changes"])


async def test_banner_borrows_only_printed_poster_inputs(client, app, banner_render):
    eid, folder = await _event(client, app)
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=INPUTS)).status_code == 200
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)).status_code == 200
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/banner/items/render", json={}))
    assert (await _banner_view(client, eid))["changes"]["items"] == []
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs", json={**INPUTS, "headline": "가상 머리 문구"})
    assert r.status_code == 200
    assert (await _banner_view(client, eid))["changes"]["items"] == []           # 포스터 머리 문구는 안 빌린다
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs", json={**INPUTS, "contact": "교무처 052-000-0009"})
    assert "문서별 입력 바뀜(포스터)" in _texts((await _banner_view(client, eid))["changes"])


# ---- 안내 표시판·진행 슬라이드 ------------------------------------------------------------------------

def test_signage_poster_change_is_prior_artifact_and_reprint_clears(tmp_path):
    from app.promo import signage as S
    from app.promo import signage_api
    from tests.test_stage4_signage import _fake_result, item, make_event as sign_event
    from tests.test_stage4_slides import put_poster

    ev = sign_event()
    folder = tmp_path
    put_poster(folder)
    inputs = SignageInputs(items=[item("a")])
    ps.write_inputs(folder, "signage", inputs)
    S.commit(ev, folder, _fake_result(folder / "t1", ev, inputs))
    assert ch.changes(ev, folder, "signage").items == []
    ps.current_path(folder, "poster").write_text("<main data-role=\"poster\"><p>가상 고침</p></main>", encoding="utf-8")
    c = ch.changes(ev, folder, "signage")
    assert _texts(c) == ["앞선 산출물 바뀜(포스터)"] and c.remedies == ["reprint"]
    assert signage_api.build_view(None, ev, folder).changes == c
    S.commit(ev, folder, _fake_result(folder / "t2", ev, inputs))
    assert ch.changes(ev, folder, "signage").items == []


def test_slides_poster_and_scenario_change_and_reprint_clears(tmp_path):
    from app.promo import slides as S
    from tests.test_stage4_slides import _commit, make, put_poster

    store, event, folder = make(tmp_path / "ev")
    put_poster(folder)
    _commit(store, event, folder, tmp_path)
    assert ch.changes(event, folder, "slides").items == []
    ps.current_path(folder, "poster").write_text("<main data-role=\"poster\"><p>가상 고침</p></main>", encoding="utf-8")
    sd = folder / "outputs" / "scenario"
    sd.mkdir(parents=True)
    (sd / "document.md").write_text("# 가상 시나리오\n개회\n", encoding="utf-8")
    c = ch.changes(event, folder, "slides")
    assert _texts(c) == ["앞선 산출물 바뀜(포스터, 행사 시나리오)"] and c.remedies == ["reprint"]
    assert S.build_view(event, folder).changes == c
    # (d) 행사 화면 카드
    card = next(a.changes for a in list_artifacts(event, folder) if a.module_id == "slides")
    assert card == c
    _commit(store, event, folder, tmp_path / "2")
    assert ch.changes(event, folder, "slides").items == []


# ---- (d) changes_all == 화면 응답 ---------------------------------------------------------------------

async def test_changes_all_matches_every_promo_screen(client, app, monkeypatch, banner_render):
    eid, folder, vids = await _poster(client, app, monkeypatch)
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]}))
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)).status_code == 200
    await _drain_ok(client, app, await client.post(f"/api/events/{eid}/promo/banner/items/render", json={}))
    await _edit_event(client, eid, title="가상 AI 활용 사례 공유회(변경)")
    event, name = EventStore(app.state.events_root).get(eid)
    got = ch.changes_all(event, folder, PROMO)
    for mod, path in (("poster", "poster"), ("banner", "banner"), ("signage", "signage"), ("slides", "slides/deck")):
        view = (await client.get(f"/api/events/{eid}/promo/{path}")).json()
        assert got[mod].model_dump(mode="json") == view["changes"], mod
    assert _texts(got["poster"]) == ["기본정보 바뀜(행사명)"]
    assert _texts(got["banner"])[0] == "기본정보 바뀜(행사명)"
    assert got["signage"].items == [] and got["slides"].items == []


def test_unused_meta_fields_do_not_break_judgment(tmp_path):
    """깨진 출력 기록·모르는 판형이 있어도 예외 없이 판정한다(판정은 데이터 예외를 밖으로 내지 않는다)."""
    store, event, folder, inputs, meta = _poster_on_disk(tmp_path)
    bad = PromoExport(format="png", format_id="없는판형", file="x.png", from_sha256="0", font_sha256="0",
                      at=meta.created_at)
    ps.write_meta(folder, meta.model_copy(update={"promo_exports": [bad]}))
    assert ch.changes(event, folder, "poster").items == []
    raw = json.loads((ps.artifact_dir(folder, "poster") / "meta.json").read_text(encoding="utf-8"))
    assert PromoMeta.model_validate(raw).promo_exports[0].format_id == "없는판형"
