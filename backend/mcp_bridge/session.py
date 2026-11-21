"""앱 주소·토큰 읽기(docs/mcp-design.md 8-2).

- 위치 규칙은 앱 `app.settings.config_dir()`과 같다: 환경변수 `UOU_EVENT_HELPER_CONFIG_DIR`가 있으면 그것,
  없으면 `platformdirs.user_config_dir("UOU_Event_Helper", appauthor=False)`
  (macOS `~/Library/Application Support/UOU_Event_Helper/`). import 금지 때문에 몇 줄로 다시 적는다.
- session.json(앱이 0600으로 씀): `{"port", "token"(브라우저 전용 — 다리는 읽지 않는다), "pid",
  "mcp_token", "mcp_level"}`.
- 파일이 없거나 깨졌거나 pid가 죽었으면 `app_not_running`. `mcp_token`이 null이면 `connector_off`.
- 다리는 앱을 대신 띄우지 않는다(12장 5).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import platformdirs

APP_NAME = "UOU_Event_Helper"
ENV_CONFIG_DIR = "UOU_EVENT_HELPER_CONFIG_DIR"
SESSION_FILE = "session.json"
APP_LEVELS = ("off", "read", "brief", "write")

MSG_NOT_RUNNING = ("행사도우미 앱이 켜져 있지 않습니다. 앱을 먼저 켜 주세요"
                   "(맥: bash scripts/run.sh, 윈도우: scripts\\run.ps1). 켠 뒤 다시 요청하면 됩니다.")
MSG_CONNECTOR_OFF = ("행사도우미 앱 설정에서 커넥터가 꺼져 있습니다. 앱 설정의 커넥터 권한을 "
                     "'읽기' 이상으로 켜 주세요.")


class SessionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Session:
    port: int
    pid: int | None
    mcp_level: str
    mcp_token: str | None = field(default=None, repr=False)   # repr·로그에 나가지 않게

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"


def config_dir() -> Path:
    env = os.environ.get(ENV_CONFIG_DIR)
    if env:
        return Path(env).expanduser()
    return Path(platformdirs.user_config_dir(APP_NAME, appauthor=False))


def session_path() -> Path:
    return config_dir() / SESSION_FILE


def pid_alive(pid: int) -> bool:
    """프로세스가 살아 있는가. 윈도우에서 os.kill(pid, 0)은 프로세스를 끝내 버리므로 쓰지 않는다."""
    if pid <= 0:
        return False
    if os.name == "nt":                                   # pragma: no cover — 윈도우 전용
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5          # 접근 거부 = 있기는 하다
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                                       # 다른 사용자 프로세스 — 있기는 하다
    except OSError:
        return False
    return True


def load_session(path: Path | None = None) -> Session:
    """session.json을 읽는다. 호출마다 부른다(앱을 다시 켜거나 설정에서 수준을 바꾸면 토큰이 바뀐다)."""
    path = path or session_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SessionError("app_not_running", MSG_NOT_RUNNING) from None
    if not isinstance(raw, dict):
        raise SessionError("app_not_running", MSG_NOT_RUNNING)
    port = raw.get("port")
    pid = raw.get("pid")
    if not isinstance(port, int) or not (0 < port < 65536):
        raise SessionError("app_not_running", MSG_NOT_RUNNING)
    if isinstance(pid, int):
        if not pid_alive(pid):
            raise SessionError("app_not_running", MSG_NOT_RUNNING)
    else:
        pid = None
    token = raw.get("mcp_token")
    level = raw.get("mcp_level")
    if level not in APP_LEVELS:
        level = "off" if not token else "read"
    if not isinstance(token, str) or not token or level == "off":
        raise SessionError("connector_off", MSG_CONNECTOR_OFF)
    return Session(port=port, pid=pid, mcp_level=level, mcp_token=token)
