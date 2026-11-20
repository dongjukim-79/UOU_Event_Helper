"""6단계 영수증 인식 API(/api/events/{id}/accounting/receipts/…) — 가짜 공급자로 흐름 전부(docs/stage6-design.md 7-2·9장).

main.py 연결은 통합 갈래가 한다 — 시험 앱에 라우터를 SPA 경로보다 앞에 끼운다. 값은 모두 지어낸 것이다.
공급자는 가짜(구조화 출력 고정)이고 키는 메모리 keyring이다(실제 keyring·DGX에 닿지 않는다).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.accounting import paths
from app.accounting import receipts as rc
from app.accounting import receipts_api
from app.contracts import Settings
from app.jobs.manager import JobManager
from app.llm import router as llm_router
from app.llm.base import GenResult, ImagePart, ProviderConfig
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app
from tests.test_stage6_receipts import FIX, HEIC, ORG, jpeg, pdf

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=KST)
ONPREM = ProviderConfig(id="dgx", name="가상 DGX", kind="openai_compat", base_url="http://10.0.0.5:8000/v1", model="m")
EXTERNAL = ProviderConfig(id="ext", name="가상 외부", kind="api_openai", model="m")
EVENT = {
    "title": "가상 연구성과 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"}, "organizer": {"department": "가상지원팀"},
}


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


class Recorder:
    """가짜 공급자 — 요청을 녹화하고 고정 응답(순서대로)을 낸다."""

    def __init__(self):
        self.requests = []
        self.replies: list[dict] = []

    def make(self, config, secret):
        rec = self

        class P:
            def __init__(self):
                self.config = config

            async def generate(self, req):
                rec.requests.append((config.id, req))
                reply = rec.replies.pop(0) if rec.replies else FIX["samples"]["card_slip"]
                return GenResult(text=json.dumps(reply, ensure_ascii=False), parsed=reply, model="scripted",
                                 elapsed_s=0.01)

            async def check(self):
                raise AssertionError
        return P()


async def _no_probe(config):
    return None


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "receipts")
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    s = Settings(events_root=str(root), providers=[ONPREM, EXTERNAL], default_provider="dgx")
    s.accounting.org_biz_nos = [ORG]
    settings_mod.save(s, cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.jobs = JobManager(queue=ProviderQueue(), server_probe=_no_probe)
    app.state.now = lambda: NOW
    before = list(app.router.routes)
    app.include_router(receipts_api.router)
    added = app.router.routes[len(before):]
    app.router.routes[:] = added + before
    rec = Recorder()
    monkeypatch.setattr(llm_router, "make_provider", rec.make)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        r = await c.post("/api/events", json=EVENT)
        assert r.status_code == 201, r.text
        eid = r.json()["event"]["id"]

        class Ctx:
            pass
        x = Ctx()
        x.app, x.client, x.eid, x.cfg, x.rec = app, c, eid, cfg, rec
        x.folder = root / r.json()["folder"]
        x.url = f"/api/events/{eid}/accounting/receipts"
        yield x
        try:
            await asyncio.wait_for(app.state.jobs.drain(), 5)
        except Exception:
            pass


async def _wait(x, jid):
    for _ in range(200):
        body = (await x.client.get(f"/api/jobs/{jid}")).json()
        if body["state"] in ("done", "failed", "cancelled"):
            return body
        await asyncio.sleep(0.02)
    raise AssertionError("작업이 끝나지 않음")


async def _upload(x, files, kind=None, recogs=None):
    parts = [("files", (name, data, "application/octet-stream")) for name, data in files]
    for i, data in (recogs or {}).items():
        parts.append((f"recog_{i}", ("blob.jpg", data, "image/jpeg")))
    return await x.client.post(x.url + "/files", files=parts, data={"kind": kind} if kind else None)


def _save_settings(x, **acc):
    s = settings_mod.load(x.cfg)
    for k, v in acc.items():
        setattr(s, k, v)
    settings_mod.save(s, x.cfg)


# ---- 모듈 플래그 -------------------------------------------------------------------------------

async def test_routes_closed_without_flag(api, monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "notice")
    for method, path in (("GET", ""), ("GET", "/originals"), ("GET", "/files/rc_abcdef123456")):
        r = await api.client.request(method, api.url + path)
        assert r.status_code == 404, path


# ---- 올리기·내려받기(S13) ------------------------------------------------------------------------

async def test_upload_view_and_download(api):
    r = await _upload(api, [("가상01_법인카드_영수증.JPG", jpeg(3000, 4000)), ("가상02 세금계산서.pdf", pdf(["Invoice"]))],
                      recogs={0: jpeg(1200, 1600)})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    recs = r.json()["records"]
    assert len(recs) == 2 and recs[0]["recog_file"] and recs[1]["file"].endswith(".pdf")
    text = paths.receipts_records_path(api.folder).read_text(encoding="utf-8")
    assert "가상01" not in text and "세금계산서.pdf" not in text           # 원래 파일 이름은 버린다
    assert all(p.name.startswith("rc_") for p in (api.folder / "receipts").iterdir())
    v = (await api.client.get(api.url)).json()
    assert v["module"] == "receipts" and len(v["records"]) == 2 and "check" not in v
    f = await api.client.get(api.url + f"/files/{recs[0]['id']}")
    assert f.status_code == 200 and f.content == jpeg(3000, 4000)
    assert f.headers["x-content-type-options"] == "nosniff" and f.headers["content-type"] == "image/jpeg"
    assert "inline" in f.headers["content-disposition"]
    g = await api.client.get(api.url + f"/files/{recs[0]['id']}", params={"recog": 1})
    assert g.content == jpeg(1200, 1600)
    for bad in ("..%2f..%2fevent.json", "rc_..", "rc_abc", "%2e%2e", "rc_000000000000"):
        assert (await api.client.get(api.url + f"/files/{bad}")).status_code == 404, bad
    # 같은 파일 다시 올리기
    again = await _upload(api, [("다른이름.jpg", jpeg(3000, 4000))])
    assert again.json()["records"] == [] and again.json()["same_file"] == [recs[0]["id"]]


async def test_upload_rejects_disguised_and_payment(api):
    r = await _upload(api, [("a.jpg", b"%PDF-1.4 fake")])
    assert r.status_code == 422 and "확장자" in r.json()["error"]
    r = await _upload(api, [("a.exe", b"MZ")])
    assert r.status_code == 422
    r = await _upload(api, [("a.jpg", jpeg())], kind="payment_receipt")
    assert r.status_code == 422 and "지급용" in r.json()["error"]
    r = await _upload(api, [("a.jpg", jpeg())], recogs={3: jpeg()})
    assert r.status_code == 422
    r = await api.client.post(api.url + "/files", json={"files": []})
    assert r.status_code == 422
    assert not paths.receipts_records_path(api.folder).exists()


async def test_upload_too_large_request(api, monkeypatch):
    monkeypatch.setattr(rc, "REQUEST_LIMIT", 1000)
    monkeypatch.setattr(receipts_api, "_MULTIPART_OVERHEAD", 0)
    r = await _upload(api, [("a.jpg", jpeg(pad=b"\x00" * 5000))])
    assert r.status_code == 413


async def test_heic_windows_guide(api, monkeypatch):
    monkeypatch.setattr(rc.HEIC, "available", lambda: False)
    r = await _upload(api, [("IMG_0001.HEIC", HEIC)])
    rec = r.json()["records"][0]
    assert rec["recog_file"] is None and any("높은 호환성" in f["message"] for f in rec["findings"])


# ---- 인식(S9·S11) ------------------------------------------------------------------------------

async def test_recognize_flow_onprem(api):
    up = await _upload(api, [("a.jpg", jpeg()), ("b.jpg", jpeg(pad=b"1")), ("c.pdf", pdf([])),
                             ("d.pdf", pdf(["TAX INVOICE 508-61-02949", "Total 1320000 claim"]))],
                       recogs={0: jpeg(800, 600), 1: jpeg(800, 601)})
    ids = [r["id"] for r in up.json()["records"]]
    api.rec.replies = [FIX["samples"]["card_slip"], FIX["samples"]["card_slip__hard"], FIX["samples"]["tax_invoice"]]
    r = await api.client.post(api.url + "/recognize", json={"ids": ids})
    assert r.status_code == 202 and r.json()["kind"] == "accounting"
    done = await _wait(api, r.json()["id"])
    assert done["state"] == "done", done
    # 요청: 사진 2장(이미지 부분) + 텍스트 PDF 1장(글), 스캔 PDF는 보내지 않음. 모두 온프레미스(dgx)
    assert [pid for pid, _ in api.rec.requests] == ["dgx", "dgx", "dgx"]
    kinds = [any(isinstance(p, ImagePart) for p in req.messages[0].content) for _, req in api.rec.requests]
    assert kinds == [True, True, False]
    assert "508-61-02949" in api.rec.requests[2][1].messages[0].text()
    v = {x["id"]: x for x in (await api.client.get(api.url)).json()["records"]}
    a, b, c, d = (v[i] for i in ids)
    assert a["status"] == "recognized" and a["kind"] == "card_slip" and set(a["field_state"].values()) == {"ai"}
    assert a["method"] == "vision" and a["provider"] == "dgx" and a["model"] == "scripted"
    assert b["status"] == "recognized" and {k for k, s in b["field_state"].items() if s == "ai"} == {"doc_type"}
    assert c["method"] == "manual" and any("스캔 PDF" in f["message"] for f in c["findings"])
    assert d["method"] == "pdf_text" and d["kind"] == "tax_invoice_e"


async def test_recognize_refuses_external_before_start(api):
    """S9: 외부 공급자 + 영수증(이미지·PDF 글 — 지어낸 대표자 이름·주소) → 작업 시작 전 409, 요청 0."""
    up = await _upload(api, [("a.jpg", jpeg())], recogs={0: jpeg(800, 600)})
    up2 = await _upload(api, [("t.pdf", pdf(["CEO Gasang01", "Address Gasang-ro 1", "Total 1000"]))])
    ids = [up.json()["records"][0]["id"], up2.json()["records"][0]["id"]]
    for s in ({"default_provider": "ext"}, {"default_provider": "dgx", "module_providers": {"receipts": "ext"}}):
        _save_settings(api, **s)
        r = await api.client.post(api.url + "/recognize", json={"ids": ids})
        assert r.status_code == 409 and r.json()["code"] == "provider", r.text
    _save_settings(api, default_provider=None, module_providers={})
    r = await api.client.post(api.url + "/recognize", json={"ids": ids})
    assert r.status_code == 409
    assert api.rec.requests == []
    assert (await api.client.post(api.url + "/recognize", json={"ids": ["rc_000000000000"]})).status_code in (404, 409)


async def test_router_refuses_external_image_even_if_called(api):
    """라우터 단(공급자 호출 전): receipts 모듈 + 외부 공급자 → resolve가 거부(onprem_only), 이미지 요청도 check_images가 거부."""
    from app.llm.base import ProviderError
    s = Settings(providers=[ONPREM, EXTERNAL], default_provider="ext")
    with pytest.raises(ProviderError):
        await llm_router.generate(s, "receipts", rc.build_request(text="가상 대표자 가상01"))
    with pytest.raises(ProviderError):
        await llm_router.generate(s, None, rc.build_request(image_jpeg=jpeg()))
    assert api.rec.requests == []


async def test_payment_receipt_removed(api):
    up = await _upload(api, [("p.jpg", jpeg()), ("q.pdf", pdf(["PAYMENT", "900101-1234567"]))],
                       recogs={0: jpeg(800, 600)})
    ids = [r["id"] for r in up.json()["records"]]
    api.rec.replies = [dict(FIX["samples"]["card_slip"], doc_type="payment_receipt")]
    done = await _wait(api, (await api.client.post(api.url + "/recognize", json={"ids": ids})).json()["id"])
    assert done["state"] == "done"
    assert len(api.rec.requests) == 1                        # 주민번호 형태 든 PDF 글은 보내지 않는다(S11)
    assert (await api.client.get(api.url)).json()["records"] == []
    assert list((api.folder / "receipts").iterdir()) == []


async def test_records_no_leak_after_recognition(api):
    """S10: 지어낸 전체 카드번호·전화가 든 모델 출력 → 기록 파일에 0."""
    up = await _upload(api, [("a.jpg", jpeg())], recogs={0: jpeg(800, 600)})
    api.rec.replies = [dict(FIX["samples"]["card_slip"], merchant="가상한식당 010-0000-5678",
                            card_last4="9410-1234-5678-4021", approval_no="9410-1234-5678-4021")]
    await _wait(api, (await api.client.post(api.url + "/recognize",
                                            json={"ids": [up.json()["records"][0]["id"]]})).json()["id"])
    text = paths.receipts_records_path(api.folder).read_text(encoding="utf-8")
    assert "9410-1234-5678-4021" not in text and "010-0000-5678" not in text and '"4021"' in text


# ---- 확인·원본 지우기 -----------------------------------------------------------------------------

async def test_removed_routes_are_gone(api):
    """2026-11-20: 짝짓기·파일 없는 연동 건·옛 '쓰지 않은 원본' 경로는 없다."""
    for method, path in (("POST", "/match"), ("POST", "/uwin-link"), ("GET", "/unused"), ("POST", "/unused/delete")):
        r = await api.client.request(method, api.url + path, json={})
        assert r.status_code in (404, 405), (path, r.status_code)


async def test_confirm_and_delete_originals(api):
    up = await _upload(api, [("a.jpg", jpeg()), ("photo.jpg", jpeg(pad=b"p"))], recogs={0: jpeg(800, 600)})
    rid = up.json()["records"][0]["id"]
    api.rec.replies = [FIX["samples"]["cash_receipt"]]
    await _wait(api, (await api.client.post(api.url + "/recognize", json={"ids": [rid]})).json()["id"])
    r = await api.client.put(api.url + f"/records/{rid}", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed" and "pumui_record_id" not in r.json() and "origin" not in r.json()
    bad = await api.client.put(api.url + f"/records/{rid}", json={"action": "confirm", "confirmed": {"total": None}})
    assert bad.status_code == 422
    photo_id = up.json()["records"][1]["id"]
    got = (await api.client.get(api.url + "/originals")).json()
    assert {u["id"] for u in got} == {rid, photo_id}
    assert set(got[0]) == {"id", "kind", "uploaded_at", "status"}
    assert (await api.client.post(api.url + "/originals/delete", json={"ids": [photo_id]})).status_code == 422
    assert (await api.client.post(api.url + "/originals/delete",
                                  json={"ids": ["rc_nothere0001"], "confirm": True})).status_code == 404
    d = await api.client.post(api.url + "/originals/delete", json={"ids": [rid, photo_id], "confirm": True})
    assert d.json() == {"deleted": 2}
    assert not (api.folder / up.json()["records"][1]["file"]).exists()
    assert (await api.client.get(api.url + "/originals")).json() == []
    from app.accounting import meta
    s = meta.receipts_summary(api.folder)
    assert s.confirmed == 1 and s.confirmed_total == 33000          # 원본을 지워도 확정 값은 남는다
