"""Apps Script 웹 앱 공용 클라이언트 낮은 층(docs/stage7-design.md 3-3-2·P-4, stage5-design.md 4-7·R3·R14).

5단계 참석자 페이지 웹 앱(`app/attendee/webapp.py`)과 7단계 요청함 웹 앱(`app/feedback/gas/`)이 함께 쓴다.
요청은 늘 `POST <…/exec>` 본문 JSON `{<자격 칸>: <비밀>, "op": <요청>, …인자}` 하나다. 자격 칸은 참석자 페이지
관리 열쇠·요청함 관리 열쇠가 `key`, 동료 제출 토큰이 `t`다. 응답은 JSON 객체 `{"ok": true, …}` 또는
`{"ok": false, "code": "<짧은 코드>"}`.

지키는 것(웹 앱마다 다르지 않다 — 그래서 여기 한 곳에 둔다):
- 첫 주소는 `https://script.google.com/macros/s/<id>/exec`(또는 `/a/macros/<도메인>/s/<id>/exec`)만. `/dev`·
  다른 호스트·포트·사용자 정보·질의 문자열은 거절한다.
- httpx 자동 따라가기를 쓰지 않는다(`follow_redirects=False`). 302·303이고 목적지가
  `https://script.googleusercontent.com`이면 본문·사용자 머리 없는 GET을 **한 번만** 보낸다. 307·308·다른 호스트·
  두 번째 리디렉션은 따라가기 **전에** 실패시킨다 — 비밀이 든 본문이 다른 곳으로 가지 않게.
- 목적지가 `accounts.google.com`이거나 로그인 HTML이 오면 `<접두>_access`(액세스가 '모든 사용자'가 아님).
- 허용 호스트는 이 파일의 상수뿐이다. 설정·환경변수로 넓히지 않는다(`trust_env=False` — 환경 프록시도 읽지 않음).
- 비밀(열쇠·토큰)은 첫 POST 본문에만. 주소·요청 머리·로그·예외 문구에 넣지 않는다. 요청·응답 본문을 로그에 남기지 않는다.
- 응답 크기 상한 20MB(스트리밍으로 세다가 넘으면 끊음), JSON 객체가 아니면 형식 오류, 시간 초과 60초.
- 요청 이름(op)은 클라이언트를 만들 때 준 목록 밖이면 보내기 전에 거절한다.

웹 앱마다 다른 것(오류 코드 접두·문구 속 이름·자격 칸·op 목록·서버 오류 코드의 뜻)은 `GasProfile`로 준다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Mapping
from urllib.parse import urlsplit

import httpx

# ---- 상수(시험 픽스처만 바꾼다) ---------------------------------------------------
FIRST_HOSTS: frozenset[str] = frozenset({"script.google.com"})
REDIRECT_HOSTS: frozenset[str] = frozenset({"script.googleusercontent.com"})
LOGIN_HOSTS: frozenset[str] = frozenset({"accounts.google.com"})
SCHEME = "https"

TIMEOUT_S = 60.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024

_ID = r"[A-Za-z0-9_-]{10,200}"
_EXEC_RE = re.compile(rf"^/macros/s/{_ID}/exec$")
_WS_RE = re.compile(rf"^/a/macros/[A-Za-z0-9.-]{{1,253}}/s/{_ID}/exec$")
_DEV_RE = re.compile(rf"^(?:/macros|/a/macros/[A-Za-z0-9.-]{{1,253}})/s/{_ID}/dev$")
SERVER_CODE_RE = re.compile(r"^[a-z_]{1,32}$")
# 로그인 화면 낌새(소문자 바이트)
_LOGIN_MARKS = (b"accounts.google.com", b"servicelogin", b'type="password"', b"identifier")
# 자격 칸 이름(본문 키). 주소·머리에는 절대 넣지 않는다
_SECRET_FIELD_RE = re.compile(r"^[a-z]{1,8}$")

UrlKind = Literal["exec", "workspace", "dev", "other", "none"]
Access = Literal["ok", "login_required", "not_json", "error"]


# ---- 오류 ------------------------------------------------------------------------

class GasError(Exception):
    """웹 앱 호출 실패. code는 ErrorBody.code(`<접두>`·`<접두>_access`·`<접두>_key`·`<접두>_version` 등),
    status는 HTTP 상태(접두만 있는 코드 = 502 '웹 앱 쪽 문제', 그 밖 = 409). 메시지에는 비밀·요청·응답 본문을 넣지 않는다.
    """

    def __init__(self, code: str, message: str, *, status: int | None = None, access: Access | None = None,
                 server_code: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status if status is not None else (502 if "_" not in code else 409)
        self.access = access
        self.server_code = server_code


# ---- 주소 ------------------------------------------------------------------------

def classify_url(url: str | None) -> UrlKind:
    """주소 모양. exec: 일반 배포 주소, workspace: /a/macros/<도메인>/ 형식, dev: 편집자 전용 주소."""
    if not url or not url.strip():
        return "none"
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return "other"
    if (parts.scheme != SCHEME or host not in FIRST_HOSTS or port is not None or parts.username or parts.password
            or parts.query or parts.fragment):
        return "other"
    path = parts.path
    if _EXEC_RE.fullmatch(path):
        return "exec"
    if _WS_RE.fullmatch(path):
        return "workspace"
    if _DEV_RE.fullmatch(path):
        return "dev"
    return "other"


def normalize_exec_url(url: str | None) -> str | None:
    """설정에 저장할 주소. 비면 None. 끝 빗금 하나는 뗀다. /dev·형식 밖이면 ValueError(R14 — /dev는 저장하지 않음)."""
    if url is None or not url.strip():
        return None
    url = url.strip()
    if url.endswith("/exec/"):
        url = url[:-1]
    kind = classify_url(url)
    if kind in ("exec", "workspace"):
        return url
    if kind == "dev":
        raise ValueError("/dev로 끝나는 주소는 편집자만 열 수 있어 저장하지 않습니다. 배포 화면의 /exec 주소를 넣으세요.")
    raise ValueError("웹 앱 주소 형식이 아닙니다. https://script.google.com/macros/s/…/exec 모양이어야 합니다.")


# ---- 웹 앱마다 다른 것 ---------------------------------------------------------------

@dataclass(frozen=True)
class GasProfile:
    """웹 앱 하나의 차이. 문구는 '<name>이 …'·'<secret_topic> …' 꼴로 짓는다(받침 있는 이름만 쓴다: 웹 앱·요청함).

    server_errors: 서버가 돌려준 `code` → (우리 오류 코드, 문구). 여기 없고 key_codes에도 없으면
    `<prefix>` + '요청을 거절했습니다(<code>)'. 서버 code는 `^[a-z_]{1,32}$`가 아니면 'unknown'으로 바꾼다.
    """
    prefix: str                                   # 오류 코드 접두: 'webapp' · 'frinbox' · 'frsubmit'
    name: str                                     # 문구 속 이름: '웹 앱' · '요청함'
    ops: frozenset[str]                           # 보낼 수 있는 op
    secret_field: str = "key"                     # 본문 자격 칸 이름
    secret_label: str = "관리 열쇠"                # '<label>가 저장되어 있지 않습니다'
    secret_topic: str = "관리 열쇠는"              # '<topic> 다른 곳으로 보내지 않습니다'
    key_codes: frozenset[str] = frozenset({"forbidden", "no_key", "bad_key", "key"})
    key_message: str = "관리 열쇠가 맞지 않거나 웹 앱에 열쇠가 없습니다."
    missing_secret_message: str = "관리 열쇠가 저장되어 있지 않습니다."
    server_errors: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    error_cls: type[GasError] = GasError

    def __post_init__(self):
        if not _SECRET_FIELD_RE.fullmatch(self.secret_field) or self.secret_field == "op":
            raise ValueError("자격 칸 이름이 아닙니다")
        if not self.ops or any(not re.fullmatch(r"[a-z_]{1,32}", o) for o in self.ops):
            raise ValueError("op 목록이 비었거나 형식이 아닙니다")

    # ---- 오류 짓기 ----
    def err(self, suffix: str, message: str, **kw) -> GasError:
        code = self.prefix if not suffix else f"{self.prefix}_{suffix}"
        return self.error_cls(code, message, **kw)

    def fail(self, message: str, **kw) -> GasError:
        return self.err("", message, **kw)

    def access_error(self, message: str) -> GasError:
        return self.err("access", message, access="login_required")


def encode_body(secret: str, op: str, args: dict[str, Any], *, ops: frozenset[str] | tuple[str, ...],
                secret_field: str = "key") -> bytes:
    """본문 JSON(UTF-8, 공백 없음). op가 목록 밖이거나 인자가 자격 칸·op를 덮으려 하면 ValueError."""
    if op not in ops:
        raise ValueError("모르는 웹 앱 요청입니다")
    if secret_field in args or "op" in args or "key" in args or "t" in args:
        raise ValueError("요청 인자에 자격 칸·op를 넣을 수 없습니다")
    return json.dumps({secret_field: secret, "op": op, **args}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def redirect_target(resp: httpx.Response, p: GasProfile) -> str:
    """302·303 응답에서 따라갈 주소를 고른다. 안 되면 따라가기 전에 실패(본문 재전송 0)."""
    status = resp.status_code
    if status in (307, 308):
        raise p.fail(f"{p.name}이 본문을 다시 보내라는 리디렉션({status})을 돌려줘 멈췄습니다. "
                     f"{p.secret_topic} 다른 곳으로 보내지 않습니다.", access="error")
    if status not in (302, 303):
        raise p.fail(f"{p.name}이 따라갈 수 없는 리디렉션({status})을 돌려줬습니다.", access="error")
    loc = resp.headers.get("location", "")
    try:
        parts = urlsplit(loc)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise p.fail(f"{p.name} 리디렉션 주소를 읽지 못했습니다.", access="error") from None
    if host in LOGIN_HOSTS:
        raise p.access_error(f"{p.name}이 구글 로그인 화면으로 넘겼습니다. 배포의 액세스가 '모든 사용자'가 아니거나 "
                             "학교·기관 계정 정책으로 익명 배포가 막혔습니다.")
    if parts.scheme != SCHEME or host not in REDIRECT_HOSTS or port is not None or parts.username or parts.password:
        raise p.fail(f"{p.name}이 허용하지 않은 곳으로 리디렉션했습니다(script.googleusercontent.com만 따라갑니다).",
                     access="error")
    return loc


def second_redirect(resp: httpx.Response, p: GasProfile) -> None:
    loc = resp.headers.get("location", "")
    try:
        host = (urlsplit(loc).hostname or "").lower()
    except ValueError:
        host = ""
    if host in LOGIN_HOSTS:
        raise p.access_error(f"{p.name}이 구글 로그인 화면으로 넘겼습니다. 배포의 액세스를 '모든 사용자'로 바꾸세요.")
    raise p.fail(f"{p.name}이 리디렉션을 두 번 했습니다. 따라가지 않습니다.", access="error")


def is_login_html(body: bytes) -> bool:
    low = body[:200_000].lower()
    return any(m in low for m in _LOGIN_MARKS)


def decode(body: bytes, content_type: str, p: GasProfile) -> dict[str, Any]:
    """응답 바이트 → JSON 객체. 로그인 HTML·HTML·JSON 아님·객체 아님·ok가 참이 아님을 오류로 바꾼다."""
    head = body.lstrip()[:1]
    if head == b"<" or "html" in (content_type or "").lower():
        if is_login_html(body):
            raise p.access_error(f"{p.name}이 로그인 화면을 돌려줬습니다. 배포의 액세스를 '모든 사용자'로 바꾸세요.")
        raise p.fail(f"{p.name}이 JSON이 아닌 화면을 돌려줬습니다. 스크립트 오류이거나 주소가 다른 배포입니다.",
                     access="not_json")
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise p.fail(f"{p.name} 응답이 JSON 형식이 아닙니다.", access="not_json") from None
    if not isinstance(data, dict):
        raise p.fail(f"{p.name} 응답이 JSON 객체가 아닙니다.", access="not_json")
    if data.get("ok") is not True:
        raw = data.get("code")
        code = raw if isinstance(raw, str) and SERVER_CODE_RE.fullmatch(raw) else "unknown"
        if code in p.key_codes:
            raise p.err("key", p.key_message, access="ok", server_code=code)
        if code in p.server_errors:
            suffix, msg = p.server_errors[code]
            raise p.err(suffix, msg, access="ok", server_code=code)
        raise p.fail(f"{p.name}이 요청을 거절했습니다({code}).", access="ok", server_code=code)
    return data


def _too_big(limit: int, p: GasProfile) -> GasError:
    return p.fail(f"{p.name} 응답이 너무 큽니다(상한 {limit // (1024 * 1024)}MB). 쪽 크기를 줄여 다시 가져오세요.",
                  access="error")


def read_capped_sync(resp: httpx.Response, limit: int, p: GasProfile) -> bytes:
    buf = bytearray()
    for chunk in resp.iter_bytes():
        buf += chunk
        if len(buf) > limit:
            raise _too_big(limit, p)
    return bytes(buf)


async def read_capped_async(resp: httpx.Response, limit: int, p: GasProfile) -> bytes:
    buf = bytearray()
    async for chunk in resp.aiter_bytes():
        buf += chunk
        if len(buf) > limit:
            raise _too_big(limit, p)
    return bytes(buf)


# ---- 클라이언트 --------------------------------------------------------------------

class GasClient:
    """낮은 층 클라이언트. transport는 시험이 httpx.MockTransport를 넣는 자리(1~4단계 관례).

    `request(op, args)`·`arequest(op, args)`가 ok 응답 dict를 돌려준다. 응답 모양 검사는 부르는 쪽(웹 앱별 모듈)이 한다.
    """

    def __init__(self, url: str, secret: str, *, profile: GasProfile,
                 transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
                 timeout: float = TIMEOUT_S, max_bytes: int = MAX_RESPONSE_BYTES):
        self._p = profile
        if classify_url(url) not in ("exec", "workspace"):
            raise profile.fail(f"{profile.name} 주소 형식이 아닙니다(…/exec만 부릅니다).", access="error")
        if not secret:
            raise profile.err("key", profile.missing_secret_message)
        self._url = url.strip()
        self._secret = secret
        self._transport = transport
        self._timeout = timeout
        self._max = max_bytes

    def __repr__(self) -> str:                  # 비밀이 repr·로그로 새지 않게
        return f"{type(self).__name__}(<url>, <secret>)"

    @property
    def profile(self) -> GasProfile:
        return self._p

    def _client_kw(self) -> dict:
        return {"follow_redirects": False, "timeout": httpx.Timeout(self._timeout), "trust_env": False}

    def _body(self, op: str, args: dict[str, Any] | None) -> bytes:
        return encode_body(self._secret, op, args or {}, ops=self._p.ops, secret_field=self._p.secret_field)

    def _net_error(self, e: Exception) -> GasError:
        if isinstance(e, httpx.TimeoutException):
            return self._p.fail(f"{self._p.name}이 {int(self._timeout)}초 안에 답하지 않았습니다.", access="error")
        return self._p.fail(f"{self._p.name}에 닿지 못했습니다({type(e).__name__}). 인터넷 연결과 주소를 확인하세요.",
                            access="error")

    def request(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        body = self._body(op, args)
        try:
            with httpx.Client(transport=self._transport, **self._client_kw()) as c:   # type: ignore[arg-type]
                req = c.build_request("POST", self._url, content=body,
                                      headers={"Content-Type": "application/json; charset=utf-8"})
                resp = c.send(req, stream=True)
                try:
                    if resp.is_redirect:
                        loc = redirect_target(resp, self._p)
                        resp.close()
                        c.cookies.clear()
                        resp = c.send(c.build_request("GET", loc), stream=True)
                        if resp.is_redirect:
                            second_redirect(resp, self._p)
                    return self._finish_sync(resp)
                finally:
                    resp.close()
        except httpx.HTTPError as e:
            raise self._net_error(e) from None

    async def arequest(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        body = self._body(op, args)
        try:
            async with httpx.AsyncClient(transport=self._transport, **self._client_kw()) as c:  # type: ignore[arg-type]
                req = c.build_request("POST", self._url, content=body,
                                      headers={"Content-Type": "application/json; charset=utf-8"})
                resp = await c.send(req, stream=True)
                try:
                    if resp.is_redirect:
                        loc = redirect_target(resp, self._p)
                        await resp.aclose()
                        c.cookies.clear()
                        resp = await c.send(c.build_request("GET", loc), stream=True)
                        if resp.is_redirect:
                            second_redirect(resp, self._p)
                    return await self._finish_async(resp)
                finally:
                    await resp.aclose()
        except httpx.HTTPError as e:
            raise self._net_error(e) from None

    def _status_check(self, resp: httpx.Response) -> None:
        if resp.status_code != 200:
            raise self._p.fail(f"{self._p.name}이 상태 {resp.status_code}로 답했습니다.", access="error")
        cl = resp.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > self._max:
            raise _too_big(self._max, self._p)

    def _finish_sync(self, resp: httpx.Response) -> dict[str, Any]:
        ct = resp.headers.get("content-type", "")
        if resp.status_code != 200 and "html" in ct.lower():
            decode(read_capped_sync(resp, self._max, self._p), ct, self._p)   # 로그인 HTML이면 <접두>_access
        self._status_check(resp)
        return decode(read_capped_sync(resp, self._max, self._p), ct, self._p)

    async def _finish_async(self, resp: httpx.Response) -> dict[str, Any]:
        ct = resp.headers.get("content-type", "")
        if resp.status_code != 200 and "html" in ct.lower():
            decode(await read_capped_async(resp, self._max, self._p), ct, self._p)
        self._status_check(resp)
        return decode(await read_capped_async(resp, self._max, self._p), ct, self._p)


def model_or_fail(cls: Callable[..., Any], data: dict[str, Any], what: str, p: GasProfile):
    """pydantic 모델 검증. 모양이 다르면 `<접두>` 오류(값·본문은 문구에 넣지 않음)."""
    from pydantic import ValidationError
    try:
        return cls.model_validate(data)   # type: ignore[attr-defined]
    except ValidationError:
        raise p.fail(f"{p.name} {what} 응답 형식이 앱이 아는 모양과 다릅니다.", access="ok") from None
