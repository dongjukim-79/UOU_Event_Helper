"""웹 앱 클라이언트 — 로컬 앱 → 사용자가 배포한 Apps Script 웹 앱(docs/stage5-design.md 2-1·2-4·4-3·4-7·6-1).

요청은 늘 `POST <…/exec>` 본문 JSON `{"key": <관리 열쇠>, "op": <요청>, …인자}` 하나다. 응답은 JSON 객체
`{"ok": true, …}` 또는 `{"ok": false, "code": "<짧은 코드>"}`. Apps Script는 doPost 응답을 302로
`https://script.googleusercontent.com/…` 일회용 주소에 넘기므로 리디렉션을 직접 따라간다.

지키는 것(4-7, R3·R14)은 7단계에서 공용 낮은 층 `app/attendee/gas_client.py`로 옮겼다(stage7-design.md P-4).
요청함 웹 앱(`app/feedback/gas/`)도 같은 층을 쓴다. 이 파일은 참석자 페이지 웹 앱의 op 목록·오류 문구·응답 모델·
판 비교·연결 시험만 둔다.
- 첫 주소는 `https://script.google.com/macros/s/<id>/exec`(또는 `/a/macros/<도메인>/s/<id>/exec`)만. `/dev` 거절.
- 302·303만 본문 없는 GET으로 한 번 따라감(script.googleusercontent.com), 307·308·다른 호스트·두 번째 리디렉션 거절.
- 목적지가 `accounts.google.com`이거나 로그인 HTML이 오면 'webapp_access'.
- 허용 호스트는 gas_client의 상수뿐이다. 설정·환경변수로 넓히지 않는다.
- 관리 열쇠는 첫 POST 본문에만. 응답 크기 상한 20MB, 시간 초과 60초.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.attendee import gas_client as gc
from app.attendee.gas_client import (FIRST_HOSTS, LOGIN_HOSTS, MAX_RESPONSE_BYTES, REDIRECT_HOSTS,  # noqa: F401 — 5단계 이름 유지
                                     SCHEME, TIMEOUT_S, UrlKind, classify_url)
from app.contracts import AttendeePageSettings, Finding, WebappCheck

# ---- 상수 ------------------------------------------------------------------------
EXPORT_MAX_LIMIT = 500                          # 쪽 상한(2-7)
EXPORT_DEFAULT_LIMIT = 100
APP_NAME = "uou-event-helper"
EXPECTED_TZ = "Asia/Seoul"

OPS = ("ping", "config", "close", "count", "export", "purge", "rotate")
# 판이 달라도 허용하는 요청(4-1, 질문 29). config만 판이 같아야 한다
VERSION_FREE_OPS = frozenset({"ping", "count", "export", "purge", "close"})

# 웹 앱이 '열쇠 없음·불일치'로 돌려주는 코드(R13)
KEY_CODES = frozenset({"forbidden", "no_key", "bad_key", "key"})


# ---- 오류 ------------------------------------------------------------------------

class WebappError(gc.GasError):
    """웹 앱 호출 실패. code는 ErrorBody.code(webapp·webapp_access·webapp_key·webapp_version), status는 HTTP 상태.

    메시지에는 관리 열쇠·요청·응답 본문을 넣지 않는다.
    """

    def __init__(self, code: str, message: str, *, status: int | None = None,
                 access: Literal["ok", "login_required", "not_json", "error"] | None = None,
                 server_code: str | None = None):
        super().__init__(code, message, status=status if status is not None else (502 if code == "webapp" else 409),
                         access=access, server_code=server_code)


PROFILE = gc.GasProfile(
    prefix="webapp", name="웹 앱", ops=frozenset(OPS), secret_field="key",
    key_codes=KEY_CODES,
    key_message="관리 열쇠가 웹 앱의 스크립트 속성 ADMIN_KEY와 맞지 않거나, 웹 앱에 열쇠가 없습니다.",
    missing_secret_message="관리 열쇠가 저장되어 있지 않습니다. 설정 화면에서 열쇠를 만들거나 넣으세요.",
    server_errors={
        "quota": ("", "웹 앱 저장 공간(스크립트 속성 500KB)이 거의 찼습니다. 끝난 행사의 구글 쪽 응답을 지우면 공간이 납니다."),
        "version": ("version", "웹 앱 스크립트 판이 앱과 다릅니다. 스크립트를 갱신하세요."),
    },
    error_cls=WebappError,
)


# 이 클라이언트가 내는 오류 코드(ErrorBody.code). 화면(api.ts)이 이 이름으로 가려 읽는다 — PROFILE 접두에서 나온다
ERROR_CODES = ("webapp", "webapp_access", "webapp_key", "webapp_version")
assert {PROFILE.err(s, "").code for s in ("", "access", "key", "version")} == set(ERROR_CODES)


def _fail(message: str, **kw) -> WebappError:
    return WebappError("webapp", message, **kw)


# ---- 주소 ------------------------------------------------------------------------

def url_findings(url: str | None) -> list[Finding]:
    kind = classify_url(url)
    if kind == "none":
        return [Finding(level="오류", kind="웹 앱", message="웹 앱 주소가 없습니다. 배포 화면의 웹 앱 URL(…/exec)을 넣으세요.")]
    if kind == "dev":
        return [Finding(level="오류", kind="웹 앱",
                        message="/dev로 끝나는 주소는 편집자만 열 수 있습니다. 배포 화면의 /exec 주소를 넣으세요.")]
    if kind == "other":
        return [Finding(level="오류", kind="웹 앱",
                        message="웹 앱 주소 형식이 아닙니다. https://script.google.com/macros/s/…/exec 모양이어야 합니다.")]
    if kind == "workspace":
        return [Finding(level="주의", kind="웹 앱",
                        message="학교·기관 계정(/a/macros/…) 주소입니다. 참석자에게 로그인이 뜨는지 시크릿 창으로 확인하세요.")]
    return []


def normalize_url_for_save(url: str | None) -> str | None:
    """설정에 저장할 주소. 비면 None. /dev·형식 밖이면 ValueError(R14 — /dev 주소는 저장하지 않는다)."""
    return gc.normalize_exec_url(url)

# ---- 응답 모델 --------------------------------------------------------------------

class PingResult(BaseModel):
    """op=ping 응답(2-1·4-1). 판 비교는 script_version·page_version, sha는 정보·주의용."""
    model_config = ConfigDict(extra="ignore")
    app: Literal["uou-event-helper"]
    script_version: int
    code_sha: str = ""
    page_version: int | None = None
    page_sha: str = ""
    tz: str = ""
    trigger: bool | None = None                  # 시간 기반 삭제 트리거 설치 여부(질문 9)
    prop_bytes: int | None = None                # 스크립트 속성 저장소 사용량(UTF-8 바이트)
    prop_quota: int | None = None                # 그 한도(500KB)
    prop_full: bool | None = None                # 최근 6시간 안에 저장소가 차서 접수·설정을 거절한 적이 있음


Cell = str | int | float | bool | None


class ExportPage(BaseModel):
    """op=export 응답 한 쪽(2-7). 모르는 칸이 있으면 거부(6-5, extra='forbid')."""
    model_config = ConfigDict(extra="forbid")
    ok: Literal[True]
    schema_version: int = Field(ge=1)
    columns: list[str] = Field(min_length=1, max_length=200)
    rows: list[list[Cell]] = Field(default_factory=list)
    next_seq: int = Field(ge=0)


class RemoteLog(BaseModel):
    """웹 앱이 기한 만료로 스스로 지운 기록(log:<e>, 값 없음)."""
    model_config = ConfigDict(extra="ignore")
    kind: str
    deleted: int = Field(default=0, ge=0)
    at: str = ""
    trigger: str = ""                            # 'expired'(트리거) | 'lazy'(게으른 만료)


class CountResult(BaseModel):
    model_config = ConfigDict(extra="ignore")
    counts: dict[str, int] = Field(default_factory=dict)   # 종류(apply·sign·survey) → 구글 쪽 남은 행
    valid: int | None = None                                # 유효 신청 수(정원 판정)
    busy: dict[str, int] = Field(default_factory=dict)
    log: list[RemoteLog] = Field(default_factory=list)
    log_at: str | None = None                               # 기한 만료 기록의 판 — 옮겨 적은 뒤 ack_log로 돌려준다
    log_acked: bool = False


class PurgeResult(BaseModel):
    model_config = ConfigDict(extra="ignore")
    deleted: int | dict[str, int] = 0
    remaining: int | dict[str, int] = 0


# ---- 클라이언트 --------------------------------------------------------------------

def _encode_body(key: str, op: str, args: dict[str, Any]) -> bytes:
    return gc.encode_body(key, op, args, ops=PROFILE.ops, secret_field="key")


def _decode(body: bytes, content_type: str) -> dict[str, Any]:
    return gc.decode(body, content_type, PROFILE)


class WebappClient(gc.GasClient):
    """관리 요청 클라이언트(낮은 층은 gas_client.GasClient). transport는 시험이 httpx.MockTransport를 넣는 자리."""

    def __init__(self, url: str, key: str, *, transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
                 timeout: float = TIMEOUT_S, max_bytes: int = MAX_RESPONSE_BYTES):
        super().__init__(url, key, profile=PROFILE, transport=transport, timeout=timeout, max_bytes=max_bytes)

    def __repr__(self) -> str:                  # 열쇠가 repr·로그로 새지 않게
        return "WebappClient(<url>, <key>)"

    # ---- 요청별(동기) -------------------------------------------------------------
    def ping(self) -> PingResult:
        return parse_ping(self.request("ping"))

    def config(self, page_config: dict[str, Any]) -> dict[str, Any]:
        """op=config — page_config는 attendee.config.build_page_config의 결과(e·page·status·settings·questions)."""
        return self.request("config", page_config)

    def close(self, page_id: str, kind: str) -> dict[str, Any]:
        return self.request("close", {"e": page_id, "kind": kind})

    def count(self, page_id: str, *, ack_log: str | None = None) -> CountResult:
        """op=count. ack_log에 앞 응답의 log_at을 주면 웹 앱이 그 판의 기한 만료 기록(log:<e>)을 지운다."""
        args: dict[str, Any] = {"e": page_id}
        if ack_log:
            args["ack_log"] = ack_log
        return parse_count(self.request("count", args))

    def export(self, page_id: str, kind: str, *, after_seq: int = 0, limit: int = EXPORT_DEFAULT_LIMIT,
               with_sig: bool = True) -> ExportPage:
        args = export_args(page_id, kind, after_seq=after_seq, limit=limit, with_sig=with_sig)
        return parse_export(self.request("export", args), limit=args["limit"])

    async def aexport(self, page_id: str, kind: str, *, after_seq: int = 0, limit: int = EXPORT_DEFAULT_LIMIT,
                      with_sig: bool = True) -> ExportPage:
        args = export_args(page_id, kind, after_seq=after_seq, limit=limit, with_sig=with_sig)
        return parse_export(await self.arequest("export", args), limit=args["limit"])

    def purge_rids(self, page_id: str, kind: str, rids: list[str]) -> PurgeResult:
        return parse_purge(self.request("purge", purge_rids_args(page_id, kind, rids)))

    def purge_all(self, page_id: str) -> PurgeResult:
        return parse_purge(self.request("purge", {"e": page_id, "all": True, "confirm": f"DELETE {page_id}"}))

    def rotate(self, page_id: str, access: str, token_sha: str, prev_sha: str | None,
               prev_until: str | None) -> dict[str, Any]:
        return self.request("rotate", {"e": page_id, "access": access, "token_sha": token_sha,
                                       "prev_sha": prev_sha, "prev_until": prev_until})


# ---- 인자·응답 해석 ----------------------------------------------------------------

def export_args(page_id: str, kind: str, *, after_seq: int, limit: int, with_sig: bool) -> dict[str, Any]:
    if kind not in ("apply", "sign", "survey"):
        raise ValueError("페이지 종류가 아닙니다")
    limit = max(1, min(int(limit), EXPORT_MAX_LIMIT))
    return {"e": page_id, "kind": kind, "after_seq": max(0, int(after_seq)), "limit": limit, "with_sig": bool(with_sig)}


def purge_rids_args(page_id: str, kind: str, rids: list[str]) -> dict[str, Any]:
    from app.contracts import RID_RE
    bad = [r for r in rids if not RID_RE.fullmatch(r or "")]
    if bad:
        raise ValueError("접수 번호 형식이 아닌 값이 있습니다")
    return {"e": page_id, "kind": kind, "rids": list(rids)}


def _model(cls, data: dict[str, Any], what: str):
    return gc.model_or_fail(cls, data, what, PROFILE)


def parse_ping(data: dict[str, Any]) -> PingResult:
    return _model(PingResult, data, "ping")


def parse_count(data: dict[str, Any]) -> CountResult:
    return _model(CountResult, data, "count")


def parse_purge(data: dict[str, Any]) -> PurgeResult:
    return _model(PurgeResult, data, "purge")


def parse_export(data: dict[str, Any], *, limit: int) -> ExportPage:
    page: ExportPage = _model(ExportPage, data, "export")
    if len(page.rows) > limit:
        raise _fail("웹 앱이 요청한 쪽 크기보다 많은 행을 돌려줬습니다.", access="ok")
    width = len(page.columns)
    if any(len(r) != width for r in page.rows):
        raise _fail("웹 앱 export 행의 칸 수가 머리 칸 수와 다릅니다.", access="ok")
    return page


# ---- 판 비교 ------------------------------------------------------------------------

@dataclass(frozen=True)
class Expected:
    script_version: int
    page_version: int
    code_sha: str | None
    page_sha: str | None


def expected() -> Expected:
    """앱이 기대하는 판(app/attendee/gas/__init__.py의 SCRIPT_VERSION·PAGE_VERSION·CODE_SHA). gas 원본이 아직
    없으면 1·1과 None(sha 비교 안 함). PAGE_SHA가 없으면 gas/Page.html 바이트의 SHA-256(hex)을 쓴다."""
    try:
        from app.attendee import gas as g   # gas 갈래가 만든다
    except ImportError:
        g = None
    sv = int(getattr(g, "SCRIPT_VERSION", 1))
    pv = int(getattr(g, "PAGE_VERSION", 1))
    code_sha = getattr(g, "CODE_SHA", None)
    page_sha = getattr(g, "PAGE_SHA", None)
    if page_sha is None:
        p = Path(__file__).parent / "gas" / "Page.html"
        if p.is_file():
            page_sha = hashlib.sha256(p.read_bytes()).hexdigest()
    return Expected(sv, pv, code_sha if isinstance(code_sha, str) else None,
                    page_sha if isinstance(page_sha, str) else None)


def version_findings(ping: PingResult, exp: Expected) -> list[Finding]:
    out: list[Finding] = []
    if ping.script_version != exp.script_version or ping.page_version != exp.page_version:
        out.append(Finding(level="오류", kind="판",
                           message=f"웹 앱 스크립트 판(Code.gs {ping.script_version}, Page.html {ping.page_version})이 "
                                   f"앱이 기대하는 판(Code.gs {exp.script_version}, Page.html {exp.page_version})과 다릅니다. "
                                   "스크립트 갱신 필요 — 세 파일을 다시 붙여 넣고 배포 관리 → 편집 → 새 버전으로 갱신하세요. "
                                   "갱신 전에는 페이지 올리기만 막고 가져오기·삭제·접수 닫기는 됩니다."))
    else:
        if exp.code_sha and ping.code_sha and ping.code_sha != exp.code_sha:
            out.append(Finding(level="주의", kind="판", message="Code.gs 판은 같은데 내용이 다릅니다. 복사가 덜 되었거나 고쳐졌습니다."))
        if exp.page_sha and ping.page_sha and ping.page_sha != exp.page_sha:
            out.append(Finding(level="주의", kind="판", message="Page.html 판은 같은데 내용이 다릅니다(정보용 비교). 복사를 확인하세요."))
    if ping.tz != EXPECTED_TZ:
        out.append(Finding(level="오류", kind="판",
                           message="웹 앱 시간대가 Asia/Seoul이 아닙니다. appsscript.json(매니페스트)을 붙여 넣었는지 확인하세요."))
    return out


def same_version(ping: PingResult, exp: Expected | None = None) -> bool:
    e = exp or expected()
    return ping.script_version == e.script_version and ping.page_version == e.page_version


def require_same_version(ping: PingResult, exp: Expected | None = None) -> None:
    """[페이지 올리기]·status test/open 전에 부른다(409 webapp_version). 다른 요청은 판과 무관."""
    if not same_version(ping, exp):
        raise WebappError("webapp_version", "웹 앱 스크립트 판이 앱과 달라 페이지를 올리지 않았습니다. 설정 화면에서 스크립트를 갱신하세요.")


# ---- 연결 시험(2-4 걸음 6) ------------------------------------------------------------

def run_check(settings: AttendeePageSettings, key: str | None, *, key_error: str | None = None,
              transport: httpx.BaseTransport | None = None) -> WebappCheck:
    """형식 → 열쇠 저장 → ping(도달·JSON·열쇠·판·시간대). 네트워크 오류도 예외 대신 WebappCheck로 돌려준다."""
    exp = expected()
    url = settings.webapp_url
    kind = classify_url(url)
    findings = url_findings(url)
    check = WebappCheck(url_kind=kind, key_saved=bool(key), expected_version=exp.script_version,
                        expected_page_version=exp.page_version)
    if key_error:
        findings.append(Finding(level="오류", kind="웹 앱", message=key_error))
    elif not key:
        findings.append(Finding(level="오류", kind="웹 앱",
                                message="관리 열쇠가 저장되어 있지 않습니다. [관리 열쇠 만들기] 또는 [기존 열쇠 넣기]를 하세요."))
    if not settings.google_contact.strip():
        findings.append(Finding(level="오류", kind="국외 보관",
                                message="국외 보관 고지의 '이전받는 자 연락처'가 비었습니다. 확인해 넣기 전에는 페이지를 올리지 않습니다."))
    if settings.privacy_ack is None:
        findings.append(Finding(level="주의", kind="동의",
                                message="개인정보 처리에 대한 담당 부서 확인 기록이 없습니다. 모집·서명 접수를 열 때 확인을 다시 묻습니다."))
    if kind not in ("exec", "workspace") or not key:
        check.findings = findings
        return check
    try:
        ping = WebappClient(url or "", key, transport=transport).ping()
    except WebappError as e:
        check.reachable = e.access not in (None, "error")
        check.access = e.access or "error"
        if e.code == "webapp_key":
            check.key_ok = False
        findings.append(Finding(level="오류", kind="웹 앱", message=e.message))
        check.findings = findings
        return check
    check.reachable = True
    check.access = "ok"
    check.key_ok = True
    check.script_version = ping.script_version
    check.page_version = ping.page_version
    check.code_sha_ok = (ping.code_sha == exp.code_sha) if exp.code_sha and ping.code_sha else None
    check.page_sha_ok = (ping.page_sha == exp.page_sha) if exp.page_sha and ping.page_sha else None
    check.timezone_ok = ping.tz == EXPECTED_TZ
    check.trigger_installed = ping.trigger
    findings += version_findings(ping, exp)
    if settings.purge_trigger and ping.trigger is False:
        findings.append(Finding(level="주의", kind="웹 앱",
                                message="삭제 기한용 시간 기반 트리거가 설치되지 않았습니다. 설치 안내의 [트리거 켜기]를 실행하세요."))
    if ping.prop_full or (ping.prop_bytes is not None and ping.prop_quota and ping.prop_bytes >= ping.prop_quota * 0.8):
        findings.append(Finding(level="주의", kind="웹 앱",
                                message="웹 앱 저장 공간(스크립트 속성)이 거의 찼습니다. 가득 차면 새 신청·서명을 받지 못합니다. "
                                        "끝난 행사의 구글 쪽 응답을 지우세요."))
    check.findings = findings
    return check
