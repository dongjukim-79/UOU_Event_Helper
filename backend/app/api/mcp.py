"""MCP 커넥터 접근 설정(설정 화면) — docs/mcp-design.md 5-5·9장.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/mcp/access | AccessView(수준·발급 시각·session.json 위치·등록 문구). 토큰 값은 내주지 않는다 |
| PUT | /api/mcp/access | AccessUpdate{level} → 수준 저장(mcp_access.json) + 토큰 새로 발급 + session.json 다시 쓰기 |

브라우저 토큰으로만 부른다 — MCP 토큰은 이 경로를 허용 목록에 두지 않는다(main._guard).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app import mcp_access
from app.api.deps import config_dir

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class RegisterHint(BaseModel):
    """등록 문구(화면에 보여 주고 복사만 한다 — 앱은 사용자 설정 파일을 고치지 않는다)."""
    command: str                     # 다리 실행 파일(같은 venv의 uou-event-helper-mcp)
    desktop_json: str                # claude_desktop_config.json 파일 전체(파일이 없거나 비었을 때)
    desktop_entry: str               # 이미 있는 mcpServers { } 안에 더할 "uou-event-helper": {...} 한 항목
    desktop_config_path: str         # 이 PC(OS)의 Claude 데스크톱 설정 파일 위치(사람에게 보여 줄 꼴)
    bridge_level: str                # 등록 문구의 다리 수준(read | draft)
    bridge_installed: bool           # 이 가상환경에 연결 다리(mcp 패키지·실행 파일)가 설치돼 있는가
    install_command: str             # 연결 다리 설치 한 줄(이 PC의 절대 경로·이 앱의 파이썬)
    platform: str                    # mac | windows | linux — 화면 안내(재시작 방법 등)에 쓴다
    claude_code: str                 # claude mcp add 한 줄


class AccessScreen(mcp_access.AccessView):
    registration: RegisterHint


BACKEND_DIR = Path(__file__).resolve().parents[2]     # app/api/mcp.py → backend/


def bridge_command() -> str:
    exe = Path(sys.executable).with_name("uou-event-helper-mcp" + (".exe" if os.name == "nt" else ""))
    return str(exe)


def platform_name() -> str:
    if os.name == "nt":
        return "windows"
    return "mac" if sys.platform == "darwin" else "linux"


def desktop_config_path(plat: str | None = None) -> str:
    """Claude 데스크톱 설정 파일 위치(OS별). 사람에게 보여 주는 꼴이라 ~·%APPDATA%를 그대로 둔다."""
    plat = plat or platform_name()
    if plat == "windows":
        return r"%APPDATA%\Claude\claude_desktop_config.json"
    if plat == "mac":
        return "~/Library/Application Support/Claude/claude_desktop_config.json"
    return "~/.config/Claude/claude_desktop_config.json"


def install_command(plat: str | None = None) -> str:
    """연결 다리 설치 한 줄 — 앱이 돌고 있는 그 파이썬(backend/.venv)과 이 PC의 backend 절대 경로로."""
    plat = plat or platform_name()
    target = f"{BACKEND_DIR}[mcp]"
    if plat == "windows":
        return f'& "{sys.executable}" -m pip install -e "{target}"'
    return f'"{sys.executable}" -m pip install -e "{target}"'


def bridge_installed() -> bool:
    import importlib
    import importlib.util
    importlib.invalidate_caches()          # 앱을 켠 뒤 설치했어도 화면을 새로 고치면 '설치됨'으로 보이게
    try:
        has_sdk = importlib.util.find_spec("mcp") is not None
    except (ImportError, ValueError):
        has_sdk = False
    return has_sdk and Path(bridge_command()).exists()


def register_hint(level: str) -> RegisterHint:
    """다리 수준(brief·write → draft)과, 앱이 기본 밖 설정 폴더로 켜졌으면 그 폴더(UOU_EVENT_HELPER_CONFIG_DIR)를
    env에 넣는다 — 다리가 같은 session.json을 읽게. 비밀값은 넣지 않는다."""
    import json
    import shlex
    from app.settings import ENV_CONFIG_DIR
    cmd = bridge_command()
    bridge_level = "draft" if level in ("brief", "write") else "read"
    env = {"UOU_EVENT_HELPER_MCP_LEVEL": bridge_level}
    if os.environ.get(ENV_CONFIG_DIR):
        env[ENV_CONFIG_DIR] = str(Path(os.environ[ENV_CONFIG_DIR]).expanduser())
    item = {"command": cmd, "args": [], "env": env}
    desktop = json.dumps({"mcpServers": {"uou-event-helper": item}}, ensure_ascii=False, indent=2)
    # 이미 있는 mcpServers { } 안에 넣을 한 항목. 파일 안 들여쓰기(4칸)에 맞춘다
    body = json.dumps(item, ensure_ascii=False, indent=2).replace("\n", "\n    ")
    entry = f'    "uou-event-helper": {body}'
    q = (lambda v: f'"{v}"' if " " in v else v) if os.name == "nt" else shlex.quote
    flags = " ".join(f"-e {q(f'{k}={v}')}" for k, v in env.items())
    code = f"claude mcp add uou-event-helper -s user {flags} -- {q(cmd)}"
    plat = platform_name()
    return RegisterHint(command=cmd, desktop_json=desktop, desktop_entry=entry,
                        desktop_config_path=desktop_config_path(plat), bridge_level=bridge_level,
                        bridge_installed=bridge_installed(), install_command=install_command(plat),
                        platform=plat, claude_code=code)


def _state(request: Request) -> mcp_access.McpAccess:
    m = getattr(request.app.state, "mcp", None)
    if m is None:
        m = request.app.state.mcp = mcp_access.McpAccess.start(config_dir(request))
    return m


def _view(request: Request) -> AccessScreen:
    m = _state(request)
    session = getattr(request.app.state, "session_file", None)
    return AccessScreen(level=m.level, enabled=m.token is not None, issued_at=m.issued_at,
                        session_file=str(session) if session else None, registration=register_hint(m.level))


@router.get("/access", response_model=AccessScreen)
def get_access(request: Request) -> AccessScreen:
    return _view(request)


@router.put("/access", response_model=AccessScreen)
def put_access(request: Request, body: mcp_access.AccessUpdate) -> AccessScreen:
    """수준을 바꾸고 토큰을 새로 발급한다(옛 토큰은 바로 못 쓴다). 다리는 다음 호출에서 session.json을 다시 읽는다."""
    m = _state(request)
    mcp_access.save_level(config_dir(request), body.level)
    m.reissue(body.level)
    session = getattr(request.app.state, "session_file", None)
    info = getattr(request.app.state, "session_info", None)
    if session is not None and info is not None:
        mcp_access.write_session_file(Path(session), info["port"], request.app.state.token, info["pid"], m)
    return _view(request)
