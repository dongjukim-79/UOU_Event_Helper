"""행사 소개 페이지 API 흐름 시험(docs/event-page-design.md 10-1, 6-2·6-3·6-4·6-6, 7-2).

실제 구글에 접속하지 않는다 — test_stage5_recruit.FakeApp(httpx.MockTransport로 세운 상태 있는 가짜 웹 앱)을 쓴다.
소개글 초안·검사(event_page_intro)와 미리보기·HTML 판(event_page_export)은 다른 갈래 몫이라 가짜로 대신한다.
키체인은 메모리 키체인, 행사 폴더·설정은 임시 폴더다. 값은 모두 지어낸 것이다(가상NN, example.com).
"""
from __future__ import annotations

import io
import sys
import types
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import keyring
import pytest

import app.attendee as attendee_pkg
from app import secrets as secret_store
from app import settings as settings_mod
from app.attendee import event_page as ep
from app.attendee import event_page_api, webapp
from app.contracts import AttendeePageSettings, PromoInputs, Settings
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.modules.registry import ENV_MODULES
from app.promo import store as ps
from tests.test_stage5_recruit import BASE, EVENT, EXEC, KEY, TOKEN, FakeApp, MemoryKeyring

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST).replace(microsecond=0)


@pytest.fixture(autouse=True)
def mem_keyring(monkeypatch):
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    monkeypatch.setenv(ENV_MODULES, "recruit_page,poster,event_page")
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def fixed_expected(monkeypatch):
    monkeypatch.setattr(webapp, "expected", lambda: webapp.Expected(1, 1, "c" * 64, "p" * 64))


class InfoFake(FakeApp):
    """op=config page='info'·op=close kind='info'를 받아 둔다. ping에 저장 공간 값을 싣는다."""

    def __init__(self):
        super().__init__()
        self.ping.update(prop_bytes=100_000, prop_quota=500_000, prop_full=False)

    def info_configs(self) -> list[dict]:
        return [b for b in self.ops_of("config") if b.get("page") == "info"]


@pytest.fixture
def fake():
    return InfoFake()


@pytest.fixture
def app(tmp_path, fake):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root), attendee_pages=AttendeePageSettings(
        webapp_url=EXEC, google_contact="https://example.com/privacy-contact")), cfg)
    secret_store.set_secret(secret_store.webapp_key(), KEY)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.webapp_transport = fake.transport
    a.state.root = root
    return a


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def make_event(client, app, **extra):
    r = await client.post("/api/events", json={**EVENT, **extra})
    assert r.status_code == 201, r.text
    d = r.json()
    return d["event"]["id"], app.state.root / d["folder"]


def P(eid: str, tail: str = "") -> str:
    return f"/api/events/{eid}/pages/event_page{tail}"


async def put_inputs(client, eid, **inputs):
    cur = (await client.get(P(eid, "/inputs"))).json()
    return await client.put(P(eid, "/inputs"), json={"inputs": inputs, "base_sha256": cur["sha256"]})


# ---- 입력 ----------------------------------------------------------------------------------

async def test_closed_module_is_404(client, app, monkeypatch):
    eid, _ = await make_event(client, app)
    monkeypatch.setenv(ENV_MODULES, "recruit_page")
    assert (await client.get(P(eid))).status_code == 404


async def test_inputs_put_conflict_https_and_consent(client, app):
    eid, folder = await make_event(client, app)
    v = (await client.get(P(eid, "/inputs"))).json()
    assert v["saved"] is False and v["suggestions"]["headline"]
    r = await put_inputs(client, eid, headline="함께 나눕니다", fee="무료", status="open", intro="몰래 확정")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["saved"] and d["inputs"]["headline"] == "함께 나눕니다"
    assert d["inputs"]["status"] == "draft" and d["inputs"]["intro"] == ""            # 서버 칸
    r = await client.put(P(eid, "/inputs"), json={"inputs": {"fee": "1만원"}, "base_sha256": "0" * 64})
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    r = await put_inputs(client, eid, apply_url="javascript:alert(1)")
    assert r.status_code == 422
    for bad in ("HTTPS://example.com/form", "https://example.com/\x00", "https://example.com\\a"):   # #1·#9
        r = await put_inputs(client, eid, apply_url=bad)
        assert r.status_code == 422, bad
    r = await put_inputs(client, eid, visible_until="2027-03-01T10:00:00")        # #7 시간대 없음 → KST
    assert r.status_code == 200 and r.json()["inputs"]["visible_until"].endswith("+09:00")
    assert (await client.get(P(eid))).status_code == 200
    r = await put_inputs(client, eid, show_speaker_names=True)
    assert r.status_code == 422 and r.json()["code"] == "speaker_consent"
    assert (await client.post(P(eid, "/speaker-consent"), json={"confirm": False})).status_code == 422
    r = await client.post(P(eid, "/speaker-consent"), json={"confirm": True})
    assert r.status_code == 200 and r.json()["inputs"]["show_speaker_names"] is True and r.json()["module"] == "event_page"
    assert r.json()["inputs"]["speaker_consent_at"]


# ---- 올리기 → 휴대폰 확인 → 공개 → 닫기(6-2) ----------------------------------------------------

async def test_publish_check_open_close_flow(client, app, fake):
    eid, folder = await make_event(client, app)
    ps.write_inputs(folder, "poster", PromoInputs())
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "test" and v["link"] and "p=i" in v["link"]
    cfg = fake.info_configs()[-1]
    assert cfg["status"] == "test" and set(cfg["info"]) == {"i1", "i2"} and cfg["settings"]["kind"] == "info"
    q = parse_qs(urlsplit(v["link"]).query)
    assert q["t"][0] not in str(cfg)                                     # 웹 앱에는 해시만
    # 처음 올리기: 빈 포스터 QR을 소개 주소로
    assert v["poster_qr_url"] == v["link"] and v["poster_qr_state"] == "event_page"
    assert any("행사 소개 페이지 주소로 바꿨습니다" in f["message"] for f in v["findings"])
    assert ep.published_bytes(ep.read_meta(folder))["i1"] > 0
    # 휴대폰 확인 전 공개는 409
    r = await client.post(P(eid, "/open"))
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    r = await client.post(P(eid, "/test-checked"))
    assert r.status_code == 200 and r.json()["inputs"]["test_checked_at"]
    r = await client.post(P(eid, "/open"))
    assert r.status_code == 200 and r.json()["status"] == "open"
    assert fake.info_configs()[-1]["status"] == "open"
    # 다시 올리기는 상태 그대로
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 200 and fake.info_configs()[-1]["status"] == "open"
    r = await client.post(P(eid, "/close"))
    assert r.status_code == 200 and r.json()["status"] == "closed"
    assert fake.ops_of("close")[-1]["kind"] == "info"
    r = await client.post(P(eid, "/open"))
    assert r.status_code == 409 and "다시 올리기(시험)" in r.json()["error"]   # 닫은 페이지는 [공개]로 바로 열지 않음
    # C1: 닫은 페이지의 [다시 올리기(시험)]은 시험 중으로 다시 열고 휴대폰 확인을 다시 받는다
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "test" and v["inputs"]["test_checked_at"] is None
    assert fake.info_configs()[-1]["status"] == "test"
    assert any("다시 올렸습니다" in f["message"] for f in v["findings"])
    r = await client.post(P(eid, "/open"))
    assert r.status_code == 409                                         # 휴대폰 확인 전 공개는 막힘
    assert (await client.post(P(eid, "/test-checked"))).status_code == 200
    r = await client.post(P(eid, "/open"))
    assert r.status_code == 200 and r.json()["status"] == "open"


async def test_test_checked_needs_publish(client, app):
    eid, _ = await make_event(client, app)
    r = await client.post(P(eid, "/test-checked"))
    assert r.status_code == 409


async def test_publish_blocked_by_space_and_contact(client, app, fake):
    eid, folder = await make_event(client, app)
    fake.ping["prop_full"] = True
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 409 and "닫아 주세요" in r.json()["error"]
    assert fake.info_configs() == []
    fake.ping["prop_full"] = False
    ps.write_inputs(folder, "poster", PromoInputs(contact="담당 010-1234-5678"))
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 409 and "휴대전화" in r.json()["error"]
    fs = r.json()["findings"]                                           # #11: 관문 지적이 본문에 실린다
    assert fs and all(f["level"] == "오류" for f in fs) and any(f["kind"] == "문의처" for f in fs)


async def test_publish_quota_warning(client, app, fake):
    eid, _ = await make_event(client, app)
    fake.ping.update(prop_bytes=420_000, prop_quota=500_000)
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 200
    assert any(f["message"] == ep.SPACE_WARN for f in r.json()["findings"])


# ---- 토큰 회전(6-6) ----------------------------------------------------------------------------

async def test_rotate_needs_confirm_and_resends(client, app, fake):
    eid, folder = await make_event(client, app)
    await client.post(P(eid, "/publish"))
    old = ep.read_inputs(folder).tokens["info"]
    r = await client.post(P(eid, "/rotate"))
    assert r.status_code == 409 and r.json()["code"] == "rotate_confirm" and "24시간" in r.json()["error"]
    n = len(fake.info_configs())
    r = await client.post(P(eid, "/rotate"), json={"confirm": True})
    assert r.status_code == 200, r.text
    inp = ep.read_inputs(folder)
    assert inp.tokens["info"] != old and inp.prev_tokens[0].kind == "info"
    assert len(fake.info_configs()) == n + 1 and fake.info_configs()[-1]["settings"]["prev"][0]["p"] == "i"
    assert any("24시간" in f["message"] for f in r.json()["findings"])
    # C2: 인쇄 기록이 없으면 포스터 QR을 새 소개 주소로 다시 잇는다
    v = r.json()
    assert v["poster_qr_url"] == v["link"] and v["poster_qr_state"] == "event_page"
    assert any("지금 소개 주소로 바꿨습니다" in f["message"] for f in v["findings"])
    assert not any("옛 소개 주소" in f["message"] for f in v["findings"])


async def test_rotate_printed_keeps_poster_and_warns(client, app, fake):
    """C2: 인쇄 기록이 있으면 포스터 QR은 옛 주소 그대로 두고 경고만. 상태는 'stale'(바꾸기 단추가 보인다)."""
    from app.contracts import PromoExport
    eid, folder = await make_event(client, app)
    ps.write_inputs(folder, "poster", PromoInputs())
    await client.post(P(eid, "/publish"))
    old_qr = ep.poster_qr_url(folder)
    meta = ps.new_meta("poster")
    meta.promo_exports = [PromoExport(format="pdf", file="a.pdf", from_sha256="x", font_sha256="y", at=NOW)]
    ps.write_meta(folder, meta)
    r = await client.post(P(eid, "/rotate"), json={"confirm": True})
    assert r.status_code == 200, r.text
    v = r.json()
    assert ep.poster_qr_url(folder) == old_qr and v["poster_qr_url"] != v["link"]
    assert v["poster_qr_state"] in ("stale", "other")                  # 계약에 stale이 없으면 other로 낸다
    msgs = [f["message"] for f in v["findings"]]
    assert ep.PRINTED_STALE_NOTE in msgs and any("옛 소개 주소" in m for m in msgs)
    # 사람이 [포스터 QR을 소개 주소로]를 고르면 바꾼다
    r = await client.post(P(eid, "/poster-qr"), json={"replace": True})
    assert r.status_code == 200 and r.json()["result"] == "filled"
    v = (await client.get(P(eid))).json()
    assert ep.poster_qr_url(folder) == v["link"] and v["poster_qr_state"] == "event_page"


async def test_qr_target_save_relinks_poster(client, app, fake):
    """C2: 'QR이 가리킬 판'을 HTML 판으로 저장하면(인쇄 기록 없음) 포스터 QR도 HTML 판 주소로 바뀐다."""
    eid, folder = await make_event(client, app)
    ps.write_inputs(folder, "poster", PromoInputs())
    await client.post(P(eid, "/publish"))
    inp = ep.read_inputs(folder)
    ep.write_inputs(folder, inp.model_copy(update={"export_base_url": "https://example.com/ev/",
                                                   "export_verified_at": NOW}))
    r = await put_inputs(client, eid, qr_target="export")
    assert r.status_code == 200, r.text
    assert ep.poster_qr_url(folder) == "https://example.com/ev/"
    v = (await client.get(P(eid))).json()
    assert v["poster_qr_state"] == "event_page" and v["qr_link"] == "https://example.com/ev/"
    r = await put_inputs(client, eid, qr_target="webapp")
    assert ep.poster_qr_url(folder) == (await client.get(P(eid))).json()["link"]


async def test_recruit_rotate_republishes_event_page(client, app, fake):
    eid, folder = await make_event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200, r.text
    await client.post(P(eid, "/publish"))
    i1 = fake.info_configs()[-1]["info"]["i1"]
    assert i1["apply"]["mode"] == "webapp"
    old_url = i1["apply"]["url"]
    n = len(fake.info_configs())
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/rotate")
    assert r.status_code == 200, r.text
    assert len(fake.info_configs()) == n + 1
    new_url = fake.info_configs()[-1]["info"]["i1"]["apply"]["url"]
    assert new_url != old_url and new_url == r.json()["links"]["apply"]
    # C3: 소개 페이지 쪽 알림이 모집 rotate 응답 findings에 실린다
    assert any("[신청하기] 주소도 새 모집 주소로" in f["message"] for f in r.json()["findings"])
    # 소개 웹 앱판은 다시 올렸으므로 바뀜 띠가 없다
    assert (await client.get(P(eid))).json()["changes"]["items"] == []


async def test_recruit_publish_keeps_event_page_poster_qr(client, app, fake):
    eid, folder = await make_event(client, app)
    ps.write_inputs(folder, "poster", PromoInputs())
    await client.post(P(eid, "/publish"))
    info = ep.poster_qr_url(folder)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200, r.text
    msgs = [f["message"] for f in r.json()["findings"]]
    assert "포스터 QR은 행사 소개 페이지를 가리킵니다." in msgs
    assert not any("[모집 페이지 주소로 바꾸기]" in m for m in msgs)
    assert ep.poster_qr_url(folder) == info


# ---- QR·포스터 연결(6-4) -------------------------------------------------------------------------

async def test_qr_and_poster_qr_external(client, app):
    eid, folder = await make_event(client, app)
    assert (await client.get(P(eid, "/qr/info.svg"))).status_code == 404
    ps.write_inputs(folder, "poster", PromoInputs(qr_url="https://forms.gle/abc"))
    r = await client.post(P(eid, "/publish"))
    assert any(f["message"] == ep.EXTERNAL_NOTE for f in r.json()["findings"])
    assert r.json()["poster_qr_state"] == "external"
    svg = await client.get(P(eid, "/qr/info.svg"))
    assert svg.status_code == 200 and svg.text.startswith("<svg")
    png = await client.get(P(eid, "/qr/info.png"))
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    r = await client.post(P(eid, "/poster-qr"), json={"take_external": True})
    assert r.status_code == 200 and r.json()["result"] == "filled"
    v = (await client.get(P(eid))).json()
    assert v["inputs"]["apply_url"] == "https://forms.gle/abc" and v["poster_qr_state"] == "event_page"


# ---- 소개글(4-2) — 가짜 검사·초안 ------------------------------------------------------------------

@pytest.fixture
def fake_intro(monkeypatch):
    mod = types.ModuleType("app.attendee.event_page_intro")

    def check(event, folder, text, *, kind="intro"):
        from app.contracts import Finding
        return [Finding(level="오류", kind="근거 없는 날짜", message="날짜가 섞였습니다.")] if "12월" in text else []

    def draft(event, folder, settings):
        return "함께 성과를 나눕니다.\n\n편하게 오세요."

    mod.check = check
    mod.draft = draft
    monkeypatch.setitem(sys.modules, "app.attendee.event_page_intro", mod)
    monkeypatch.setattr(attendee_pkg, "event_page_intro", mod, raising=False)
    from app.llm import router as llm_router
    monkeypatch.setattr(llm_router, "resolve", lambda settings, module_id: object())
    return mod


async def test_intro_draft_check_confirm(client, app, fake_intro):
    eid, folder = await make_event(client, app)
    r = await client.post(P(eid, "/intro/draft"))
    assert r.status_code == 202, r.text
    job = r.json()
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done", done
    res = (await client.get(P(eid, f"/intro/draft/{job['id']}"))).json()
    assert res["text"].startswith("함께")
    inp = ep.read_inputs(folder)
    assert inp.intro_draft == res["text"] and inp.intro == "" and inp.intro_confirmed_at is None
    r = await client.post(P(eid, "/intro/check"), json={"text": "12월에 만나요", "headline": "12월 개최"})
    assert [f["message"] for f in r.json()["findings"]] == ["날짜가 섞였습니다.", "한 줄 요약 · 날짜가 섞였습니다."]
    r = await client.post(P(eid, "/intro/confirm"), json={"text": "12월에 만나요"})
    assert r.status_code == 422 and r.json()["code"] == "intro_check"
    assert r.json()["findings"] and r.json()["findings"][0]["message"] == "날짜가 섞였습니다."    # #11 본문에 findings
    r = await client.post(P(eid, "/intro/confirm"))
    assert r.status_code == 200, r.text
    assert r.json()["inputs"]["intro"] == res["text"] and r.json()["inputs"]["intro_confirmed_at"]
    await client.post(P(eid, "/publish"))
    assert ep.read_inputs(folder).intro == res["text"]


async def test_intro_draft_not_ready(client, app, monkeypatch):
    eid, _ = await make_event(client, app)
    monkeypatch.setitem(sys.modules, "app.attendee.event_page_intro", None)   # import 실패
    monkeypatch.delattr(attendee_pkg, "event_page_intro", raising=False)
    r = await client.post(P(eid, "/intro/draft"))
    assert r.status_code == 409 and r.json()["code"] == "not_ready"


# ---- 미리보기·HTML 판(7장) — 가짜 내보내기 ---------------------------------------------------------

@pytest.fixture
def fake_export(monkeypatch):
    calls: dict = {"verify": []}
    mod = types.SimpleNamespace()

    def render_preview(event, folder, settings, *, view, now):
        ctx = ep.build_ctx(event, folder, ep.read_inputs(folder, strict=False), settings, now=now)
        return f"<!doctype html><title>{view}</title><p>{ctx['facts']['title']}</p>"

    def export(event, folder, settings, *, now):
        marker = ep.read_inputs(folder).export_marker
        d = ep.export_root(folder) / "행사소개_2027-01-20"
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(f'<meta name="ueh-event" content="{marker}">', encoding="utf-8")
        (d / "event.ics").write_text("BEGIN:VCALENDAR", encoding="utf-8")
        return {"export_dir": str(d), "files": ["index.html", "event.ics"]}

    def verify(url, marker):
        calls["verify"].append((url, marker))
        return url.startswith("https://example.com/")

    mod.render_preview, mod.export, mod.verify = render_preview, export, verify
    monkeypatch.setattr(event_page_api, "_export_mod", lambda: mod)
    return calls


async def test_preview_export_download_verify(client, app, fake, fake_export):
    eid, folder = await make_event(client, app)
    r = await client.get(P(eid, "/preview?view=desktop"))
    assert r.status_code == 200 and "<title>desktop</title>" in r.text and r.headers["cache-control"] == "no-store"
    assert (await client.get(P(eid, "/export/download"))).status_code == 404
    r = await client.post(P(eid, "/export"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["result"]["files"] == ["index.html", "event.ics"] and d["view"]["exported_at"]
    meta = ep.read_meta(folder)
    assert meta.export_dir == "행사소개_2027-01-20" and meta.export_sha256 and meta.exported_when
    marker = ep.read_inputs(folder).export_marker
    assert marker and marker != ep.read_inputs(folder).page_id
    z = await client.get(P(eid, "/export/download"))
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert sorted(names) == ["행사소개_2027-01-20/event.ics", "행사소개_2027-01-20/index.html"]
    # 주소 확인
    r = await client.post(P(eid, "/export/verify"), json={"url": "http://example.com/ev/"})
    assert r.status_code == 422
    r = await client.post(P(eid, "/export/verify"), json={"url": "https://other.example.org/ev/"})
    assert r.status_code == 409 and r.json()["code"] == "export_verify"
    r = await client.post(P(eid, "/export/verify"), json={"url": "https://example.com/ev/"})
    assert r.status_code == 200, r.text
    assert r.json()["export_link"] == "https://example.com/ev/" and fake_export["verify"][-1][1] == marker
    r = await put_inputs(client, eid, qr_target="export")
    assert r.status_code == 200 and r.json()["inputs"]["qr_target"] == "export"
    v = (await client.get(P(eid))).json()
    assert v["qr_link"] == "https://example.com/ev/"
    # 바뀜: HTML 판은 'reexport'(내보낸 파일)
    ev = (await client.get(f"/api/events/{eid}")).json()["event"]
    r = await client.put(f"/api/events/{eid}", json={"revision": ev["revision"],
                                                     "data": {**EVENT, "venue": {"name": "가상관 202호"}}})
    assert r.status_code == 200, r.text
    v = (await client.get(P(eid))).json()
    assert v["export_changed"] is True
    assert [i["text"] for i in v["changes"]["items"]] == ["내보낸 파일 오래됨(HTML 판)"]
    assert v["changes"]["remedies"] == ["reexport"]
    assert [n["text"] for n in v["notice_suggestions"]] == ["장소가 가상관 101호에서 가상관 202호로 바뀌었습니다."]


async def test_webapp_change_band_and_notice(client, app, fake):
    eid, folder = await make_event(client, app)
    await client.post(P(eid, "/publish"))
    assert (await client.get(P(eid))).json()["changes"]["items"] == []
    ev = (await client.get(f"/api/events/{eid}")).json()["event"]
    start = datetime.fromisoformat(EVENT["starts_at"]) + timedelta(days=1)
    r = await client.put(f"/api/events/{eid}", json={"revision": ev["revision"], "data": {
        **EVENT, "starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=3)).isoformat()}})
    assert r.status_code == 200, r.text
    v = (await client.get(P(eid))).json()
    # 열림 기간 기본값(종료 + 30일)도 일시를 따라 움직인다
    assert [i["text"] for i in v["changes"]["items"]] == ["올린 페이지 바뀜(일시, 공개 기간)"]
    assert v["notice_suggestions"][0]["text"].startswith("일시가 ")
    cards = (await client.get(f"/api/events/{eid}/artifacts")).json()
    assert any(c["module_id"] == "event_page" for c in cards)
    r = await client.post(P(eid, "/publish"))
    assert (await client.get(P(eid))).json()["changes"]["items"] == []


async def test_export_gate_findings_in_error_body(client, app, fake_export):
    """#11: 내보내기 관문(409 page_gate·export_gate)에 걸리면 오류 본문 최상위에 findings가 실린다."""
    eid, folder = await make_event(client, app)
    r = await put_inputs(client, eid, fee="문의 010-1234-5678")
    assert r.status_code == 200
    r = await client.post(P(eid, "/export"))
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert any(f["level"] == "오류" and f["message"].startswith("비용 · ") for f in r.json()["findings"])


async def test_export_error_findings_from_export_module(client, app, monkeypatch):
    """#11: event_page_export.ExportError의 findings도 본문에 싣는다(findings가 없으면 예전 모양)."""
    from app.attendee import event_page_export as X
    from app.contracts import Finding
    eid, _ = await make_event(client, app)
    mod = types.SimpleNamespace()

    def export(event, folder, settings, *, now):
        raise X.ExportError("검사에 걸린 줄이 있어 내보내지 않았습니다.",
                            [Finding(level="오류", kind="이름", message="소개글: 이름")])

    mod.export = export
    monkeypatch.setattr(event_page_api, "_export_mod", lambda: mod)
    r = await client.post(P(eid, "/export"))
    assert r.status_code == 409 and r.json()["code"] == "export_gate"
    assert [f["message"] for f in r.json()["findings"]] == ["소개글: 이름"]

    def export2(event, folder, settings, *, now):
        raise X.ExportError("값이 섞였습니다.", status=500, code="export_secret")

    mod.export = export2
    r = await client.post(P(eid, "/export"))
    assert r.status_code == 500 and r.json()["code"] == "export_secret" and "findings" not in r.json()


async def test_recruit_rotate_reports_event_page_failure(client, app, fake, monkeypatch):
    """C3: 소개 페이지를 다시 올리지 못하면 그 알림이 모집 화면 응답에 보인다(버려지지 않음)."""
    eid, folder = await make_event(client, app)
    assert (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).status_code == 200
    await client.post(P(eid, "/publish"))

    def boom(*a, **kw):
        raise ep.EventPageError("가상 실패")

    monkeypatch.setattr(ep, "publish", boom)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/rotate")
    assert r.status_code == 200, r.text
    assert any("다시 올리지 못했습니다" in f["message"] for f in r.json()["findings"])
