"""양식 묶음 미리보기(대표 피드백 3.1) 시험 — 예시 원고가 options를 따르는지, API가 저장하지 않는지,
새 요청이 오면 앞 요청을 멈추는지. 실제 kordoc 렌더는 Node·kordoc이 있을 때만."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.bundles import api as bundles_api
from app.bundles import kordoc_adapter
from app.bundles import preview as pv
from app.bundles.store import BUILTIN_ID
from app.contracts import BundleOptions, OfficialHead
from app.main import HEADER, create_app
from tests.test_bundles import SECRETS, all_text, make_hwpx

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


# ---- 예시 원고 ------------------------------------------------------------------

def test_sample_follows_options():
    base = pv.sample_markdown("plan", BundleOptions())
    assert "| 구분 | 내용 |" in base
    assert "1,080,000원(재원" in base and "금일백팔만원" not in base   # 표 안 한글 병기 기본 끔
    lines = pv.sample_markdown("plan", BundleOptions(overview_style="lines"))
    assert "ㅇ 행사명: " in lines and "| 구분 | 내용 |" not in lines
    assert "금1,080,000원(금일백팔만원)" in lines                      # 본문 줄은 계획서 한글 병기(기본 켬)
    top = pv.sample_markdown("budget_table", BundleOptions(total_row="top"))
    rows = [r for r in top.splitlines() if r.startswith("|")]
    assert rows[2].startswith("| 합계")
    bottom = pv.sample_markdown("budget_table", BundleOptions())
    assert [r for r in bottom.splitlines() if r.startswith("|")][-1].startswith("| 합계")
    intable = pv.sample_markdown("budget_table", BundleOptions(money_hangul={"in_tables": True}))
    assert "금1,080,000원(금일백팔만원)" in intable


def test_coop_sample_hangul_and_end_mark():
    on = pv.sample_markdown("coop_letter", BundleOptions())
    assert "금1,080,000원(금일백팔만원)" in on and "1부.  끝." in on
    off = pv.sample_markdown("coop_letter", BundleOptions(money_hangul={"coop_letter": False},
                                                          require_end_mark={"coop_letter": False}))
    assert "금일백팔만원" not in off and "끝." not in off


def test_every_tab_has_sample_without_pii():
    for m, label in pv.PREVIEW_KINDS:
        md = pv.sample_markdown(m)
        assert md.strip() and label
        assert "010-" not in md and "@" not in md
    with pytest.raises(pv.PreviewError):
        pv.sample_markdown("poster")


# ---- 한 번에 하나 ------------------------------------------------------------------

def test_stale_ticket_is_not_drawn():
    old = pv.next_ticket()
    pv.next_ticket()
    with pytest.raises(pv.Superseded):
        pv.render_preview("plan", BundleOptions(), ticket=old)


def test_ticket_kordoc_stops_before_next_node_step():
    k = pv._TicketKordoc(node="/nonexistent-node")
    k.ticket = pv.next_ticket()
    pv.next_ticket()
    with pytest.raises(pv.Superseded):
        k.run(["--version"])


def test_only_one_render_at_a_time(monkeypatch):
    """두 요청이 겹쳐도 그리기 구간(_RUN_LOCK)은 하나씩. 기다리던 앞 요청은 새 요청이 오면 그리지 않는다."""
    pv.clear_cache()
    inside = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    class FakeK:
        node, node_dir, timeout_s = "n", Path("."), 30.0

    def fake_export(md, out_dir, opts, **kw):
        calls.append(opts.module_id)
        inside.set()
        release.wait(5)
        raise pv.PreviewError("멈춤")   # 결과는 상관없다

    monkeypatch.setattr("app.exporter.service.export_document", fake_export)
    t1 = pv.next_ticket()
    errs: list[BaseException] = []

    def first():
        try:
            pv.render_preview("plan", BundleOptions(), ticket=t1, kordoc=FakeK())
        except BaseException as e:   # noqa: BLE001
            errs.append(e)

    th = threading.Thread(target=first)
    th.start()
    assert inside.wait(5)
    t2 = pv.next_ticket()          # 앞 요청이 도는 동안 들어온 두 번째
    t3 = pv.next_ticket()          # 그리고 세 번째(가장 새것)
    second_err: list[BaseException] = []

    def second():
        try:
            pv.render_preview("budget_table", BundleOptions(), ticket=t2, kordoc=FakeK())
        except BaseException as e:   # noqa: BLE001
            second_err.append(e)

    th2 = threading.Thread(target=second)
    th2.start()
    release.set()
    th.join(5)
    th2.join(5)
    assert calls == ["plan"]                      # 두 번째는 자물쇠를 잡은 뒤 낡은 요청이라 그리지 않음
    assert isinstance(second_err[0], pv.Superseded)
    assert t3 > t2


# ---- API -------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_kordoc(monkeypatch):
    monkeypatch.setattr(kordoc_adapter, "available", lambda node_path=None: False)


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def client(cfg: Path) -> TestClient:
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


@pytest.fixture
def fake_render(monkeypatch):
    seen: list[dict] = []

    def fake(module_id, options, *, official=None, template=None, node_path=None, ticket=None, kordoc=None):
        seen.append({"module_id": module_id, "options": options, "official": official, "template": template,
                     "md": pv.sample_markdown(module_id, options)})
        return pv.PreviewResult(module_id, [pv.PreviewPage("본문", "<svg xmlns='http://www.w3.org/2000/svg'/>")], 1,
                                template is not None)

    monkeypatch.setattr(pv, "render_preview", fake)
    return seen


def test_preview_kinds(client: TestClient):
    r = client.get("/api/bundles/preview-kinds")
    assert r.status_code == 200
    assert [k["module_id"] for k in r.json()][:3] == ["plan", "budget_table", "coop_letter"]


def test_preview_uses_unsaved_values_and_saves_nothing(client: TestClient, cfg: Path, fake_render):
    bid = client.post("/api/bundles", json={"name": "우리 부서", "from": BUILTIN_ID}).json()["bundle"]["id"]
    before = client.get(f"/api/bundles/{bid}").json()
    opts = BundleOptions(overview_style="lines").model_dump()
    r = client.post(f"/api/bundles/{bid}/preview", json={"module_id": "plan", "options": opts,
                                                          "official": {"org": "가상대학교", "to_default": "수신자 참조"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pages"][0]["part"] == "본문" and body["pages"][0]["svg"].startswith("<svg")
    assert fake_render[-1]["options"].overview_style == "lines"
    assert "ㅇ 행사명:" in fake_render[-1]["md"]
    assert fake_render[-1]["official"].org == "가상대학교"
    assert client.get(f"/api/bundles/{bid}").json() == before       # 저장 안 함
    # 보내지 않은 값은 저장된 값
    r = client.post(f"/api/bundles/{bid}/preview", json={"module_id": "budget_table"})
    assert r.status_code == 200
    assert fake_render[-1]["options"] == BundleOptions.model_validate(before["bundle"]["options"])


def test_preview_builtin_is_allowed_and_unknown_module_refused(client: TestClient, fake_render):
    assert client.post(f"/api/bundles/{BUILTIN_ID}/preview", json={"module_id": "plan"}).status_code == 200
    r = client.post(f"/api/bundles/{BUILTIN_ID}/preview", json={"module_id": "poster"})
    assert r.status_code == 422
    assert client.post("/api/bundles/nope/preview", json={"module_id": "plan"}).status_code == 404


def test_preview_upload_sanitizes_and_does_not_save(client: TestClient, fake_render):
    bid = client.post("/api/bundles", json={"name": "견본 시험"}).json()["bundle"]["id"]
    r = client.post(f"/api/bundles/{bid}/preview/upload",
                    files={"file": ("견본.hwpx", make_hwpx())},
                    data={"module_id": "plan", "options": json.dumps(BundleOptions(total_row="top").model_dump())})
    assert r.status_code == 200, r.text
    assert r.json()["template"] is True
    assert any("저장하지 않았습니다" in w for w in r.json()["warnings"])
    tpl = fake_render[-1]["template"]
    text = all_text(tpl)
    for s in SECRETS:
        assert s not in text                       # 정제본으로 그린다
    assert fake_render[-1]["options"].total_row == "top"
    view = client.get(f"/api/bundles/{bid}").json()["view"]
    assert "plan" not in view["kinds"]             # 저장하지 않음


def test_preview_upload_rejects_bad_file(client: TestClient, fake_render):
    r = client.post(f"/api/bundles/{BUILTIN_ID}/preview/upload",
                    files={"file": ("a.hwpx", b"not a zip")}, data={"module_id": "plan"})
    assert r.status_code == 422
    assert not fake_render


def test_preview_superseded_and_failure_messages(client: TestClient, monkeypatch):
    def superseded(*a, **k):
        raise pv.Superseded()
    monkeypatch.setattr(pv, "render_preview", superseded)
    r = client.post(f"/api/bundles/{BUILTIN_ID}/preview", json={"module_id": "plan"})
    assert r.status_code == 409 and r.json()["code"] == "superseded"

    def fail(*a, **k):
        raise pv.PreviewError("이 서식으로 미리보기를 그리지 못했습니다.")
    monkeypatch.setattr(pv, "render_preview", fail)
    r = client.post(f"/api/bundles/{BUILTIN_ID}/preview", json={"module_id": "plan"})
    assert r.status_code == 422 and r.json()["code"] == "preview"
    assert "kordoc" not in r.json()["error"] and "node" not in r.json()["error"].lower()


def test_friendly_messages_are_plain_korean():
    for raw in ("Node.js를 찾을 수 없습니다", "kordoc generate이(가) 60초 안에 끝나지 않았습니다", "HWPX를 만들지 못했습니다: x"):
        msg = pv._friendly(Exception(raw))
        assert "kordoc" not in msg and "Node" not in msg and "HWPX" not in msg


# ---- 실제 kordoc(있을 때만) --------------------------------------------------------------

def _kordoc_ready() -> bool:
    from app.exporter.kordoc import ExporterError, Kordoc
    try:
        Kordoc.locate()
        return True
    except ExporterError:
        return False


@pytest.mark.skipif(not _kordoc_ready(), reason="kordoc·Node 없음")
def test_real_render_plan_and_coop():
    pv.clear_cache()
    r = pv.render_preview("plan", BundleOptions(overview_style="lines"))
    assert r.pages and all(p.svg.lstrip().startswith("<svg") for p in r.pages)
    assert not r.cached and r.template is False
    again = pv.render_preview("plan", BundleOptions(overview_style="lines"))
    assert again.cached
    c = pv.render_preview("coop_letter", BundleOptions(), official=OfficialHead(org="가상대학교"))
    assert [p.part for p in c.pages][0] == "본문" and "붙임" in [p.part for p in c.pages]


def test_kordoc_warning_tag_is_removed():
    from app.bundles.preview import _plain_warning
    assert _plain_warning("template: 견본에 제목표 서식이 없어 가까운 서식으로 대신했습니다") == \
        "견본에 제목표 서식이 없어 가까운 서식으로 대신했습니다"
    assert _plain_warning("견본 글꼴을 바꿨습니다: 신명조") == "견본 글꼴을 바꿨습니다: 신명조"


def test_preview_bad_options_gives_plain_korean(client: TestClient, fake_render):
    """틀린 options(미리보기)는 영어 검증 원문 대신 쉬운 말 — 전역 422 처리기 경로(2차 묶음 검수)."""
    bad = [{"overview_style": "wide"}, {"unit_limits": {"간식": "많이"}}, {"numbering": "1."}]
    for opts in bad:
        r = client.post(f"/api/bundles/{BUILTIN_ID}/preview", json={"module_id": "plan", "options": opts})
        assert r.status_code == 422, r.text
        msg = r.json()["error"]
        assert msg.startswith("서식 규칙 값을 읽지 못했습니다"), msg
        assert not re.search(r"[A-Za-z]{3,}", msg), msg       # 영어 원문·칸 이름이 없다
    assert not fake_render
    # 다른 경로의 검증 오류도 영어 설명을 내보내지 않는다(칸 위치만 남는다)
    from app.main import _ko_error
    assert _ko_error({"type": "int_parsing", "msg": "Input should be a valid integer"}) == "정수를 넣어야 합니다"
    assert _ko_error({"type": "value_error", "msg": "Value error, 날짜가 틀렸습니다"}) == "날짜가 틀렸습니다"
    assert _ko_error({"type": "value_error", "msg": "Value error, bad"}) == "값이 올바르지 않습니다"
    assert _ko_error({"type": "weird_new_type", "msg": "Something"}) == "값이 올바르지 않습니다"
