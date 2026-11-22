"""6단계 통합 — main.py 연결·공통 회계 경로·일정 하위 상태(docs/stage6-design.md 1-2·7-2·8장).

2026-11-20 대표 지시로 외부 회계 시스템 연동(초안 저장·지출 서류 준비·엔진 연동)은 앱에서 뺐다. 이 파일은
남은 영수증 인식 모듈의 연결과, 뺀 것이 다시 들어오지 않았는지를 본다. 지어낸 값만 쓴다.
"""
from __future__ import annotations

import ast
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app import settings as settings_mod
from app.accounting import paths
from app.accounting import receipts as rc
from app.contracts import PlannedTask, ReceiptExtract, ReceiptRecord, ReceiptRecordsFile, ReceiptsInputs, Settings
from app.jobs.manager import JobManager
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app
from tests.print_support import make_event

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
APP_DIR = Path(__file__).resolve().parents[1] / "app"
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=KST)


def _py_files() -> list[Path]:
    return sorted(p for p in APP_DIR.rglob("*.py") if "__pycache__" not in p.parts)


def _string_literals(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _flat_routes(a) -> list:
    """앱 라우트를 등록 순서대로 펼친다(FastAPI 0.16x는 include_router를 _IncludedRouter 하나로 둔다)."""
    out = []
    for r in a.router.routes:
        inner = getattr(r, "original_router", None)
        out.extend(inner.routes if inner is not None else [r])
    return out


def _route_index(a) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for i, r in enumerate(_flat_routes(a)):
        for m in getattr(r, "methods", None) or ():
            out.setdefault((m, r.path), i)
    return out


# ---- 뺀 기능이 다시 들어오지 않는다(2026-11-20) -----------------------------------------------------------

REMOVED_MODULES = ("app/accounting/pumui.py", "app/accounting/pumui_api.py", "app/accounting/gyeolui.py",
                   "app/accounting/gyeolui_api.py", "app/accounting/uwin_client.py", "app/accounting/uwin_text.py",
                   "app/accounting/engine_pins.py", "app/accounting/calc.py", "app/accounting/check.py",
                   "app/api/uwin.py", "app/prompts/pumui")


def test_removed_files_stay_removed():
    root = APP_DIR.parent
    assert [p for p in REMOVED_MODULES if (root / p).exists()] == []


def test_no_removed_identifiers_in_app_code():
    """앱 코드(문자열 포함)에 뺀 모듈 id·엔진 이름이 남지 않는다. 서명부 증빙의 '결의 완결일'은 남기는 기능이라 예외."""
    banned = re.compile(r"pumui|gyeolui|uwin", re.I)
    for f in _py_files():
        text = f.read_text(encoding="utf-8")
        assert not banned.search(text), (str(f), banned.search(text).group(0))
    for f in (APP_DIR / "prompts").rglob("*.md"):
        assert not banned.search(f.read_text(encoding="utf-8")), str(f)


def test_no_engine_or_removed_routes():
    a = create_app(token=TOKEN, config_dir=Path("/nonexistent-가상"))
    for r in _flat_routes(a):
        path = getattr(r, "path", "")
        assert not re.search(r"/api/uwin|/accounting/(pumui|gyeolui)|/receipts/(match|uwin-link|unused)", path), path
        for bad in ("submit", "approve", "sangsin", "execute", "jiphaeng"):
            assert bad not in path, path


def test_settings_drop_old_engine_and_accounting_fields(tmp_path):
    """옛 settings.json의 엔진 경로·부서 코드·짝짓기 창 칸은 읽을 때 버린다(오류 없이)."""
    old = {"engines": {"uwin_mcp_path": "/가상/엔진", "uwin_mcp_version": "v0.3.15"},
           "accounting": {"dept_code": "90001", "budget_dept": "90002", "receive_dept": "", "match_window": [-7, 3],
                          "call_timeout_s": 300, "engine_profile": "external", "engine_screenshots": False,
                          "org_biz_nos": ["4027706181"], "receipt_window": [-20, 5]}}
    s = Settings.model_validate(old)
    assert s.accounting.org_biz_nos == ["4027706181"] and tuple(s.accounting.receipt_window) == (-20, 5)
    dumped = s.model_dump()
    assert "uwin_mcp_path" not in dumped["engines"] and "dept_code" not in dumped["accounting"]
    assert "match_window" not in dumped["accounting"]


def test_old_receipt_records_still_read():
    """옛 records.json의 짝 칸·연동 건 표시(origin)는 읽을 때 버린다."""
    raw = ReceiptRecordsFile(records=[ReceiptRecord(id="rc_abcdef0001", kind="card_slip", uploaded_at=NOW,
                                                    file="receipts/rc_abcdef0001.jpg")]).model_dump(mode="json")
    raw["records"][0].update({"pumui_record_id": "pm_abcdef0001", "origin": "upload"})
    raw["records"].append({"id": "rc_abcdef0002", "kind": "card_slip", "uploaded_at": NOW.isoformat(),
                           "origin": "uwin_link", "file": None, "status": "confirmed"})
    got = ReceiptRecordsFile.model_validate(raw)
    assert [r.id for r in got.records] == ["rc_abcdef0001", "rc_abcdef0002"]
    assert "pumui_record_id" not in got.records[0].model_dump()


# ---- main.py 연결 --------------------------------------------------------------------------------------

EXPECTED_ROUTES = [
    ("GET", "/api/events/{event_id}/accounting/receipts"),
    ("POST", "/api/events/{event_id}/accounting/receipts/files"),
    ("GET", "/api/events/{event_id}/accounting/receipts/files/{rc_id}"),
    ("POST", "/api/events/{event_id}/accounting/receipts/recognize"),
    ("PUT", "/api/events/{event_id}/accounting/receipts/records/{rc_id}"),
    ("GET", "/api/events/{event_id}/accounting/receipts/originals"),
    ("POST", "/api/events/{event_id}/accounting/receipts/originals/delete"),
    ("GET", "/api/events/{event_id}/accounting/{module}/inputs"),
    ("PUT", "/api/events/{event_id}/accounting/{module}/inputs"),
]


def test_main_registers_all_stage6_routes_before_spa():
    a = create_app(token=TOKEN, config_dir=Path("/nonexistent-가상"))
    idx = _route_index(a)
    spa = idx[("GET", "/{path:path}")]
    missing = [k for k in EXPECTED_ROUTES if k not in idx]
    assert not missing, missing
    assert all(idx[k] < spa for k in EXPECTED_ROUTES)
    assert ("GET", "/api/events/{event_id}/accounting/{module}") not in idx     # 공통 보기 경로는 없앴다


def test_registry_modules_match_routes_and_screen():
    from app.modules import registry
    assert registry.ACCOUNTING_MODULES == ("receipts",)
    assert not hasattr(registry, "UWIN_MODULES") and not hasattr(registry, "uwin_enabled")
    assert registry.get("pumui") is None and registry.get("gyeolui") is None
    m = registry.get("receipts")
    assert m.stage == 6 and m.screen == "accounting"
    assert m.uses_llm
    for mm in registry.all_modules():
        assert not {"pumui", "gyeolui"} & set(mm.reads_artifacts), mm.id
        for t in mm.schedule:
            assert not {"pumui", "pumui_submit", "gyeolui", "gyeolui_submit"} & {t.key, *t.depends_on}, (mm.id, t.key)
    assert registry.IMPLEMENTED_STAGE == 2


# ---- 공통 회계 경로(app/accounting/api.py) -----------------------------------------------------------------

@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "receipts")
    root = tmp_path / "events"
    root.mkdir()
    _, event, folder = make_event(root)
    # 일정표는 이 행사에서 고른 모듈의 업무만 보인다 — 영수증 모듈을 고른 행사로
    event = event.model_copy(update={"modules": ["schedule", "receipts"]})
    (folder / "event.json").write_text(event.model_dump_json(indent=2), encoding="utf-8")
    cfg = tmp_path / "config"
    cfg.mkdir()
    s = Settings()
    s.events_root = str(root)
    settings_mod.save(s, cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.jobs = JobManager(queue=ProviderQueue(), dependency_resolver=lambda mid: [])
    return a, event, folder


@pytest.fixture()
async def client(env):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env[0]), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


def _u(event, tail: str) -> str:
    return f"/api/events/{event.id}/accounting/{tail}"


def _receipt(i: int, *, status: str = "confirmed", total: int = 10_000) -> ReceiptRecord:
    rid = f"rc_test{i:04d}"
    conf = ReceiptExtract(doc_type="card_slip", merchant="가상상회", total=total, issued_date="2026-12-04") \
        if status == "confirmed" else None
    return ReceiptRecord(id=rid, kind="card_slip", uploaded_at=NOW, status=status, confirmed=conf,
                         file=f"receipts/{rid}.jpg")


def _write_receipts(folder: Path, recs: list[ReceiptRecord]) -> None:
    rc.write_records(folder, ReceiptRecordsFile(records=recs))


async def test_module_view_through_main_app(env, client):
    _, event, folder = env
    _write_receipts(folder, [_receipt(1)])
    r = await client.get(_u(event, "receipts"))
    assert r.status_code == 200 and r.json()["module"] == "receipts" and r.headers["cache-control"] == "no-store"
    assert "check" not in r.json()
    for gone in ("pumui", "gyeolui", "nothing/inputs", "pumui/inputs", "gyeolui/inputs"):
        assert (await client.get(_u(event, gone))).status_code == 404, gone


async def test_common_inputs_get_put(env, client):
    _, event, folder = env
    r = await client.get(_u(event, "receipts/inputs"))
    assert r.status_code == 200 and r.json()["saved"] is False and r.json()["inputs"] == {}
    sha = r.json()["sha256"]
    r = await client.put(_u(event, "receipts/inputs"), json={"inputs": {}, "base_sha256": sha})
    assert r.status_code == 200 and r.json()["saved"] is True
    assert ReceiptsInputs.model_validate_json(paths.inputs_path(folder, "receipts").read_bytes()) == ReceiptsInputs()
    r = await client.put(_u(event, "receipts/inputs"), json={"inputs": {}, "base_sha256": sha})
    assert r.status_code == 409                                  # 옛 해시 → CAS 충돌


async def test_closed_accounting_module_is_404(env, client, monkeypatch):
    _, event, _ = env
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "notice")
    assert (await client.get(_u(event, "receipts"))).status_code == 404
    assert (await client.get(_u(event, "receipts/inputs"))).status_code == 404
    assert (await client.get("/api/uwin/check")).status_code == 404


# ---- 일정 하위 상태(8장) ---------------------------------------------------------------------------------

async def test_schedule_progress_labels(env, client):
    _, event, folder = env
    _write_receipts(folder, [_receipt(1), _receipt(2, status="uploaded")])
    r = await client.get(f"/api/events/{event.id}/schedule")
    tasks = {t["key"]: t for t in r.json()["tasks"]}
    assert tasks["receipts_collect"]["progress"] == "확정 1/2"
    assert not {"pumui", "pumui_submit", "gyeolui", "gyeolui_submit"} & set(tasks)
    assert tasks["internal_approval"]["progress"] is None
    assert "가상상회" not in r.text                                    # 상호를 싣지 않는다


async def test_schedule_progress_absent_when_modules_closed(env, client, monkeypatch):
    _, event, folder = env
    _write_receipts(folder, [_receipt(1)])
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    tasks = {t["key"]: t for t in (await client.get(f"/api/events/{event.id}/schedule")).json()["tasks"]}
    assert all(t["progress"] is None and t["done_hint"] is False for t in tasks.values())


def test_planned_task_new_fields_have_defaults():
    f = PlannedTask.model_fields
    assert f["progress"].default is None and f["done_hint"].default is False
