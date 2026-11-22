"""앱 생성·실행. 127.0.0.1에만 열고, 시작할 때 만든 토큰이 있어야 /api를 쓸 수 있다.

토큰은 둘이다: 브라우저 토큰(쿠키·헤더, 모든 /api)과 MCP 커넥터 토큰(헤더만, 허용 목록 경로만 — app.mcp_access,
docs/mcp-design.md 5-5). 둘 다 session.json(0600)에 쓴다.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import socket
import re
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import mcp_access
from app import secrets as secret_store
from app import settings as settings_mod
from app.api import brand as brand_api
from app.api import fonts as fonts_api
from app.api import holidays as holidays_api
from app.api import mcp as mcp_api
from app.api import events as events_api
from app.api import system as system_api
from app.api import oslocal as oslocal_api
from app.api import attendee_pages as attendee_pages_api
from app.accounting import api as accounting_api
from app.accounting import receipts_api as accounting_receipts_api
from app.api.deps import ApiError
from app.attendee import api as attendee_api
from app.attendee import esign_api as attendee_esign_api
from app.attendee import event_page_api as attendee_event_page_api
from app.attendee import recruit_api as attendee_recruit_api
from app.attendee import survey_api as attendee_survey_api
from app.blocks import api as blocks_api
from app.bundles import api as bundles_api
from app.docs import api as docs_api
from app.docs import hwpx_api as docs_editor_api
from app.exporter import api as exporter_api
from app.jobs import api as jobs_api
from app.pipeline import api as pipeline_api
from app.pipeline import hooks as pipeline_hooks
from app.pipeline.external import ExternalError
from app.notice import api as notice_api
from app.parking import api as parking_api
from app.parking import runner as parking_runner
from app.printing import api as printing_api
from app.privacy import api as privacy_api
from app.promo import banner_api as promo_banner_api
from app.promo import poster_api as promo_poster_api
from app.promo import signage_api as promo_signage_api
from app.promo import slides_api as promo_slides_api
from app.roster import api as roster_api
from app.seating import api as seating_api
from app.importer import api as importer_api
from app.feedback import admin_api as feedback_admin_api
from app.feedback import api as feedback_api
from app.report import api as report_api
from app.retro import api as retro_api
from app.contracts import ErrorBody
from app.events.errors import NeedsUpdate, NotFound, RevisionConflict

COOKIE = "ueh_session"
COOKIE_MAX_AGE_S = 30 * 24 * 3600   # 30일 — 앱이 켜져 있는 동안 브라우저를 다시 열어도 접속이 이어진다
HEADER = "X-Session-Token"
DEFAULT_PORT = 8765
PORT_TRIES = 10
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
ENV_PORT = "UOU_EVENT_HELPER_PORT"
ENV_DEV = "UOU_EVENT_HELPER_DEV"
ENV_NO_BROWSER = "UOU_EVENT_HELPER_NO_BROWSER"
SESSION_FILE = "session.json"

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
# 한글 편집기(rhwp-studio, 결정 42). scripts/build_rhwp_studio.sh가 만든 것을 /rhwp/로 내준다(외부 주소 금지)
RHWP_STUDIO_DIR = Path(__file__).resolve().parents[2] / "vendor" / "rhwp-studio"
_RHWP_TYPES = {".wasm": "application/wasm", ".js": "text/javascript", ".mjs": "text/javascript",
               ".css": "text/css", ".html": "text/html; charset=utf-8", ".woff2": "font/woff2",
               ".json": "application/json", ".svg": "image/svg+xml", ".ttf": "font/ttf", ".otf": "font/otf"}

_NOT_BUILT = """<!doctype html><html lang="ko"><meta charset="utf-8"><title>행사도우미</title>
<body style="font-family:sans-serif;padding:2rem"><h1>화면이 빌드되지 않았습니다</h1>
<p>frontend 폴더에서 <code>npm run build</code>를 실행한 뒤 앱을 다시 시작하세요.
API는 동작 중입니다.</p></body></html>"""


def _error(status: int, code: str, message: str, extra: dict | None = None) -> JSONResponse:
    body = ErrorBody(error=message, code=code).model_dump()
    if extra:
        body.update({k: v for k, v in extra.items() if k not in body})
    return JSONResponse(body, status_code=status)


def _host_ok(host: str, port: int | None, dev: bool) -> bool:
    name, sep, p = host.rpartition(":")
    if not sep or not p.isdigit():
        return False  # 포트 없는 Host는 브라우저가 우리에게 보낸 것이 아니다
    if name not in ("127.0.0.1", "localhost"):
        return False
    if port is None or int(p) == port:
        return True
    return dev and int(p) == 5173  # Vite 개발 서버가 Host를 그대로 넘기는 경우


_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _same_origin(request: Request, dev: bool) -> bool:
    """쿠키만 든 상태 변경 요청이 이 화면에서 왔는가. 쿠키는 포트를 가리지 않아 127.0.0.1의 다른 포트도 보낸다."""
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site is not None and site != "same-origin":
        return False
    if origin is not None:
        allowed = {f"http://{request.headers.get('host', '')}"}
        if dev:
            allowed.update(DEV_ORIGINS)
        return origin in allowed
    # 브라우저는 상태 변경 요청에 둘 중 하나는 꼭 붙인다.
    return site == "same-origin"


# pydantic 검증 오류 종류 → 쉬운 말(영어 원문을 화면에 내보내지 않는다, decisions.md 41)
_KO_ERROR: dict[str, str] = {
    "missing": "꼭 넣어야 하는 값이 빠졌습니다",
    "int_parsing": "정수를 넣어야 합니다", "int_type": "정수를 넣어야 합니다", "int_from_float": "정수를 넣어야 합니다",
    "float_parsing": "숫자를 넣어야 합니다", "float_type": "숫자를 넣어야 합니다", "decimal_parsing": "숫자를 넣어야 합니다",
    "string_type": "글자를 넣어야 합니다", "bool_parsing": "예·아니오 값이어야 합니다", "bool_type": "예·아니오 값이어야 합니다",
    "literal_error": "고를 수 있는 값이 아닙니다", "enum": "고를 수 있는 값이 아닙니다",
    "greater_than": "값이 너무 작습니다", "greater_than_equal": "값이 너무 작습니다",
    "less_than": "값이 너무 큽니다", "less_than_equal": "값이 너무 큽니다",
    "string_too_long": "글이 너무 깁니다", "string_too_short": "글이 너무 짧거나 비어 있습니다",
    "too_long": "항목이 너무 많습니다", "too_short": "항목이 모자랍니다",
    "extra_forbidden": "받을 수 없는 칸이 들어 있습니다",
    "json_invalid": "보낸 내용을 읽지 못했습니다", "json_type": "보낸 내용을 읽지 못했습니다",
    "dict_type": "값의 모양이 맞지 않습니다", "model_type": "값의 모양이 맞지 않습니다",
    "model_attributes_type": "값의 모양이 맞지 않습니다", "list_type": "목록이어야 합니다",
    "date_parsing": "날짜 꼴이 맞지 않습니다", "date_type": "날짜 꼴이 맞지 않습니다",
    "date_from_datetime_parsing": "날짜 꼴이 맞지 않습니다", "datetime_parsing": "날짜·시각 꼴이 맞지 않습니다",
    "datetime_type": "날짜·시각 꼴이 맞지 않습니다", "time_parsing": "시각 꼴이 맞지 않습니다",
    "string_pattern_mismatch": "꼴이 맞지 않습니다", "url_parsing": "주소 꼴이 맞지 않습니다",
}


def _ko_error(err: dict) -> str:
    t = str(err.get("type", ""))
    if t == "value_error":
        # 직접 만든 검사(validator)의 한국어 문구는 그대로 쓴다('Value error, ' 머리만 뗀다)
        msg = str(err.get("msg", "")).removeprefix("Value error, ").strip()
        return msg if re.search(r"[가-힣]", msg) else "값이 올바르지 않습니다"
    return _KO_ERROR.get(t, "값이 올바르지 않습니다")


def _validation_message(exc: RequestValidationError, path: str = "") -> str:
    errs = exc.errors()
    # 양식 미리보기: 저장 전 서식 규칙 값(options)이 틀린 것 — 칸 이름(영어) 없이 쉬운 말로
    if re.fullmatch(r"/api/bundles/[^/]+/preview(?:/upload)?", path):
        first = _ko_error(errs[0]) if errs else "값이 올바르지 않습니다"
        return f"서식 규칙 값을 읽지 못했습니다({first}). 고친 칸을 확인하거나 화면을 새로 고친 뒤 다시 해 보세요."
    parts = []
    for err in errs[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ()) if x not in ("body", "query", "path"))
        parts.append(f"{loc or '요청'}: {_ko_error(err)}")
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _load_preview_modules(cfg: Path) -> None:
    """설정의 '미리 써 보기 모듈'(docs/stage7-design.md 9-4)을 등록부에 알린다. 설정이 깨졌으면 비운다
    (설정 오류는 요청마다 따로 알린다)."""
    from app.modules import registry
    try:
        registry.set_preview_modules(settings_mod.load(cfg).preview_modules)
    except settings_mod.SettingsError:
        registry.set_preview_modules(())


def create_app(*, config_dir: Path | None = None, token: str | None = None,
               port: int | None = None, frontend_dist: Path | None = None, rhwp_dir: Path | None = None,
               mcp_token: str | None = None) -> FastAPI:
    """port를 주면 Host 헤더의 포트까지 확인한다(run()이 준다). mcp_token을 주면 MCP 토큰으로 그 값을 쓴다
    (시험용 — 수준은 설정 폴더의 mcp_access.json, 없으면 read)."""
    @asynccontextmanager
    async def lifespan(a: FastAPI):
        # ---- 3단계 시작 정리(docs/stage3-design.md 2-2·4-4) — 실패해도 앱은 뜬다 ----
        # 24시간 지난 명단 원본 사본(행사 폴더 밖 앱 캐시)을 지운다.
        await asyncio.to_thread(roster_api.startup_cleanup, a)
        # 새 행사 가져오기 임시 폴더(<설정 폴더>/import_tmp/)는 통째로 비운다(작업 기록이 메모리에만 있다)
        try:
            await asyncio.to_thread(importer_api.startup_cleanup, a.state.config_dir)
        except OSError:
            pass
        # 앱이 갑자기 끝나 끝 기록이 없는 주차 저널을 맞춘다(진행 중이던 차량은 '확인 필요').
        try:
            await asyncio.to_thread(parking_runner.on_startup, a.state.config_dir)
        except OSError:
            pass
        # 앱을 켜 둔 동안에도 24시간 지난 원본 사본을 한 시간마다 지운다(2-2 '24시간 자동 삭제')
        async def _staging_sweeper() -> None:
            while True:
                await asyncio.sleep(3600)
                await asyncio.to_thread(roster_api.startup_cleanup, a)

        sweeper = asyncio.create_task(_staging_sweeper())
        try:
            yield
        finally:
            sweeper.cancel()
        # 앱이 끝날 때 돌던 작업을 멈춘다(부분 결과는 쓰지 않는다 — 생성 저장은 작업 끝에서만 한다).
        m = getattr(a.state, "jobs", None)
        if m is not None:
            m.cancel_all()
        # 주차 작업만 래퍼가 다음 차량 경계에서 끝나기를 최대 40초 기다린다(7-4). 다른 작업은 기다리지 않는다.
        await asyncio.gather(parking_runner.wait_for_parking(parking_runner.SHUTDOWN_WAIT_S), return_exceptions=True)

    app = FastAPI(title="행사도우미", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.config_dir = Path(config_dir) if config_dir else settings_mod.config_dir()
    app.state.token = token or secrets.token_urlsafe(32)
    app.state.mcp = mcp_access.McpAccess.start(app.state.config_dir, token=mcp_token)
    from app.printing import userfonts
    userfonts.set_config_dir(app.state.config_dir)   # 설정 > 글꼴에서 넣은 글꼴(<설정 폴더>/fonts)을 인쇄·PDF가 찾게
    app.state.session_file = None       # run()이 session.json 위치·포트·pid를 넣는다(설정 화면이 토큰을 새로 쓸 때)
    app.state.session_info = None
    app.state.today = None  # 시험에서 날짜를 고정할 때 바꾼다
    _load_preview_modules(app.state.config_dir)
    dev = os.environ.get(ENV_DEV) == "1"
    dist = Path(frontend_dist) if frontend_dist else FRONTEND_DIST

    # ---- 오류 형식 ----
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(ExternalError)
    async def _external_error(_: Request, exc: ExternalError):
        # MCP 경로(app.pipeline.external): ErrorBody + 덧붙임 칸(fields·markers·brief_token·retry_after_s 등)
        resp = _error(exc.status, exc.code, exc.message, exc.extra)
        if exc.status == 429 and "retry_after_s" in exc.extra:
            resp.headers["Retry-After"] = str(exc.extra["retry_after_s"])
        return resp

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return _error(404, "not_found", str(exc) or "찾을 수 없습니다")

    @app.exception_handler(NeedsUpdate)
    async def _needs_update(_: Request, exc: NeedsUpdate):
        # 더 새 앱이 저장한 행사를 id로 직접 열 때(북마크·다른 탭). 404로 보이면 행사가 사라진 줄 안다.
        return _error(409, "needs_update", str(exc))

    @app.exception_handler(RevisionConflict)
    async def _conflict(_: Request, exc: RevisionConflict):
        return _error(409, "revision_conflict", str(exc) or "다른 곳에서 먼저 저장했습니다. 다시 불러온 뒤 고치세요.")

    @app.exception_handler(secret_store.SecretStoreError)
    async def _secret_error(_: Request, exc: secret_store.SecretStoreError):
        return _error(503, "secret_store", str(exc))

    @app.exception_handler(settings_mod.SettingsError)
    async def _settings_error(_: Request, exc: settings_mod.SettingsError):
        return _error(500, "settings", str(exc))

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):
        return _error(422, "invalid", _validation_message(exc, request.url.path))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 403: "forbidden", 405: "invalid"}.get(exc.status_code, "invalid")
        msg = {404: "찾을 수 없습니다", 405: "허용되지 않는 요청 방식입니다"}.get(exc.status_code, str(exc.detail))
        return _error(exc.status_code, code, msg)

    @app.exception_handler(OSError)
    async def _io(_: Request, exc: OSError):
        return _error(500, "io", f"파일을 읽거나 쓰지 못했습니다: {exc.strerror or exc}")

    # ---- 인증·Host 검사 (같은 PC의 다른 프로그램·DNS 리바인딩 차단) ----
    @app.middleware("http")
    async def _guard(request: Request, call_next):
        if not _host_ok(request.headers.get("host", ""), port, dev):
            return _error(403, "forbidden", "허용되지 않은 주소로 접속했습니다. 127.0.0.1 주소로 여세요.")
        if request.url.path.startswith("/api"):
            header = request.headers.get(HEADER)
            mcp = app.state.mcp
            if header and mcp.token and hmac.compare_digest(header.encode(), mcp.token.encode()):
                # MCP 커넥터 토큰: 허용 목록(메서드 + 경로 꼴 + 수준)만. 쿠키로는 받지 않는다
                if not mcp_access.allowed(mcp.level, request.method, request.url.path,
                                          dict(request.query_params)):
                    return _error(403, "forbidden", "지금 허용 범위로는 할 수 없는 요청입니다. 앱 화면에서 하거나, "
                                                    "[설정] 화면 아래쪽 'Claude 데스크톱 연결 (MCP)' 칸의 허용 범위를 확인하세요.")
                return await call_next(request)
            given = header or request.cookies.get(COOKIE) or ""
            if not hmac.compare_digest(given.encode(), app.state.token.encode()):
                return _error(403, "forbidden", "접속 확인이 필요합니다. 앱을 시작할 때 보여 준 주소로 다시 여세요.",
                              {"reason": "session"})
            if header is None and request.method not in _SAFE_METHODS and not _same_origin(request, dev):
                return _error(403, "forbidden", "다른 주소의 페이지에서 보낸 요청이라 막았습니다. 행사도우미 화면에서 다시 하세요.")
        return await call_next(request)

    if dev:
        # 미들웨어는 나중에 넣은 것이 바깥 — 사전 요청(OPTIONS)이 토큰 검사 전에 처리된다.
        app.add_middleware(
            CORSMiddleware, allow_origins=DEV_ORIGINS, allow_credentials=True,
            allow_methods=["*"], allow_headers=["*"],
        )

    @app.get("/auth", include_in_schema=False)
    def auth(t: str = "") -> Response:
        if not hmac.compare_digest(t.encode(), app.state.token.encode()):
            return _error(403, "forbidden", "접속 주소가 맞지 않습니다. 앱을 다시 시작해 새 주소로 여세요.")
        resp = RedirectResponse("/", status_code=303)
        # 브라우저를 닫았다 다시 열어도 앱이 켜져 있는 동안은 그대로 쓰게 수명을 준다(세션 쿠키면 창을 닫는 순간
        # 사라져 터미널의 긴 주소를 다시 찾아야 했다). 토큰은 앱을 켤 때마다 새로 만들므로 앱을 끄면 옛 쿠키는
        # 저절로 무효가 된다. 같은 사용자 계정의 다른 프로그램이 읽을 수 있는 곳(session.json 0600)과 보호 수준이 같다.
        resp.set_cookie(COOKIE, app.state.token, httponly=True, samesite="strict", path="/",
                        max_age=COOKIE_MAX_AGE_S)
        return resp

    app.include_router(events_api.router)
    app.include_router(system_api.router)
    app.include_router(oslocal_api.router)      # 폴더 선택 창·폴더 열기(/api/system/*)
    app.include_router(mcp_api.router)          # MCP 커넥터 접근 설정(수준·토큰 발급, docs/mcp-design.md 5-5)
    app.include_router(brand_api.router)
    app.include_router(fonts_api.router)        # 설정 > 글꼴: 글꼴 파일 넣기·빼기(<설정 폴더>/fonts)
    app.include_router(holidays_api.router)     # 내장 공휴일 보기(설정 화면)
    # ---- 2단계 라우터 — 모두 SPA 폴백(아래 /{path:path})보다 먼저 등록한다 ----
    app.include_router(pipeline_api.router)     # 생성·이름 후보·다시 채우기·내보내기·예산 제안·견본 시험
    app.include_router(docs_editor_api.router)  # 화면 편집기(rhwp) 편집본 HWPX 열기·저장
    app.include_router(docs_api.router)         # 문서 읽기·저장·입력·채택·이름
    app.include_router(jobs_api.router)         # 작업 조회·취소
    app.include_router(blocks_api.router)       # 장소 규칙 표
    app.include_router(exporter_api.router)     # 내보내기 점검
    app.include_router(bundles_api.router)      # 양식 묶음
    # ---- 3단계 라우터(docs/stage3-design.md 7-2) — 모듈이 열리지 않았으면 각 라우터가 404를 낸다 ----
    app.include_router(roster_api.router)       # 명단·가져오기·시나리오 내빈·당일 출석
    app.include_router(printing_api.router)     # 명패·서명부 출력과 증빙(자리배치 출력도 /print/seating)
    app.include_router(seating_api.router)      # 자리배치 편집·제안·확정
    app.include_router(parking_api.router)      # 주차 점검·계정·세션·대상·실행
    app.include_router(notice_api.router)       # 안내 받는 사람·CSV(문안은 2단계 docs 경로)
    app.include_router(privacy_api.router)      # 개인정보 항목표·삭제·보존
    # ---- 4단계 라우터(docs/stage4-design.md 7-2) — 모듈이 열리지 않았으면 각 경로가 404를 낸다 ----
    # 모듈 전용 고정 경로를 먼저 등록한다(현수막 GET …/promo/banner가 시안 공용 경로 묶음보다 앞서야 한다).
    app.include_router(promo_banner_api.router)     # 현수막·배너 품목표·상태·점검·품목 출력·발주 지시서·파일
    app.include_router(promo_slides_api.router)     # 진행 슬라이드(…/promo/slides/deck/…)
    app.include_router(promo_signage_api.router)    # 안내 표시판
    app.include_router(promo_poster_api.router)     # 포스터 시안·대표·현재본·판형·출력 + /api/promo/signatures
    # ---- 5단계 라우터(docs/stage5-design.md 7-2) — 모듈이 열리지 않았으면 각 경로가 404를 낸다 ----
    # 모듈 고정 경로(…/pages/recruit_page·esign·survey/…)를 공통 경로(…/pages/{module}/…)보다 먼저 등록한다.
    app.include_router(attendee_pages_api.router)   # /api/attendee-pages/* 웹 앱 설정·관리 열쇠·연결 시험·스크립트
    app.include_router(attendee_recruit_api.router)  # 모집 페이지 + 대기 목록(/roster/waitlist)
    app.include_router(attendee_esign_api.router)    # 전자서명 대조·서명·가져오기·서명부·증빙·링크·접수대
    app.include_router(attendee_survey_api.router)   # 만족도 문항·집계·주관식·파일 가져오기·출력
    app.include_router(attendee_event_page_api.router)   # 행사 소개 페이지(소개글·찾아오는 길·올리기·QR·HTML 판)
    app.include_router(attendee_api.router)          # 공통: 보기·입력·올리기·상태·토큰·새로 보기·구글 쪽 지우기·QR·만족도 pull
    # ---- 6단계 라우터(docs/stage6-design.md 7-2) — 모듈이 열리지 않았으면 각 경로가 404를 낸다 ----
    # 영수증 고정 경로(…/accounting/receipts/…)를 공통 경로(…/accounting/{module}/inputs)보다 먼저 등록한다.
    app.include_router(accounting_receipts_api.router)   # 영수증 보기·올리기·인식·확인·원본 지우기
    app.include_router(accounting_api.router)            # 공통: …/accounting/{module}/inputs
    # ---- 7단계 라우터(docs/stage7-design.md 6-2) — 모듈이 열리지 않았으면 각 경로가 404를 낸다 ----
    # 결과보고 전용 경로(…/report/*)는 글 문서 기계 경로(…/docs/report/*)와 겹치지 않는다.
    # 요청함(/api/requests/admin/*)을 동료 탭(/api/requests*)보다 먼저 등록한다(앱 전역 scope='app', 행사 밖).
    app.include_router(report_api.router)                # 결과보고 사실·사진·확정 스냅샷·CSV
    app.include_router(retro_api.router)                 # 회고 저장·제안·확정·내보내기·이어받기·오프셋 제안 + /api/retro-library
    app.include_router(feedback_admin_api.router)        # 관리자 요청함(관리 열쇠·동료·가져오기·분석·보고서·이슈 초안·보관함)
    app.include_router(feedback_api.router)              # 기능 요청 탭(연결·검사·보내기·상태·파일)
    # ---- 새 행사 가져오기(docs/event-import-design.md 5-1) ----
    app.include_router(importer_api.router)              # /api/event-import 올리기·결과·읽은 글·그만두기
    app.include_router(importer_api.refs_router)         # /api/events/{id}/references 붙이기·목록·빼기

    # ---- 작업 관리자와 단위 사이 훅 ----
    jobs_api.manager_for(app)                   # app.state.jobs
    pipeline_hooks.install(app)

    # ---- 한글 편집기(rhwp-studio) ----
    studio = Path(rhwp_dir) if rhwp_dir else RHWP_STUDIO_DIR

    @app.get("/rhwp/{path:path}", include_in_schema=False)
    def rhwp_studio(path: str) -> Response:
        base = studio.resolve()
        if not (base / "index.html").is_file():
            return _error(404, "not_found", "한글 편집기가 설치되지 않았습니다(scripts/build_rhwp_studio.sh)")
        target = (base / (path or "index.html")).resolve()
        if target.is_dir():
            target = target / "index.html"
        if not target.is_relative_to(base) or not target.is_file():
            return _error(404, "not_found", "찾을 수 없습니다")
        # 이름에 해시가 든 assets/는 오래 두고, 나머지(index.html 등)는 매번 확인한다
        cache = "public, max-age=31536000, immutable" if "/assets/" in f"/{path}" else "no-cache"
        return FileResponse(target, media_type=_RHWP_TYPES.get(target.suffix.lower()),
                            headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})

    # ---- 빌드된 화면 ----
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            return _error(404, "not_found", "없는 API입니다")
        index = dist / "index.html"
        if not index.is_file():
            if path == "":
                return HTMLResponse(_NOT_BUILT)
            return _error(404, "not_found", "찾을 수 없습니다")
        if path:
            base = dist.resolve()
            target = (base / path).resolve()
            if target.is_relative_to(base) and target.is_file():
                return FileResponse(target)
        # SPA라 모르는 경로는 index.html이 처리한다.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


# ---- 실행 ------------------------------------------------------------------

def _bind(start: int) -> tuple[socket.socket, int]:
    last: OSError | None = None
    for p in range(start, start + PORT_TRIES):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":
            # 윈도우의 SO_REUSEADDR는 남의 포트를 가로챌 수 있어 배타 옵션을 쓴다.
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", p))
            s.listen(128)
            s.set_inheritable(True)
            return s, p
        except OSError as e:
            last = e
            s.close()
    raise SystemExit(f"포트 {start}~{start + PORT_TRIES - 1}가 모두 사용 중입니다. "
                     f"{ENV_PORT} 환경변수로 다른 포트를 지정하세요. ({last})")


def _write_session(path: Path, port: int, token: str, mcp: mcp_access.McpAccess | None = None) -> None:
    """session.json(0600): port·token·pid + MCP 커넥터 토큰(mcp_token·mcp_level). 다리는 호출마다 다시 읽는다."""
    mcp_access.write_session_file(path, port, token, os.getpid(), mcp)


def _remove_session(path: Path) -> None:
    # 다른 인스턴스가 덮어쓴 파일은 지우지 않는다.
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError):
        pass


def run() -> None:
    import uvicorn

    try:
        start = int(os.environ.get(ENV_PORT, DEFAULT_PORT))
    except ValueError:
        raise SystemExit(f"{ENV_PORT} 값이 숫자가 아닙니다")
    cfg = settings_mod.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    sock, port = _bind(start)
    token = secrets.token_urlsafe(32)
    app = create_app(config_dir=cfg, token=token, port=port)
    session = cfg / SESSION_FILE
    app.state.session_file = session
    app.state.session_info = {"port": port, "pid": os.getpid()}
    _write_session(session, port, token, app.state.mcp)

    url = f"http://127.0.0.1:{port}/auth?t={token}"
    print(f"{url} 을 브라우저로 여세요", flush=True)
    if not os.environ.get(ENV_NO_BROWSER):
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()

    try:
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        server.run(sockets=[sock])
    finally:
        _remove_session(session)
        sock.close()


if __name__ == "__main__":
    run()
