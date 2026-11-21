"""참석자 페이지 설정·연결 시험 API(docs/stage5-design.md 2-4·7-2). main.py 등록은 통합 갈래가 한다.

| GET  /api/attendee-pages/check       | WebappCheck(형식·열쇠 저장·ping으로 도달·접근 수준·판·시간대)                      |
| GET  /api/attendee-pages/script      | Code.gs·Page.html·appsscript.json 원문(비밀 없음, [스크립트 복사])                  |
| GET  /api/attendee-pages/key         | WebappKeyStatus — 저장 여부와 회전 확인용 행사 수. 열쇠 원문은 돌려주지 않는다        |
| POST /api/attendee-pages/key         | 새 관리 열쇠(43자) → 보안 저장소 'webapp:default'. 응답에 **한 번만** 원문(no-store) |
|                                       | 이미 있으면 {"rotate": true}여야 한다(아니면 409 webapp_key + 영향 행사 수)          |
| POST /api/attendee-pages/key/import  | 기존 열쇠 넣기 {key} → 형식 검사 → 저장 → 연결 시험. 응답에 열쇠 없음                |
| PUT  /api/attendee-pages/settings    | Settings.attendee_pages만 저장(주소 R14 검사)                                         |

모두 5단계 모듈 가운데 하나라도 열렸을 때만 열린다(registry.attendee_pages_enabled, 아니면 404). 관리 열쇠는
프런트로 보내지 않고 백엔드가 직접 웹 앱을 부른다(만들기 응답의 한 번 표시만 예외). 열쇠·요청 본문은 로그에 남기지 않는다.
시험은 app.state.webapp_transport에 httpx.MockTransport를 넣는다(사용자 설정·환경변수로는 바꿀 수 없다).
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ValidationError

from app import secrets as secret_store
from app import settings as settings_mod
from app.api.deps import ApiError, config_dir, load_settings
from app.attendee import config as page_config
from app.attendee import tokens, webapp
from app.contracts import (ATTENDEE_PAGE_INPUTS, ATTENDEE_PAGE_KIND, RESPONSE_PAGE_KINDS, AttendeePageSettings,
                           EsignInputs, WebappCheck)
from app.events.store import EventStore
from app.modules import registry

router = APIRouter(prefix="/api/attendee-pages", tags=["attendee-pages"])

ROTATE_WARNING = ("관리 열쇠를 바꾸면 이미 보낸 모든 행사의 개인 서명 링크가 한꺼번에 무효가 되고, 바꾸기 전 신청과 뒤 재제출이 "
                  "같은 사람으로 잡히지 않으며, 열려 있던 참석자 화면은 새로 고쳐야 제출됩니다. 진행 중 행사는 공용 QR·종이 "
                  "서명부로 대체하거나 링크를 다시 보내세요. 새 열쇠를 스크립트 속성 ADMIN_KEY에 붙여 넣은 뒤 [연결 시험]을 하세요.")


class WebappKeyStatus(BaseModel):
    saved: bool
    live_personal_events: int = 0     # 개인 서명 링크가 아직 살아 있는 행사 수(2-3 회전 결합 효과)
    open_pages: int = 0               # 접수 중(test·open)인 페이지 수


class NewKeyBody(BaseModel):
    rotate: bool = False


class NewKeyView(BaseModel):
    key: str                          # 한 번만 보이는 원문. 화면은 복사 후 지운다
    rotated: bool
    status: WebappKeyStatus
    message: str


class ImportKeyBody(BaseModel):
    key: str = ""                     # 모델 제약을 두지 않는다 — 검증 오류 문구로 값이 새지 않게 직접 본다
    replace: bool = False             # 이미 다른 열쇠가 저장돼 있을 때 바꾸기를 확인함


class ImportKeyView(BaseModel):
    saved: bool
    check: WebappCheck


class ScriptView(BaseModel):
    files: dict[str, str]             # 파일 이름 → 원문
    script_version: int
    page_version: int


def _require_enabled() -> None:
    if not registry.attendee_pages_enabled():
        raise ApiError(404, "not_found", "참석자 페이지 모듈이 아직 열리지 않았습니다.")


def _transport(request: Request):
    return getattr(request.app.state, "webapp_transport", None)


def read_key() -> tuple[str | None, str | None]:
    """(열쇠, 읽기 오류 문구). 보안 저장소를 못 읽어도 연결 시험 화면은 뜬다."""
    try:
        return secret_store.get_secret(secret_store.webapp_key()), None
    except secret_store.SecretStoreError as e:
        return None, str(e)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_inputs(folder: Path, module: str):
    path = folder / "outputs" / module / "inputs.json"
    try:
        return ATTENDEE_PAGE_INPUTS[module].model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return None


def key_impact(request: Request) -> tuple[int, int]:
    """(개인 링크가 살아 있는 행사 수, 접수 중 페이지 수). 행사 폴더가 없으면 (0, 0). 값은 읽지 않는다."""
    s = load_settings(request)
    if not s.events_root or not Path(s.events_root).is_dir():
        return 0, 0
    now = _now()
    live = open_pages = 0
    for ev, name in EventStore(Path(s.events_root)).list():
        folder = Path(s.events_root) / name
        for module in ATTENDEE_PAGE_INPUTS:
            if ATTENDEE_PAGE_KIND[module] not in RESPONSE_PAGE_KINDS:   # 행사 소개는 접수 페이지가 아니다
                continue
            inp = _read_inputs(folder, module)
            if inp is None:
                continue
            if inp.status in ("test", "open"):
                open_pages += 1
            if isinstance(inp, EsignInputs) and inp.personal_links and inp.status != "closed":
                if page_config.link_expires(ev, inp) > now:
                    live += 1
    return live, open_pages


def _status(request: Request, saved: bool) -> WebappKeyStatus:
    live, open_pages = key_impact(request)
    return WebappKeyStatus(saved=saved, live_personal_events=live, open_pages=open_pages)


@router.get("/check", response_model=WebappCheck)
def check(request: Request) -> WebappCheck:
    _require_enabled()
    s = load_settings(request).attendee_pages
    key, err = read_key()
    return webapp.run_check(s, key, key_error=err, transport=_transport(request))


@router.get("/script", response_model=ScriptView)
def script() -> ScriptView:
    _require_enabled()
    gas_dir = Path(webapp.__file__).parent / "gas"
    files: dict[str, str] = {}
    for name in ("Code.gs", "Page.html", "appsscript.json"):
        p = gas_dir / name
        if p.is_file():
            files[name] = p.read_text(encoding="utf-8")
    if len(files) != 3:
        raise ApiError(404, "not_found", "스크립트 원본이 앱에 없습니다. 앱을 다시 설치하세요.")
    exp = webapp.expected()
    return ScriptView(files=files, script_version=exp.script_version, page_version=exp.page_version)


@router.get("/key", response_model=WebappKeyStatus)
def key_status(request: Request) -> WebappKeyStatus:
    _require_enabled()
    return _status(request, secret_store.has_secret(secret_store.webapp_key()))


@router.post("/key", response_model=NewKeyView)
def new_key(request: Request, response: Response, body: NewKeyBody | None = None) -> NewKeyView:
    _require_enabled()
    rotate = bool(body and body.rotate)
    existed = secret_store.has_secret(secret_store.webapp_key())
    if existed and not rotate:
        st = _status(request, True)
        raise ApiError(409, "webapp_key",
                       f"관리 열쇠가 이미 있습니다. 바꾸면 개인 서명 링크가 살아 있는 행사 {st.live_personal_events}건, "
                       f"접수 중인 페이지 {st.open_pages}건에 영향이 있습니다. 바꾸려면 회전을 확인하세요. " + ROTATE_WARNING)
    key = tokens.new_admin_key()
    secret_store.set_secret(secret_store.webapp_key(), key)
    response.headers["Cache-Control"] = "no-store"
    msg = ("새 관리 열쇠를 보안 저장소에 넣었습니다. 이 화면에서 한 번만 보입니다 — 복사해 Apps Script "
           "'프로젝트 설정 → 스크립트 속성 ADMIN_KEY'에 붙여 넣으세요. 다시 보려면 새로 만들어야 합니다.")
    if existed:
        msg = ROTATE_WARNING
    return NewKeyView(key=key, rotated=existed, status=_status(request, True), message=msg)


@router.post("/key/import", response_model=ImportKeyView)
def import_key(request: Request, body: ImportKeyBody) -> ImportKeyView:
    _require_enabled()
    value = (body.key or "").strip()
    if not tokens.valid_admin_key(value):
        raise ApiError(422, "invalid", "관리 열쇠 형식이 아닙니다(영문·숫자·-·_ 32자 이상). 스크립트 속성 ADMIN_KEY 값을 그대로 넣으세요.")
    s = load_settings(request).attendee_pages
    try:
        existing = secret_store.get_secret(secret_store.webapp_key())
    except secret_store.SecretStoreError as e:
        raise ApiError(409, "webapp_key", "보안 저장소에서 지금 열쇠를 읽지 못해 덮어쓰지 않았습니다. 키체인 잠금을 풀고 "
                                          "다시 하세요.") from e
    if existing and existing != value:
        # 이미 다른 열쇠가 있다 — 원래 열쇠는 다시 볼 수 없으므로(한 번만 표시) 확인 없이 덮어쓰지 않는다
        if not body.replace:
            st = _status(request, True)
            raise ApiError(409, "webapp_key",
                           f"관리 열쇠가 이미 저장돼 있습니다. 다른 값으로 바꾸면 개인 서명 링크가 살아 있는 행사 "
                           f"{st.live_personal_events}건, 접수 중인 페이지 {st.open_pages}건에 영향이 있습니다. "
                           "바꾸려면 확인하세요.")
        # 바꾸기 전에 새 값으로 연결 시험 — 웹 앱이 그 열쇠를 거절하면 저장하지 않는다(옛 열쇠를 지키기)
        check = webapp.run_check(s, value, transport=_transport(request))
        if check.key_ok is False:
            return ImportKeyView(saved=False, check=check)
        secret_store.set_secret(secret_store.webapp_key(), value)
        return ImportKeyView(saved=True, check=check)
    secret_store.set_secret(secret_store.webapp_key(), value)
    return ImportKeyView(saved=True, check=webapp.run_check(s, value, transport=_transport(request)))


@router.put("/settings", response_model=AttendeePageSettings)
def put_settings(request: Request, body: AttendeePageSettings) -> AttendeePageSettings:
    _require_enabled()
    try:
        url = webapp.normalize_url_for_save(body.webapp_url)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    clean = body.model_copy(update={"webapp_url": url, "google_contact": body.google_contact.strip()})
    s = load_settings(request).model_copy(update={"attendee_pages": clean})
    settings_mod.save(s, config_dir(request))
    return clean
