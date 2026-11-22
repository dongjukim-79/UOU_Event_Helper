"""폴더 선택 창·폴더 열기(app.oslocal, /api/system/*) 시험. 실제 창·프로그램은 띄우지 않는다 — run_command를 가짜로 바꾼다."""
from __future__ import annotations

import base64
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import oslocal
from app import settings as settings_mod
from app.contracts import Settings
from app.main import COOKIE, HEADER, create_app

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


class FakeRunner:
    def __init__(self, result: oslocal.CommandResult | Exception | None = None):
        self.calls: list[tuple[list[str], float, dict | None]] = []
        self.result = result or oslocal.CommandResult(0, "", "")

    def __call__(self, argv, *, timeout, env=None):
        self.calls.append((list(argv), timeout, env))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def fake(monkeypatch):
    f = FakeRunner()
    monkeypatch.setattr(oslocal, "run_command", f)
    return f


def _plat(monkeypatch, name: str):
    monkeypatch.setattr(oslocal, "platform_name", lambda: name)


# ---- 폴더 선택: 명령 모양 ------------------------------------------------------

def test_mac_command_shape(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    picked = tmp_path / "행사 자료"
    picked.mkdir()
    fake.result = oslocal.CommandResult(0, f"{picked}/\n", "")
    r = oslocal.pick_folder("events_root", str(tmp_path))
    assert r == oslocal.PickResult(str(picked), False)
    argv, timeout, env = fake.calls[0]
    assert argv[0] == "osascript"
    script = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
    assert "tell me to activate" in script
    assert not any("System Events" in s for s in script)
    # 제목·처음 폴더는 스크립트 글자가 아니라 인자로 넘긴다
    assert argv[-2:] == [oslocal.PROMPTS["events_root"], str(tmp_path)]
    assert not any(str(tmp_path) in s for s in script)
    assert timeout == oslocal.PICK_TIMEOUT_S


def test_mac_cancel(monkeypatch, fake):
    _plat(monkeypatch, "mac")
    fake.result = oslocal.CommandResult(1, "", "execution error: User canceled. (-128)")
    assert oslocal.pick_folder("font") == oslocal.PickResult(None, True)


def test_mac_other_error_is_plain_message(monkeypatch, fake):
    _plat(monkeypatch, "mac")
    fake.result = oslocal.CommandResult(1, "", "execution error: something (-1700)")
    r = oslocal.pick_folder("other")
    assert not r.cancelled and r.path is None and r.error == oslocal.MSG_FAILED


def test_initial_only_existing_dir(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    fake.result = oslocal.CommandResult(1, "", "(-128)")
    f = tmp_path / "a.txt"
    f.write_text("x")
    for bad in [str(tmp_path / "없는폴더"), str(f), "상대/경로", "/tmp/a\x00b", ""]:
        oslocal.pick_folder("other", bad)
        argv = fake.calls[-1][0]
        assert argv[-1] == oslocal.PROMPTS["other"], bad
    oslocal.pick_folder("other", str(tmp_path))
    assert fake.calls[-1][0][-1] == str(tmp_path)


def test_windows_command_shape(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "windows")
    monkeypatch.setattr(oslocal, "which", lambda n: None)
    fake.result = oslocal.CommandResult(0, str(tmp_path), "")
    r = oslocal.pick_folder("retro_share", str(tmp_path))
    assert r.path == str(tmp_path)
    argv, _, env = fake.calls[0]
    assert argv[0] == "powershell"
    assert "-STA" in argv and "-NoProfile" in argv
    script = base64.b64decode(argv[argv.index("-EncodedCommand") + 1]).decode("utf-16-le")
    assert "IFileDialog" in script and "0x20u" in script        # FOS_PICKFOLDERS
    assert "FolderBrowserDialog" in script                       # 대체
    # 사용자 값은 스크립트에 섞지 않고 환경 변수로
    assert str(tmp_path) not in script
    assert env == {"UEH_PICK_TITLE": oslocal.PROMPTS["retro_share"], "UEH_PICK_INITIAL": str(tmp_path)}


def test_windows_cancel(monkeypatch, fake):
    _plat(monkeypatch, "windows")
    fake.result = oslocal.CommandResult(0, oslocal.WIN_CANCEL, "")
    assert oslocal.pick_folder("other") == oslocal.PickResult(None, True)


def test_linux_zenity_then_kdialog_then_none(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "linux")
    have = {"zenity"}
    monkeypatch.setattr(oslocal, "which", lambda n: f"/usr/bin/{n}" if n in have else None)
    fake.result = oslocal.CommandResult(1, "", "")
    assert oslocal.pick_folder("other", str(tmp_path)).cancelled
    argv = fake.calls[-1][0]
    assert argv[:3] == ["zenity", "--file-selection", "--directory"]
    assert f"--filename={tmp_path}/" in argv
    have.clear()
    have.add("kdialog")
    oslocal.pick_folder("other", str(tmp_path))
    assert fake.calls[-1][0] == ["kdialog", "--title", oslocal.PROMPTS["other"], "--getexistingdirectory", str(tmp_path)]
    have.clear()
    n = len(fake.calls)
    r = oslocal.pick_folder("other")
    assert r.error == oslocal.MSG_UNSUPPORTED and len(fake.calls) == n


def test_timeout_and_missing_program(monkeypatch, fake):
    _plat(monkeypatch, "mac")
    fake.result = subprocess.TimeoutExpired(["osascript"], 300)
    assert oslocal.pick_folder("other").error == oslocal.MSG_TIMEOUT
    fake.result = FileNotFoundError("osascript")
    assert oslocal.pick_folder("other").error == oslocal.MSG_UNSUPPORTED


def test_picked_not_a_folder(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    fake.result = oslocal.CommandResult(0, str(tmp_path / "없음") + "\n", "")
    assert oslocal.pick_folder("other").error == oslocal.MSG_NOT_FOLDER


def test_only_one_window_at_a_time(monkeypatch, tmp_path):
    _plat(monkeypatch, "mac")
    started = threading.Event()
    release = threading.Event()

    def slow(argv, *, timeout, env=None):
        started.set()
        release.wait(5)
        return oslocal.CommandResult(1, "", "(-128)")

    monkeypatch.setattr(oslocal, "run_command", slow)
    out: list = []
    t = threading.Thread(target=lambda: out.append(oslocal.pick_folder("other")))
    t.start()
    assert started.wait(5)
    second = oslocal.pick_folder("other")
    assert second.error == oslocal.MSG_BUSY and not second.cancelled
    release.set()
    t.join(5)
    assert out[0].cancelled
    # 잠금이 풀려 다시 열 수 있다
    assert oslocal.pick_folder("other").cancelled


def test_clean_picked():
    assert oslocal._clean_picked("/Users/x/a/\n") == "/Users/x/a"
    assert oslocal._clean_picked("/") == "/"
    assert oslocal._clean_picked("C:\\") == "C:\\"
    assert oslocal._clean_picked("D:\\행사\\") == "D:\\행사"


# ---- 폴더 열기 ------------------------------------------------------------------

def test_open_folder_inside_roots(monkeypatch, fake, tmp_path):
    root = tmp_path / "events"
    sub = root / "2026 공유회"
    sub.mkdir(parents=True)
    for plat, exe in [("mac", "open"), ("windows", "explorer"), ("linux", "xdg-open")]:
        _plat(monkeypatch, plat)
        monkeypatch.setattr(oslocal, "which", lambda n: "/usr/bin/" + n)
        assert oslocal.open_folder(sub, [root]).ok
        assert fake.calls[-1][0] == [exe, str(sub.resolve())]


def test_open_folder_rejects_outside_and_missing(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    root = tmp_path / "events"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    assert oslocal.open_folder(other, [root]).error == oslocal.MSG_OPEN_DENIED
    # ..로 빠져나가기
    assert oslocal.open_folder(str(root / ".." / "other"), [root]).error == oslocal.MSG_OPEN_DENIED
    assert oslocal.open_folder(root / "없음", [root]).error == oslocal.MSG_OPEN_MISSING
    f = root / "a.txt"
    f.write_text("x")
    assert oslocal.open_folder(f, [root]).error == oslocal.MSG_OPEN_MISSING
    assert oslocal.open_folder("상대", [root]).error == oslocal.MSG_OPEN_MISSING
    assert fake.calls == []


def test_open_folder_symlink_escape(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    root = tmp_path / "events"
    root.mkdir()
    outside = tmp_path / "secret"
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    assert oslocal.open_folder(root / "link", [root]).error == oslocal.MSG_OPEN_DENIED


def test_open_folder_failure(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    fake.result = oslocal.CommandResult(1, "", "boom")
    assert oslocal.open_folder(tmp_path, [tmp_path]).error == oslocal.MSG_OPEN_FAILED
    _plat(monkeypatch, "windows")   # 탐색기는 잘 열어도 1
    assert oslocal.open_folder(tmp_path, [tmp_path]).ok


# ---- API ------------------------------------------------------------------------

EVENT = {
    "title": "시험 공유회",
    "kind": "공유회",
    "starts_at": "2026-12-04T14:00:00+09:00",
    "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "budget": {"source": "가상사업비", "items": []},
}


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "events"
    d.mkdir()
    return d


def _client(cfg: Path, *, auth: bool = True, mcp_token: str | None = None) -> TestClient:
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist", mcp_token=mcp_token)
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN} if auth else {})


@pytest.fixture
def client(cfg, root) -> TestClient:
    settings_mod.save(Settings(events_root=str(root)), cfg)
    return _client(cfg)


def test_api_pick_folder(monkeypatch, fake, client, tmp_path):
    _plat(monkeypatch, "mac")
    fake.result = oslocal.CommandResult(0, f"{tmp_path}/\n", "")
    r = client.post("/api/system/pick-folder", json={"purpose": "events_root", "initial": str(tmp_path)})
    assert r.status_code == 200
    assert r.json() == {"path": str(tmp_path), "cancelled": False, "error": None}
    fake.result = oslocal.CommandResult(1, "", "(-128)")
    assert client.post("/api/system/pick-folder", json={"purpose": "font"}).json() == \
        {"path": None, "cancelled": True, "error": None}
    assert client.post("/api/system/pick-folder", json={"purpose": "nope"}).status_code == 422


def test_api_open_folder(monkeypatch, fake, client, root, cfg, tmp_path):
    _plat(monkeypatch, "mac")
    ev = client.post("/api/events", json=EVENT)
    assert ev.status_code in (200, 201), ev.text
    eid = ev.json()["event"]["id"]
    r = client.post("/api/system/open-folder", json={"event_id": eid})
    assert r.json() == {"ok": True, "error": None}
    opened = Path(fake.calls[-1][0][1])
    assert opened.parent == root.resolve()
    assert client.post("/api/system/open-folder", json={"path": str(cfg)}).json()["ok"]
    outside = tmp_path / "outside"
    outside.mkdir()
    r = client.post("/api/system/open-folder", json={"path": str(outside)})
    assert r.json() == {"ok": False, "error": oslocal.MSG_OPEN_DENIED}
    assert client.post("/api/system/open-folder", json={"event_id": "없는행사"}).status_code == 404
    assert client.post("/api/system/open-folder", json={}).status_code == 422
    assert client.post("/api/system/open-folder", json={"event_id": eid, "path": str(root)}).status_code == 422


def test_api_open_folder_by_name_under_events_root(monkeypatch, fake, client, root, cfg):
    """읽지 못한 행사 폴더: 목록은 이름만 주므로 이름으로 열고, 서버가 행사 폴더 아래에서 잇는다."""
    _plat(monkeypatch, "mac")
    (root / "망가진 행사").mkdir()
    r = client.post("/api/system/open-folder", json={"folder": "망가진 행사"})
    assert r.json() == {"ok": True, "error": None}
    assert Path(fake.calls[-1][0][1]) == (root / "망가진 행사").resolve()
    assert client.post("/api/system/open-folder", json={"folder": "없음"}).json() == \
        {"ok": False, "error": oslocal.MSG_OPEN_MISSING}
    for bad in ["..", ".", "a/b", "a\\b", "../config"]:
        assert client.post("/api/system/open-folder", json={"folder": bad}).status_code == 422, bad
    assert client.post("/api/system/open-folder", json={"folder": "x", "path": str(root)}).status_code == 422


def test_api_open_folder_by_name_needs_events_root(monkeypatch, fake, cfg):
    _plat(monkeypatch, "mac")
    settings_mod.save(Settings(), cfg)
    c = _client(cfg)
    assert c.post("/api/system/open-folder", json={"folder": "x"}).status_code == 412


def test_api_requires_session_and_same_origin(monkeypatch, fake, cfg, root):
    _plat(monkeypatch, "mac")
    settings_mod.save(Settings(events_root=str(root)), cfg)
    c = _client(cfg, auth=False)
    for path, body in [("/api/system/pick-folder", {"purpose": "other"}), ("/api/system/open-folder", {"path": str(root)})]:
        assert c.post(path, json=body).status_code == 403
        # 쿠키만 든 다른 주소의 요청(CSRF)은 막는다
        c.cookies.set(COOKIE, TOKEN)
        r = c.post(path, json=body, headers={"origin": "http://127.0.0.1:9999", "sec-fetch-site": "same-site"})
        assert r.status_code == 403
        r = c.post(path, json=body)     # 출처 표시 없음 → 막는다
        assert r.status_code == 403
        r = c.post(path, json=body, headers={"origin": BASE, "sec-fetch-site": "same-origin"})
        assert r.status_code == 200
        c.cookies.clear()
    # 다른 Host(DNS 리바인딩)
    c2 = _client(cfg)
    assert c2.post("/api/system/pick-folder", json={"purpose": "other"}, headers={"host": "evil.example:8765"}).status_code == 403
    assert fake.calls and all(call[0][0] in ("osascript", "open") for call in fake.calls)


def test_api_mcp_token_cannot_open_windows(monkeypatch, fake, cfg, root):
    _plat(monkeypatch, "mac")
    settings_mod.save(Settings(events_root=str(root)), cfg)
    c = _client(cfg, auth=False, mcp_token="mcp-token-0123456789")
    for path, body in [("/api/system/pick-folder", {"purpose": "other"}), ("/api/system/open-folder", {"path": str(root)})]:
        assert c.post(path, json=body, headers={HEADER: "mcp-token-0123456789"}).status_code == 403
    assert fake.calls == []


# ---- 보안 보강: 네트워크 경로·맥 꾸러미 폴더 -------------------------------------

def test_unc_paths_rejected_before_touching_disk(monkeypatch, fake, tmp_path):
    touched = []
    real_is_dir = oslocal.Path.is_dir
    monkeypatch.setattr(oslocal.Path, "is_dir", lambda self: touched.append(str(self)) or real_is_dir(self))
    for raw in ["\\\\srv\\share\\x", "//srv/share/x"]:
        assert oslocal.open_folder(raw, [tmp_path]).ok is False
        assert oslocal._valid_initial(raw) is None
    assert touched == []
    assert fake.calls == []


def test_mac_package_folder_is_revealed_not_launched(monkeypatch, fake, tmp_path):
    _plat(monkeypatch, "mac")
    app_dir = tmp_path / "Evil.app"
    (app_dir / "Contents").mkdir(parents=True)
    plain = tmp_path / "행사A"
    plain.mkdir()
    disguised = tmp_path / "보통이름"
    (disguised / "Contents").mkdir(parents=True)
    (disguised / "Contents" / "Info.plist").write_text("x")
    assert oslocal.open_folder(app_dir, [tmp_path]).ok
    assert oslocal.open_folder(plain, [tmp_path]).ok
    assert oslocal.open_folder(disguised, [tmp_path]).ok
    argvs = [c[0] for c in fake.calls]
    assert argvs[0][:2] == ["open", "-R"]
    assert argvs[1] == ["open", str(plain.resolve())]
    assert argvs[2][:2] == ["open", "-R"]
