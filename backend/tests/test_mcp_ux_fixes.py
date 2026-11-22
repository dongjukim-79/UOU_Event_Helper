"""MCP 연결 사용자 관점 검토 반영(ux2 mcp 갈래) — 등록 문구·설치 명령·화면 이름 일치·앱 켜는 법·칸 이름.

- 데스크톱 등록: 파일 전체 / 기존 mcpServers 안에 더할 한 항목 / OS별 설정 파일 위치를 따로 준다
- 연결 다리 설치 명령은 이 앱의 파이썬·backend 절대 경로, install.sh가 [mcp]를 설치(실패해도 계속)
- 다리 오류·지침의 이름이 설정 카드·문서 화면의 실제 이름과 같다(지어낸 단추·칸 이름 없음)
- 필수 정보가 비면 내부 칸 이름 대신 화면 칸 이름
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from app.api import mcp as mcp_api
from app.pipeline import external
from mcp_bridge import client as bridge_client
from mcp_bridge import server as bridge_server_mod  # noqa: F401 — import 가능 확인
from mcp_bridge import session as bridge_session
from mcp_bridge import texts

REPO = Path(__file__).resolve().parents[2]
FRONT = REPO / "frontend" / "src"
CARD = (FRONT / "pages" / "McpConnectorCard.tsx").read_text(encoding="utf-8")
DOC_PAGE = (FRONT / "pages" / "DocPage.tsx").read_text(encoding="utf-8")
BRIDGE_SRC = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "backend" / "mcp_bridge").glob("*.py"))
EXTERNAL_SRC = (REPO / "backend" / "app" / "pipeline" / "external.py").read_text(encoding="utf-8")


def _code(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\{/\*[\s\S]*?\*/\}", "", text)


# ---- 29·38: 등록 조각과 설정 파일 위치 ----------------------------------------------------

def test_desktop_entry_merges_into_existing_servers(monkeypatch):
    from app.settings import ENV_CONFIG_DIR
    monkeypatch.delenv(ENV_CONFIG_DIR, raising=False)
    h = mcp_api.register_hint("write")
    full = json.loads(h.desktop_json)
    # 이미 다른 커넥터가 있는 파일에 한 항목만 더한 결과가 올바른 JSON이고, 기존 항목이 남는다
    existing = '{\n  "mcpServers": {\n    "other": {"command": "x"},\n' + h.desktop_entry + "\n  }\n}"
    merged = json.loads(existing)
    assert merged["mcpServers"]["other"] == {"command": "x"}
    assert merged["mcpServers"]["uou-event-helper"] == full["mcpServers"]["uou-event-helper"]
    assert not h.desktop_entry.strip().startswith("{")         # 파일 전체 꼴이 아니다
    assert h.bridge_level == "draft" and mcp_api.register_hint("read").bridge_level == "read"


@pytest.mark.parametrize("plat,expect", [
    ("mac", "~/Library/Application Support/Claude/claude_desktop_config.json"),
    ("windows", r"%APPDATA%\Claude\claude_desktop_config.json"),
    ("linux", "~/.config/Claude/claude_desktop_config.json"),
])
def test_desktop_config_path_per_os(plat, expect):
    assert mcp_api.desktop_config_path(plat) == expect


def test_register_hint_reports_platform_and_path():
    h = mcp_api.register_hint("read")
    assert h.platform == mcp_api.platform_name()
    assert h.desktop_config_path == mcp_api.desktop_config_path(h.platform)


def test_card_shows_server_given_path_and_both_snippets():
    code = _code(CARD)
    assert "~/Library/Application Support/Claude" not in code    # 맥 경로 하드코딩 없음
    for f in ("reg.desktop_config_path", "reg.desktop_json", "reg.desktop_entry", "reg.install_command", "reg.bridge_installed"):
        assert f in code, f
    assert "설정 편집" in code and "완전히" in code and "쉼표" in code


# ---- 30: 연결 다리 설치 ---------------------------------------------------------------------

def test_install_command_uses_this_python_and_absolute_backend():
    for plat in ("mac", "linux", "windows"):
        cmd = mcp_api.install_command(plat)
        assert sys.executable in cmd and f"{mcp_api.BACKEND_DIR}[mcp]" in cmd and " -m pip install -e " in cmd
        assert Path(str(mcp_api.BACKEND_DIR)).is_absolute()
    assert mcp_api.install_command("windows").startswith("& ")
    assert (mcp_api.BACKEND_DIR / "pyproject.toml").exists()


def test_bridge_installed_flag(monkeypatch, tmp_path):
    import importlib.util
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert mcp_api.bridge_installed() is False
    assert mcp_api.register_hint("read").bridge_installed is False


def test_install_script_installs_mcp_extra_without_breaking():
    sh = (REPO / "scripts" / "install.sh").read_text(encoding="utf-8")
    assert '"$VPY" -m pip install -e "$BACKEND[mcp]"' in sh
    assert "--no-mcp" in sh
    # 실패해도 앱 설치는 계속(if 안에서 부른다)
    assert re.search(r'if "\$VPY" -m pip install -e "\$BACKEND\[mcp\]"; then', sh)


def test_install_ps1_matches_install_sh_for_mcp():
    ps = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    assert "[switch]$NoMcp" in ps and "-NoMcp" in ps
    assert '& $VPy -m pip install -e "${Backend}[mcp]"' in ps
    # 실패해도 Fail(중단)하지 않는다 — 연결 다리 블록 안에 Fail이 없다
    block = ps.split("3-0. Claude 데스크톱 연결 다리", 1)[1].split("# ---- 3-1.", 1)[0]
    assert "Fail" not in block and "Invoke-Checked" not in block


def test_bridge_installed_rechecks_after_install(monkeypatch):
    # 앱을 켠 뒤 설치해도 새로 고치면 보이게 — 찾기 전에 가져오기 캐시를 비운다
    import importlib
    called = []
    monkeypatch.setattr(importlib, "invalidate_caches", lambda: called.append(1))
    mcp_api.bridge_installed()
    assert called


def test_bridge_missing_sdk_message_has_absolute_command():
    msg = texts.install_bridge_message()
    assert sys.executable in msg and "[mcp]" in msg and str(REPO / "backend") in msg


# ---- 31·35: 범위 바꿈 → 다시 등록, 적용 안 한 범위 -------------------------------------------

def test_card_warns_reregister_and_pending():
    code = _code(CARD)
    assert "useLeaveGuard(pending" in code and "<LeaveGuardDialog" in code
    assert "needsReRegister(" in code and "다시 해야 합니다" in code
    assert "아직 적용하지 않았습니다" in code
    assert "onPendingChange" in code
    assert "한 번만 하면 됩니다" not in code


def test_read_only_note_has_no_env_var_name():
    assert "UOU_EVENT_HELPER_MCP_LEVEL" not in texts.READ_ONLY_NOTE
    assert texts.CARD_TITLE in texts.READ_ONLY_NOTE and texts.APPLY_BUTTON in texts.READ_ONLY_NOTE
    assert "껐다 켜" in texts.READ_ONLY_NOTE


# ---- 32: 확정 단추 이름 ---------------------------------------------------------------------

def test_adopt_button_names_exist_on_doc_page():
    code = _code(DOC_PAGE)
    for name in (texts.VIEW_NEW_BUTTON, texts.ADOPT_BUTTON):
        assert re.search(rf">\s*{re.escape(name)}\s*<", code), name
    assert "새 생성본이 있습니다" in code
    assert f"[{texts.VIEW_NEW_BUTTON}]" in external.APP_HINT and f"[{texts.ADOPT_BUTTON}]" in external.APP_HINT
    for src in (BRIDGE_SRC, EXTERNAL_SRC):
        assert "새 초안 비교" not in src and "비교 후 바꾸기" not in src


# ---- 33: 설정 카드 이름 ---------------------------------------------------------------------

def test_level_labels_match_card():
    m = re.search(r"MCP_LEVEL_LABELS: Record<McpLevel, string> = \{([^}]*)\}", CARD)
    assert m
    card = dict(re.findall(r"(\w+): '([^']+)'", m.group(1)))
    assert card == texts.LEVEL_LABELS == bridge_client.LEVEL_NAMES
    assert f">{texts.CARD_TITLE}<" in CARD.replace("\n", "") or texts.CARD_TITLE in CARD
    assert "허용 범위" in CARD and texts.APPLY_BUTTON in CARD


def test_level_error_names_card_and_labels():
    from mcp_bridge.client import AppClient, BridgeError
    from mcp_bridge.session import Session
    with pytest.raises(BridgeError) as e:
        AppClient._check_level(Session(port=1, pid=None, mcp_level="read", mcp_token="t"), "write")
    msg = e.value.message
    assert "커넥터 권한" not in msg
    assert texts.CARD_TITLE in msg and "허용 범위" in msg and "'읽기만'" in msg
    assert "'읽기 + 작성 지침·검사 + 초안 저장'을" in msg and f"[{texts.APPLY_BUTTON}]" in msg
    assert "커넥터 권한" not in bridge_session.MSG_CONNECTOR_OFF and texts.CARD_TITLE in bridge_session.MSG_CONNECTOR_OFF
    assert "커넥터 권한" not in BRIDGE_SRC


# ---- 34: 앱이 꺼졌을 때 -----------------------------------------------------------------------

def test_not_running_message_is_plain_and_absolute():
    msg = texts.start_app_message()
    assert msg.startswith("행사도우미 앱이 켜져 있지 않습니다. 평소 행사도우미를 켜던 방법으로")
    assert str(REPO / "scripts" / "run.sh") in msg
    win = texts.start_app_message(windows=True)
    assert "powershell -ExecutionPolicy Bypass -File" in win and "run.ps1" in win


# ---- 37: 내부 칸 이름 ---------------------------------------------------------------------

def test_missing_inputs_message_uses_screen_labels():
    msg = external.missing_message(["venue.name", "purpose"])
    assert "venue.name" not in msg and "purpose" not in msg
    assert "장소" in msg and "목적" in msg and "[기본정보 수정]" in msg
    assert "기본정보 수정" in (FRONT / "pages" / "EventPage.tsx").read_text(encoding="utf-8")
    assert "venue" not in external.missing_message(["venue.unknown_sub"])
