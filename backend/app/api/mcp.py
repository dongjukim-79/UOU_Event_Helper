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
    desktop_json: str                # claude_desktop_config.json의 mcpServers 항목
    claude_code: str                 # claude mcp add 한 줄


class AccessScreen(mcp_access.AccessView):
    registration: RegisterHint


def bridge_command() -> str:
    exe = Path(sys.executable).with_name("uou-event-helper-mcp" + (".exe" if os.name == "nt" else ""))
    return str(exe)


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
    desktop = json.dumps({"mcpServers": {"uou-event-helper": {"command": cmd, "args": [], "env": env}}},
                         ensure_ascii=False, indent=2)
    q = (lambda v: f'"{v}"' if " " in v else v) if os.name == "nt" else shlex.quote
    flags = " ".join(f"-e {q(f'{k}={v}')}" for k, v in env.items())
    code = f"claude mcp add uou-event-helper -s user {flags} -- {q(cmd)}"
    return RegisterHint(command=cmd, desktop_json=desktop, claude_code=code)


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
