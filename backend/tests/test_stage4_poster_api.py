"""4단계 포스터 API 시험(docs/stage4-design.md 7-2·9장 '화면 응답'). 라우터는 main.py에 아직 등록하지 않았으므로
시험 앱에 붙인다. AI는 대본 공급자, 렌더 검사·출력은 가짜를 넣는다(실제 렌더는 test_stage4_poster_render.py).
값은 모두 지어낸 것이다."""
from __future__ import annotations

import zipfile
from datetime import date
from io import BytesIO
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import PromoFormatResult
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.promo import convert as cv
from app.promo import poster_api
from app.promo import store as ps
from promo_poster_support import BAD, GOOD, VENUE, fake_checker, install, compat_settings

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "가상 AI 활용 사례 공유회", "kind": "공유회", "purpose": "사례 공유",
    "summary": "교직원이 생성형 AI 활용 사례를 나눈다.",
    "starts_at": "2026-12-10T14:00:00+09:00", "ends_at": "2026-12-10T17:00:00+09:00",
    "venue": {"name": VENUE, "kind": "강당"}, "audience": {"description": "교직원", "capacity": 120},
    "organizer": {"department": "교무처"},
    "program": [{"start": "14:00", "title": "개회"}, {"start": "14:20", "title": "사례 발표", "owner": "가상01"}],
}
INPUTS = {"brief": "교직원 생성형 AI 업무 활용 사례 공유", "brief_confirmed": True, "contact": "교무처 052-000-0000",
          "qr_url": "https://forms.gle/AbCdEfGh1234567", "variants": 2}


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def open_modules(monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "poster")


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    s = compat_settings()
    s.events_root = str(root)
    settings_mod.save(s, cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 20)
    # 4단계 라우터는 main.create_app이 SPA 폴백보다 먼저 등록한다(통합).
    a.state.events_root = root
    a.state.promo_checker = fake_checker()
    return a


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app) -> tuple[str, Path]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = next(p for p in app.state.events_root.iterdir() if p.is_dir())
    return eid, folder


async def _with_variants(client, app, monkeypatch, replies=None) -> tuple[str, Path, list[str]]:
    eid, folder = await _event(client, app)
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=INPUTS)).status_code == 200
    install(monkeypatch, replies or [GOOD, GOOD])
    r = await client.post(f"/api/events/{eid}/promo/poster/variants", json={})
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "promo"
    await manager_for(app).drain(timeout=20)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done
    view = (await client.get(f"/api/events/{eid}/promo/poster")).json()
    return eid, folder, [v["id"] for v in view["variants"]]


async def test_closed_module_404(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    assert (await client.get(f"/api/events/{eid}/promo/poster")).status_code == 404
    assert (await client.get("/api/promo/signatures?q=교무처")).status_code == 404


async def test_inputs_fill_signature_and_suggestion(client, app):
    eid, _ = await _event(client, app)
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs", json={"brief": "가"})
    assert r.status_code == 200 and r.json()["signature"]["matched"] in ("exact", "fallback")
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json={"formats": ["a9"]})).status_code == 422
    s = (await client.get(f"/api/events/{eid}/promo/poster/brief-suggestion")).json()
    assert s["brief"].startswith("공유회") and VENUE not in s["brief"]
    sig = (await client.get("/api/promo/signatures?q=교무처")).json()
    assert sig["exact"] is not None and sig["exact"]["matched"] == "exact"


async def test_variants_gates(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    install(monkeypatch, [])
    await client.put(f"/api/events/{eid}/promo/poster/inputs", json={**INPUTS, "brief_confirmed": False})
    r = await client.post(f"/api/events/{eid}/promo/poster/variants", json={})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    await client.put(f"/api/events/{eid}/promo/poster/inputs", json={**INPUTS, "subtitle": "12월 10일 오후 2시"})
    r = await client.post(f"/api/events/{eid}/promo/poster/variants", json={})
    assert r.status_code == 422 and r.json()["code"] == "promo_fact_leak"
    assert "12월" not in r.json()["error"]       # 걸린 칸과 종류만, 값은 다시 쓰지 않는다


async def test_variants_choose_roles_current(client, app, monkeypatch):
    eid, folder, vids = await _with_variants(client, app, monkeypatch)
    assert len(vids) == 2
    r = await client.get(f"/api/events/{eid}/promo/poster/thumbs/{vids[0]}.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert (await client.get(f"/api/events/{eid}/promo/poster/thumbs/v_..%2F..%2Fx.png")).status_code == 404
    r = await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["chosen_variant"] == vids[0] and view["current_sha256"] and not view["user_edited"]
    title = [x for x in view["roles"] if x["role"] == "title"]
    assert title and any(x["locked"] for x in title)
    sha = view["current_sha256"]
    # 문구 표: 잠기지 않은 조각 고치기
    free = next(x for x in view["roles"] if x["role"] == "cta" and not x["locked"])
    r = await client.put(f"/api/events/{eid}/promo/poster/roles",
                         json={"base_sha256": sha, "roles": [{**free, "text": "가상 신청 안내"}]})
    assert r.status_code == 200 and r.json()["user_edited"] is True
    locked = next(x for x in view["roles"] if x["locked"] and x["role"] == "facts")
    r = await client.put(f"/api/events/{eid}/promo/poster/roles",
                         json={"base_sha256": r.json()["current_sha256"], "roles": [{**locked, "text": "다른 장소"}]})
    assert r.status_code == 422
    # HTML 원문: 해시가 다르면 409, 정제 뒤 main 없으면 422 promo_html
    r = await client.put(f"/api/events/{eid}/promo/poster/current", json={"base_sha256": sha, "html": "<main></main>"})
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    cur = (await client.get(f"/api/events/{eid}/promo/poster")).json()["current_sha256"]
    r = await client.put(f"/api/events/{eid}/promo/poster/current",
                         json={"base_sha256": cur, "html": "<script>x</script><p>가</p>"})
    assert r.status_code == 422 and r.json()["code"] == "promo_html"
    html = ps.read_current(folder, "poster").replace("</main>", '<img src="https://example.com/a.png"></main>')
    r = await client.put(f"/api/events/{eid}/promo/poster/current", json={"base_sha256": cur, "html": html})
    assert r.status_code == 200
    assert "example.com" not in ps.read_current(folder, "poster")
    assert any(f["kind"] == "외부 자원" for f in r.json()["findings"])
    # 사용자 수정본이 있으면 다른 시안 고르기는 409, replace_current면 보존하고 바꿈
    r = await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[1]}", json={})
    assert r.status_code == 409
    r = await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[1]}", json={"replace_current": True})
    assert r.status_code == 200 and (folder / "outputs/poster/current.u_1.html").is_file()


async def test_choose_marks_schedule_in_progress(client, app, monkeypatch):
    eid, _, vids = await _with_variants(client, app, monkeypatch)
    await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})
    sched = (await client.get(f"/api/events/{eid}/schedule")).json()
    task = next(t for t in sched["tasks"] if t["key"] == "promo")
    assert task["status"] == "진행 중"


async def test_render_needs_chosen_409(client, app, monkeypatch):
    eid, _, _ = await _with_variants(client, app, monkeypatch)
    r = await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]})
    assert r.status_code == 409 and r.json()["code"] == "promo_no_variant"


def _fake_render(calls):
    def render(plans, tmp, *, settings, outputs, event, facts, cancel, browser=None):
        calls.append([p.format_id for p in plans])
        files = {}
        results = []
        for p in plans:
            for kind in ("pdf", "png", "zip"):
                f = tmp / f"{p.format_id}.{kind}"
                f.write_bytes(b"%PDF fake" if kind == "pdf" else b"\x89PNG fake" if kind == "png" else
                              cv_zip())
                files[f] = (kind, p.format_id, "f" * 64, p.built.fmt.pdf_scale if kind == "pdf" else 1.0)
            results.append(PromoFormatResult(format_id=p.format_id, frame=p.built.fmt.frame, font_sha256="f" * 64,
                                             source_sha256=p.source_sha256, fit_steps=0, fs_scale=1.0))
        return cv.RenderOutcome(results=results, findings=[], files=files, plans=plans)
    return render


def cv_zip() -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.html", "<!doctype html><p>가</p>")
    return buf.getvalue()


async def test_render_files_and_headers(client, app, monkeypatch):
    eid, folder, vids = await _with_variants(client, app, monkeypatch)
    await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})
    calls: list = []
    app.state.promo_render = _fake_render(calls)
    r = await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p", "w16x9"]})
    assert r.status_code == 202 and r.json()["state"] in ("queued", "exporting")
    await manager_for(app).drain(timeout=20)
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["state"] == "done", job
    assert calls == [["a4_p", "w16x9"]]
    view = (await client.get(f"/api/events/{eid}/promo/poster")).json()
    names = sorted(f["file"] for f in view["files"])
    assert "포스터_A4세로_2026-12-10_01.pdf" in names and "포스터_16x9화면_2026-12-10_01.zip" in names
    assert not any(":" in n for n in names)            # 윈도우 파일 이름
    assert len(view["formats"]) == 2
    pdf = next(n for n in names if n.endswith(".pdf"))
    r = await client.get(f"/api/events/{eid}/promo/poster/files/{pdf}?inline=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")
    z = next(n for n in names if n.endswith(".zip"))
    r = await client.get(f"/api/events/{eid}/promo/poster/files/{z}?inline=1")
    assert r.headers["content-disposition"].startswith("attachment")
    assert "sandbox" in r.headers["content-security-policy"]
    assert (await client.get(f"/api/events/{eid}/promo/poster/files/..%2Fmeta.json")).status_code == 404
    # 두 번째 출력은 _02로(덮어쓰지 않음)
    r = await client.post(f"/api/events/{eid}/promo/poster/render", json={"formats": ["a4_p"]})
    await manager_for(app).drain(timeout=20)
    view = (await client.get(f"/api/events/{eid}/promo/poster")).json()
    assert any(f["file"] == "포스터_A4세로_2026-12-10_02.pdf" for f in view["files"])


async def test_overrides_and_format_variant(client, app, monkeypatch):
    eid, _, vids = await _with_variants(client, app, monkeypatch)
    await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})
    r = await client.put(f"/api/events/{eid}/promo/poster/formats/w16x9/overrides",
                         json={"roles": [{"role": "title", "index": 0, "text": "다른 제목"}]})
    assert r.status_code == 422
    r = await client.put(f"/api/events/{eid}/promo/poster/formats/a9/variant", json={"vid": vids[1]})
    assert r.status_code == 404
    r = await client.put(f"/api/events/{eid}/promo/poster/formats/w16x9/variant", json={"vid": vids[1]})
    assert r.status_code == 200


async def test_revise_and_format_ai_jobs(client, app, monkeypatch):
    eid, folder, vids = await _with_variants(client, app, monkeypatch)
    r = await client.post(f"/api/events/{eid}/promo/poster/revise", json={"request": "제목 더 크게"})
    assert r.status_code == 409 and r.json()["code"] == "promo_no_variant"
    await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})
    install(monkeypatch, [GOOD, GOOD])
    r = await client.post(f"/api/events/{eid}/promo/poster/revise", json={"request": f"{VENUE} 크게"})
    assert r.status_code == 422 and r.json()["code"] == "promo_fact_leak"
    r = await client.post(f"/api/events/{eid}/promo/poster/revise", json={"request": "제목 더 크게"})
    assert r.status_code == 202
    await manager_for(app).drain(timeout=20)
    r = await client.post(f"/api/events/{eid}/promo/poster/formats/w16x9/ai", json={})
    assert r.status_code == 202
    await manager_for(app).drain(timeout=20)
    view = (await client.get(f"/api/events/{eid}/promo/poster")).json()
    origins = [v["origin"] for v in view["variants"]]
    assert origins.count("revise") == 1 and origins.count("format_ai") == 1
    assert view["chosen_variant"] == vids[0] and view["has_newer_generation"] is True
    meta = ps.read_meta(folder, "poster")
    assert meta.format_variants["w16x9"] == next(v["id"] for v in view["variants"] if v["origin"] == "format_ai")


async def test_same_module_job_conflict(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    await client.put(f"/api/events/{eid}/promo/poster/inputs", json=INPUTS)
    import asyncio
    gate = asyncio.Event()
    from app.llm import router as llm_router
    from app.llm.base import GenResult

    class Slow:
        def __init__(self, c):
            self.config = c

        async def generate(self, req):
            await gate.wait()
            return GenResult(text=GOOD, finish_reason="stop")
    monkeypatch.setattr(llm_router, "make_provider", lambda c, s: Slow(c))
    r1 = await client.post(f"/api/events/{eid}/promo/poster/variants", json={})
    assert r1.status_code == 202
    r2 = await client.post(f"/api/events/{eid}/promo/poster/variants", json={})
    assert r2.status_code == 409 and r2.json()["code"] == "job"
    gate.set()
    await manager_for(app).drain(timeout=20)


async def test_import_inputs_and_variant(client, app, monkeypatch):
    old_id, old_folder, vids = await _with_variants(client, app, monkeypatch, [BAD, GOOD, GOOD])
    await client.post(f"/api/events/{old_id}/promo/poster/choose/{vids[0]}", json={})
    r = await client.post("/api/events", json={**EVENT, "title": "가상 AI 활용 사례 공유회 둘째",
                                               "starts_at": "2027-12-09T14:00:00+09:00",
                                               "ends_at": "2027-12-09T17:00:00+09:00"})
    new_id = r.json()["event"]["id"]
    r = await client.post(f"/api/events/{new_id}/promo/poster/import",
                          json={"from_event_id": old_id, "with_variant": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["inputs"]["brief"] == INPUTS["brief"] and body["variant_id"]
    v = next(x for x in body["view"]["variants"] if x["id"] == body["variant_id"])
    assert v["origin"] == "import"
    new_folder = next(p for p in app.state.events_root.iterdir() if p.is_dir() and "둘째" in p.name)
    html = ps.read_variant(new_folder, "poster", body["variant_id"])
    assert "{{장소}}" in html and "data-fact" not in html     # 표식으로 되돌려 새 행사 값으로 끼운다
    assert (await client.get(f"/api/events/{new_id}/promo/poster/inputs")).json()["brief"] == ""   # 저장 안 함


async def test_revise_allows_ai_text_equal_to_title_but_not_user_added(client, app, monkeypatch):
    """E2E 2026-11-17: AI가 행사 성격 한 줄에서 지은 머리 문구가 우연히 행사명과 같으면 말로 고치기가 422로 막혔다.
    생성본에 그대로 있는 글은 빼고 보되, 사용자가 문구 표로 더한 사실 원문은 계속 막는다."""
    from promo_poster_support import TITLE
    ai_title = GOOD.replace("함께 나누는 <strong>사례</strong>", TITLE)
    eid, folder, vids = await _with_variants(client, app, monkeypatch, replies=[ai_title, ai_title])
    view = (await client.post(f"/api/events/{eid}/promo/poster/choose/{vids[0]}", json={})).json()
    install(monkeypatch, [GOOD, GOOD])
    r = await client.post(f"/api/events/{eid}/promo/poster/revise", json={"request": "제목 더 크게"})
    assert r.status_code == 202, r.text
    await manager_for(app).drain(timeout=20)
    # 사용자가 문구 표로 장소 원문을 넣으면 막는다
    view = (await client.get(f"/api/events/{eid}/promo/poster")).json()
    cta = next(x for x in view["roles"] if x["role"] == "cta" and not x["locked"])
    r = await client.put(f"/api/events/{eid}/promo/poster/roles", json={
        "base_sha256": view["current_sha256"],
        "roles": [{"role": "cta", "index": cta["index"], "part": cta["part"], "text": f"{VENUE}로 오세요"}]})
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/events/{eid}/promo/poster/revise", json={"request": "제목 더 크게"})
    assert r.status_code == 422 and r.json()["code"] == "promo_fact_leak"
