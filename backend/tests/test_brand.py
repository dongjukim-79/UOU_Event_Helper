"""학교 서체(윤고딕) 제공 API 시험. 실제 윤고딕 파일 대신 가짜 파일을 쓴다."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_mod
from app.api import brand as brand_api
from app.contracts import Settings
from app.main import HEADER, create_app

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
FAKE = b"\x00\x01\x00\x00fake-ttf"


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture(autouse=True)
def no_repo_fonts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 개발 PC에 있는 진짜 서체 폴더를 보지 않도록 기본 위치를 빈 자리로 돌린다.
    monkeypatch.setattr(brand_api, "DEFAULT_FONT_DIR", tmp_path / "no-repo-fonts")


@pytest.fixture
def fonts(tmp_path: Path) -> Path:
    d = tmp_path / "fonts"
    d.mkdir()
    for name in ("YDYGO135.ttf", "YDYGO155.ttf", "YDYGO165.ttf", "YDYGO115.ttf"):
        (d / name).write_bytes(FAKE + name.encode())
    (tmp_path / "secret.txt").write_text("비밀", encoding="utf-8")
    return d


def client_for(cfg: Path, *, font_dir: Path | None = None, auth: bool = True) -> TestClient:
    settings_mod.save(Settings(brand_font_dir=str(font_dir) if font_dir else None), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN} if auth else {})


def test_css_lists_three_weights(cfg: Path, fonts: Path):
    r = client_for(cfg, font_dir=fonts).get("/api/brand/fonts.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
    css = r.text
    assert css.count("@font-face") == 3
    assert '"YoonGothic"' in css
    for name, weight in (("YDYGO135.ttf", 400), ("YDYGO155.ttf", 600), ("YDYGO165.ttf", 700)):
        assert f'url("/api/brand/fonts/{name}")' in css
        assert f"font-weight: {weight};" in css
    assert "YDYGO115" not in css


def test_css_skips_missing_file(cfg: Path, fonts: Path):
    (fonts / "YDYGO155.ttf").unlink()
    css = client_for(cfg, font_dir=fonts).get("/api/brand/fonts.css").text
    assert css.count("@font-face") == 2
    assert "YDYGO155" not in css


def test_css_empty_when_folder_missing(cfg: Path, tmp_path: Path):
    c = client_for(cfg, font_dir=tmp_path / "없는 폴더")
    r = c.get("/api/brand/fonts.css")
    assert r.status_code == 200
    assert r.text == ""
    assert c.get("/api/brand/fonts/YDYGO135.ttf").status_code == 404


def test_default_folder_used_when_unset(cfg: Path, fonts: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(brand_api, "DEFAULT_FONT_DIR", fonts)
    c = client_for(cfg)
    assert c.get("/api/brand/fonts.css").text.count("@font-face") == 3
    assert c.get("/api/brand/fonts/YDYGO165.ttf").status_code == 200


def test_css_empty_when_unset_and_no_default(cfg: Path):
    r = client_for(cfg).get("/api/brand/fonts.css")
    assert r.status_code == 200 and r.text == ""


def test_font_file_served(cfg: Path, fonts: Path):
    r = client_for(cfg, font_dir=fonts).get("/api/brand/fonts/YDYGO135.ttf")
    assert r.status_code == 200
    assert r.content == FAKE + b"YDYGO135.ttf"
    assert r.headers["content-type"] == "font/ttf"
    assert "max-age" in r.headers["cache-control"]


@pytest.mark.parametrize("name", ["YDYGO115.ttf", "secret.txt", "ydygo135.ttf", "YDYGO135.otf"])
def test_name_outside_allowlist(cfg: Path, fonts: Path, name: str):
    r = client_for(cfg, font_dir=fonts).get(f"/api/brand/fonts/{name}")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


@pytest.mark.parametrize("path", [
    "/api/brand/fonts/..%2Fsecret.txt",
    "/api/brand/fonts/..%2F..%2Fconfig%2Fsettings.json",
    "/api/brand/fonts/%2Fetc%2Fpasswd",
    "/api/brand/fonts/YDYGO135.ttf%00.txt",
    "/api/brand/fonts/..\\secret.txt",
    "/api/brand/fonts/../../secret.txt",
])
def test_path_traversal_blocked(cfg: Path, fonts: Path, path: str):
    r = client_for(cfg, font_dir=fonts).get(path)
    assert r.status_code == 404
    assert "비밀" not in r.text


@pytest.mark.parametrize("path", ["/api/brand/fonts.css", "/api/brand/fonts/YDYGO135.ttf"])
def test_needs_auth(cfg: Path, fonts: Path, path: str):
    r = client_for(cfg, font_dir=fonts, auth=False).get(path)
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


def test_cookie_auth_works(cfg: Path, fonts: Path):
    # 화면은 <link>로 부르므로 헤더 없이 쿠키만 든다.
    c = client_for(cfg, font_dir=fonts, auth=False)
    c.cookies.set("ueh_session", TOKEN)
    assert c.get("/api/brand/fonts.css").text.count("@font-face") == 3
    assert c.get("/api/brand/fonts/YDYGO155.ttf").status_code == 200


def test_bad_host_blocked(cfg: Path, fonts: Path):
    r = client_for(cfg, font_dir=fonts).get("/api/brand/fonts.css", headers={"host": "evil.example:8765"})
    assert r.status_code == 403


def test_settings_roundtrip_brand_font_dir(cfg: Path, fonts: Path):
    c = client_for(cfg)
    body = c.get("/api/settings").json()["settings"]
    assert body["brand_font_dir"] is None
    body["brand_font_dir"] = f"  {fonts}  "
    r = c.put("/api/settings", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["brand_font_dir"] == str(fonts)
    assert c.get("/api/brand/fonts.css").text.count("@font-face") == 3
    body["brand_font_dir"] = "  "
    assert c.put("/api/settings", json=body).json()["settings"]["brand_font_dir"] is None
    body["brand_font_dir"] = "relative/fonts"
    r = c.put("/api/settings", json=body)
    assert r.status_code == 422


def test_old_settings_file_still_loads(cfg: Path):
    # brand_font_dir 가 없는 예전 settings.json
    (cfg / "settings.json").write_text('{"events_root": null}', encoding="utf-8")
    assert settings_mod.load(cfg).brand_font_dir is None


# ---- 검토 지적 회귀 시험 ----

def test_symlink_font_not_served(cfg: Path, tmp_path: Path):
    """이름이 허용 목록과 같아도 심볼릭 링크면 폴더 밖 파일을 내주지 않는다."""
    d = tmp_path / "linkfonts"
    d.mkdir()
    (tmp_path / "secret2.txt").write_text("SECRET", encoding="utf-8")
    (d / "YDYGO135.ttf").symlink_to(tmp_path / "secret2.txt")
    # 서체 표시로 시작하는 파일이어도 링크면 막는다.
    (tmp_path / "outside.ttf").write_bytes(FAKE + b"outside")
    (d / "YDYGO155.ttf").symlink_to(tmp_path / "outside.ttf")
    c = client_for(cfg, font_dir=d)
    for name in ("YDYGO135.ttf", "YDYGO155.ttf"):
        r = c.get(f"/api/brand/fonts/{name}")
        assert r.status_code == 404
        assert "SECRET" not in r.text and "outside" not in r.text
    r = c.get("/api/brand/fonts/./YDYGO135.ttf")
    assert r.status_code == 404 and "SECRET" not in r.text
    assert c.get("/api/brand/fonts.css").text == ""


def test_non_font_file_not_served(cfg: Path, tmp_path: Path):
    """허용된 이름의 일반 파일이라도 TTF/OTF 표시가 없으면 내주지 않는다."""
    d = tmp_path / "plainfonts"
    d.mkdir()
    (d / "YDYGO135.ttf").write_text("SECRET not a font", encoding="utf-8")
    (d / "YDYGO165.ttf").write_bytes(b"OTTO" + b"cff-font")
    c = client_for(cfg, font_dir=d)
    assert c.get("/api/brand/fonts/YDYGO135.ttf").status_code == 404
    assert c.get("/api/brand/fonts/YDYGO165.ttf").status_code == 200
    css = c.get("/api/brand/fonts.css").text
    assert css.count("@font-face") == 1 and "YDYGO165" in css


def test_symlinked_font_folder_still_works(cfg: Path, fonts: Path, tmp_path: Path):
    """폴더 자체를 링크로 지정한 경우는 정상 — 파일이 그 폴더 바로 아래에 있으면 된다."""
    link = tmp_path / "fonts-link"
    link.symlink_to(fonts, target_is_directory=True)
    c = client_for(cfg, font_dir=link)
    assert c.get("/api/brand/fonts/YDYGO135.ttf").status_code == 200


@pytest.mark.parametrize("value", ["~nosuchuser_zz_ueh/f", "/tmp/\x00x", "/tmp/a\nb"])
def test_settings_rejects_unusable_font_dir(cfg: Path, value: str):
    """없는 사용자 홈·제어 문자 경로는 500·저장 대신 422로 막는다."""
    c = client_for(cfg)
    body = c.get("/api/settings").json()["settings"]
    body["brand_font_dir"] = value
    r = c.put("/api/settings", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid"
    assert settings_mod.load(cfg).brand_font_dir is None


@pytest.mark.parametrize("value", ["~nosuchuser_zz_ueh/x", "/tmp/\x00x"])
def test_bad_font_dir_in_file_falls_back(cfg: Path, value: str):
    """settings.json에 쓸 수 없는 값이 직접 들어 있어도 빈 CSS·404로 끝난다(500 아님)."""
    c = client_for(cfg)
    settings_mod.save(Settings(brand_font_dir=value), cfg)
    r = c.get("/api/brand/fonts.css")
    assert r.status_code == 200 and r.text == ""
    r = c.get("/api/brand/fonts/YDYGO135.ttf")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


@pytest.mark.parametrize("value", ["~nosuchuser_zz_ueh/ev", "/tmp/\x00ev"])
def test_events_root_rejects_unusable_path(cfg: Path, value: str):
    c = client_for(cfg)
    r = c.post("/api/setup/events-root", json={"path": value, "create": True})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid"
    body = c.get("/api/settings").json()["settings"]
    body["events_root"] = value
    r = c.put("/api/settings", json=body)
    assert r.status_code == 422, r.text
