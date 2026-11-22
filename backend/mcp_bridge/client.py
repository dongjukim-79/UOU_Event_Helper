"""앱 HTTP 손님 — 허용 목록·재시도·오류 꼴(docs/mcp-design.md 5-1·5-5·8-2).

- 허용 목록(메서드 + 경로 꼴 + 필요한 앱 수준 + 꼭 있어야 하는 질의 값)은 앱 `app.mcp_access._RULES`와 같은
  이중 장치다. 목록 밖 요청은 보내지 않고 바로 `not_allowed`로 끝낸다.
- 요청마다 session.json을 다시 읽는다. 401/403이면 **한 번만** 다시 읽어 재시도한다.
- 토큰은 X-Session-Token 헤더로만 보낸다. 로그·결과·오류 메시지에 싣지 않는다.
- 오류는 `BridgeError(code, message, extra)`. 앱 오류 본문 `{error, code, ...덧붙임}`을 그대로 옮긴다.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from mcp_bridge import texts
from mcp_bridge.session import MSG_NOT_RUNNING, Session, SessionError, load_session

log = logging.getLogger(__name__)

HEADER = "X-Session-Token"
TIMEOUT_S = 60.0
_RANK = {"off": 0, "read": 1, "brief": 2, "write": 3}
LEVEL_NAMES = texts.LEVEL_LABELS          # 설정 카드 선택지 이름 그대로(McpConnectorCard MCP_LEVEL_LABELS)

_SEG = r"[^/]+"
# (메서드, 경로 꼴, 필요한 앱 수준, 꼭 있어야 하는 질의 값) — 앱 app.mcp_access._RULES와 같다
RULES: list[tuple[str, re.Pattern[str], str, dict[str, str]]] = [
    ("GET", re.compile(r"/api/events"), "read", {}),
    ("GET", re.compile(r"/api/modules"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/schedule"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/artifacts"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/jobs"), "read", {}),
    ("GET", re.compile(rf"/api/jobs/{_SEG}"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}"), "read", {"view": "markers"}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/generations/{_SEG}"), "read", {"view": "markers"}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/drafts/{_SEG}"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/brief"), "brief", {}),
    ("POST", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/check"), "brief", {}),
    ("POST", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/drafts"), "write", {}),
]


class BridgeError(Exception):
    """도구 결과의 `{ok:false, error:{code, message, ...extra}}`가 된다."""

    def __init__(self, code: str, message: str, status: int | None = None, **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.status is not None:
            out["status"] = self.status
        out.update(self.extra)
        return out


def seg(value: str) -> str:
    """경로 한 토막. 빈 값·'.'·'..'·슬래시는 받지 않는다(경로 꼴 밖으로 나가지 않게)."""
    value = str(value).strip()
    if not value or value in (".", "..") or "/" in value or "\\" in value or len(value) > 200:
        raise BridgeError("invalid", f"잘못된 식별자입니다: {value[:40]!r}")
    return quote(value, safe="")


def rule_for(method: str, path: str, params: dict[str, str] | None) -> str | None:
    """허용 목록에 맞으면 필요한 앱 수준, 아니면 None."""
    params = params or {}
    for m, pat, need, q in RULES:
        if m == method and pat.fullmatch(path) and all(params.get(k) == v for k, v in q.items()):
            return need
    return None


@dataclass
class AppClient:
    """앱 HTTP 손님. 시험은 transport(httpx.MockTransport·ASGITransport)와 loader를 갈아 끼운다."""
    loader: Callable[[], Session] = load_session
    transport: httpx.AsyncBaseTransport | None = None
    timeout: float = TIMEOUT_S
    _last_level: str | None = field(default=None, init=False, repr=False)

    def session(self) -> Session:
        try:
            s = self.loader()
        except SessionError as e:
            raise BridgeError(e.code, e.message) from None
        self._last_level = s.mcp_level
        return s

    async def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, body: dict, params: dict[str, str] | None = None) -> Any:
        return await self.request("POST", path, params=params, json=body)

    async def request(self, method: str, path: str, *, params: dict[str, str] | None = None,
                      json: dict | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        need = rule_for(method, path, params)
        if need is None:
            raise BridgeError("not_allowed", "행사도우미 커넥터가 부를 수 없는 경로입니다.")
        sess = self.session()
        self._check_level(sess, need)
        resp = await self._send(sess, method, path, params, json)
        if resp.status_code in (401, 403):
            # 앱을 다시 켰거나 설정에서 수준을 바꿔 토큰이 바뀌었을 수 있다 — 한 번만 다시 읽어 재시도
            sess = self.session()
            self._check_level(sess, need)
            resp = await self._send(sess, method, path, params, json)
            if resp.status_code in (401, 403):
                raise BridgeError(
                    "session_stale",
                    "행사도우미 앱이 이 요청을 받아 주지 않습니다. 앱을 다시 켜거나, "
                    f"{texts.CARD_WHERE}가 '{texts.LEVEL_LABELS['off']}'가 아닌지 확인해 주세요.",
                    status=resp.status_code)
        return self._decode(resp)

    @staticmethod
    def _check_level(sess: Session, need: str) -> None:
        if _RANK.get(sess.mcp_level, 0) < _RANK[need]:
            raise BridgeError(
                "connector_level",
                f"{texts.CARD_WHERE}가 지금 '{LEVEL_NAMES.get(sess.mcp_level, sess.mcp_level)}'입니다. 이 일을 하려면 "
                f"{texts.raise_level_hint(need)}",
                app_level=sess.mcp_level, needed_level=need)

    async def _send(self, sess: Session, method: str, path: str, params: dict, body: dict | None) -> httpx.Response:
        headers = {HEADER: sess.mcp_token or "", "Host": sess.host, "Accept": "application/json"}
        try:
            async with httpx.AsyncClient(base_url=sess.base_url, transport=self.transport, timeout=self.timeout,
                                         trust_env=False) as c:
                return await c.request(method, path, params=params or None, json=body, headers=headers)
        except httpx.ConnectError:
            raise BridgeError("app_not_running", MSG_NOT_RUNNING) from None
        except httpx.TimeoutException:
            raise BridgeError("app_timeout", "행사도우미 앱이 제때 답하지 않았습니다. 잠시 뒤 다시 해 주세요.") from None
        except httpx.HTTPError as e:
            log.warning("앱 요청 실패: %s", type(e).__name__)
            raise BridgeError("app_error", "행사도우미 앱과 통신하지 못했습니다.") from None

    @staticmethod
    def _decode(resp: httpx.Response) -> Any:
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.is_success:
            if data is None:
                raise BridgeError("app_error", "행사도우미 앱 응답을 읽지 못했습니다.", status=resp.status_code)
            return data
        if isinstance(data, dict) and isinstance(data.get("code"), str):
            extra = {k: v for k, v in data.items() if k not in ("code", "error", "detail")}
            message = data.get("error") if isinstance(data.get("error"), str) else "요청이 거절되었습니다."
            if resp.status_code == 429 and "retry_after_s" not in extra and resp.headers.get("Retry-After"):
                extra["retry_after_s"] = resp.headers["Retry-After"]
            raise BridgeError(data["code"], message, status=resp.status_code, **extra)
        raise BridgeError("app_error", f"행사도우미 앱이 오류로 답했습니다(HTTP {resp.status_code}).",
                          status=resp.status_code)
