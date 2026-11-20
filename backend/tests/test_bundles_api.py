"""양식 묶음 API 시험. main.py에는 아직 등록되지 않았으므로 시험 앱에 직접 붙인다."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.bundles import api as bundles_api
from app.bundles import kordoc_adapter, skeleton
from app.prompting import skeleton as d_skeleton
from app.bundles.store import BUILTIN_ID
from app.main import HEADER, create_app
from tests.test_bundles import SECRETS, all_text, make_hwpx

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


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
    app.include_router(bundles_api.router)
    # SPA 잡이 경로(GET /{path})보다 앞에 오도록 방금 붙인 묶음 라우터를 맨 앞으로 옮긴다
    # (통합 단계에서는 main.py가 spa 정의 전에 include하므로 필요 없다)
    routes = app.router.routes
    routes.insert(0, routes.pop())
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


def test_list_and_builtin_readonly(client: TestClient):
    r = client.get("/api/bundles")
    assert r.status_code == 200
    assert r.json()[0]["id"] == BUILTIN_ID and r.json()[0]["builtin"] is True
    r = client.put(f"/api/bundles/{BUILTIN_ID}", json={"name": "바꿈"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    r = client.delete(f"/api/bundles/{BUILTIN_ID}")
    assert r.status_code == 403
    r = client.put(f"/api/bundles/{BUILTIN_ID}/kinds/plan", files={"file": ("a.hwpx", make_hwpx())})
    assert r.status_code == 403
    assert client.get("/api/bundles/nope").status_code == 404


def test_create_clone_upload_export_import(client: TestClient, cfg: Path):
    r = client.post("/api/bundles", json={"name": "우리 부서", "from": BUILTIN_ID})
    assert r.status_code == 201, r.text
    bid = r.json()["bundle"]["id"]
    assert r.json()["bundle"]["options"]["coop_presets"]

    r = client.put(f"/api/bundles/{bid}", json={"dept_label": "예시부서", "official": {"org": "예시기관"}})
    assert r.status_code == 200 and r.json()["official"]["org"] == "예시기관"
    assert r.json()["view"]["has_official"] is True

    r = client.put(f"/api/bundles/{bid}/kinds/plan", files={"file": ("가상 계획서.hwpx", make_hwpx(),
                                                                     "application/octet-stream")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["view"]["kinds"] == ["plan"] and body["removed_elements"]["footer"] == 1
    assert "BinData/image1.png" in body["dropped_files"]
    stored = (cfg / "bundles" / bid / "kinds" / "plan.hwpx").read_bytes()
    for s in SECRETS:
        assert s not in all_text(stored)

    assert client.put(f"/api/bundles/{bid}/guide/plan", json={"text": "덧붙임"}).json() == {"text": "덧붙임"}
    assert client.get(f"/api/bundles/{bid}/guide/plan").json()["text"] == "덧붙임"

    sk = client.get(f"/api/bundles/{bid}/skeleton/plan").json()
    assert sk["overridden"] is False and sk["text"] == sk["default"] == skeleton.default_skeleton("plan")
    new = sk["default"].replace("## 3. 소요 예산", "## 3. 예산")
    sk = client.put(f"/api/bundles/{bid}/skeleton/plan", json={"text": new}).json()
    assert sk["overridden"] is True and "## 3. 예산" in sk["text"]
    r = client.put(f"/api/bundles/{bid}/skeleton/plan", json={"text": "# 계획\n"})
    assert r.status_code == 422 and "〔표:개요〕" in r.json()["error"]
    locked = client.get(f"/api/bundles/{bid}/skeleton/budget_table").json()
    assert locked["locked_reason"] and locked["default"] == ""
    coop = client.get(f"/api/bundles/{bid}/skeleton/coop_letter").json()   # D와 같이 덮어쓸 수 있다
    assert coop["locked_reason"] is None and coop["default"] == d_skeleton.default_skeleton("coop_letter")

    r = client.get(f"/api/bundles/{bid}/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"]
    data = r.content
    for s in SECRETS:
        assert s not in all_text(data)

    r = client.post("/api/bundles/import", files={"file": ("bundle.zip", data, "application/zip")})
    assert r.status_code == 201, r.text
    imp = r.json()["view"]
    assert imp["id"] != bid and imp["kinds"] == ["plan"] and imp["guidance"] == ["plan"]
    assert imp["skeleton_overrides"] == ["plan"] and imp["has_official"] is True

    assert client.delete(f"/api/bundles/{imp['id']}").status_code == 204
    assert client.get(f"/api/bundles/{imp['id']}").status_code == 404


def test_upload_limits_and_errors(client: TestClient):
    bid = client.post("/api/bundles", json={"name": "한도"}).json()["bundle"]["id"]
    big = b"PK\x03\x04" + b"0" * (20 * 1024 * 1024 + 200 * 1024)
    r = client.put(f"/api/bundles/{bid}/kinds/plan", files={"file": ("big.hwpx", big)})
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    r = client.put(f"/api/bundles/{bid}/kinds/plan", content=b"raw", headers={"content-type": "application/octet-stream"})
    assert r.status_code == 422
    r = client.put(f"/api/bundles/{bid}/kinds/plan", files={"other": ("a.hwpx", make_hwpx())})
    assert r.status_code == 422 and "file" in r.json()["error"]
    r = client.put(f"/api/bundles/{bid}/kinds/plan", files={"file": ("old.hwp", b"HWP Document File V3.00 xx")})
    assert r.status_code == 422 and "HWPX" in r.json()["error"]
    r = client.put(f"/api/bundles/{bid}/kinds/nope", files={"file": ("a.hwpx", make_hwpx())})
    assert r.status_code == 404


def test_import_path_escape_rejected(client: TestClient):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("bundle.json", '{"id": "x", "name": "x"}')
        z.writestr("../../evil.md", "x")
    r = client.post("/api/bundles/import", files={"file": ("b.zip", buf.getvalue())})
    assert r.status_code == 422 and "밖을 가리킵니다" in r.json()["error"]


def test_upload_requires_token(cfg: Path):
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.include_router(bundles_api.router)
    c = TestClient(app, base_url=BASE)
    assert c.get("/api/bundles").status_code == 403
