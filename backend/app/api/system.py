"""설정·비밀값·처음 실행·공급자·모듈 등록부 API."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app import secrets as secret_store
from app import settings as settings_mod
from app.api.deps import ApiError, config_dir, load_settings
from app.contracts import ModuleView, Settings, SettingsView
from app.llm import router as llm_router
from app.llm.base import ProviderConfig, ProviderError, ProviderStatus
from app.modules.registry import all_modules, enabled_flags, is_preview

router = APIRouter(prefix="/api", tags=["system"])


class SecretBody(BaseModel):
    value: str = Field(min_length=1)


class EventsRootBody(BaseModel):
    path: str = Field(min_length=1)
    create: bool = False


def _view(s: Settings) -> SettingsView:
    present: dict[str, bool] = {}
    for p in s.providers:
        try:
            present[p.id] = secret_store.has_secret(secret_store.provider_key(p.id))
        except (secret_store.SecretStoreError, ValueError):
            # 저장소를 못 읽어도 설정 화면은 떠야 한다.
            present[p.id] = False
    return SettingsView(settings=s, secrets_present=present, needs_setup=not s.events_root)


def _expand_path(raw: str, what: str) -> Path:
    """사용자가 적은 경로를 펼친다. 쓸 수 없는 값은 500 대신 422로 돌려준다.

    - NUL 등 제어 문자가 든 경로는 파일 시스템이 받지 못하므로 저장 전에 막는다.
    - '~없는사용자/…'는 expanduser()가 RuntimeError를 내므로 잡아서 알린다.
    """
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ApiError(422, "invalid", f"{what} 경로에 쓸 수 없는 제어 문자가 들어 있습니다.")
    try:
        p = Path(raw).expanduser()
    except RuntimeError as e:
        raise ApiError(422, "invalid", f"홈 폴더를 알 수 없는 경로입니다: {raw}") from e
    if not p.is_absolute():
        raise ApiError(422, "invalid", f"{what}는 전체 경로로 적어야 합니다: {raw}")
    return p


def _normalize_root(raw: str) -> Path:
    return _expand_path(raw, "행사 폴더")


def _validate(s: Settings) -> Settings:
    ids = [p.id for p in s.providers]
    if len(ids) != len(set(ids)):
        raise ApiError(422, "invalid", "공급자 id가 겹칩니다. 공급자마다 다른 id를 쓰세요.")
    for p in s.providers:
        if p.kind == "openai_compat" and not p.base_url:
            raise ApiError(422, "invalid", f"OpenAI 호환 공급자 '{p.id}'에 API 주소(base_url)가 없습니다.")
    known = set(ids)
    if s.default_provider is not None and s.default_provider not in known:
        raise ApiError(422, "invalid", f"전역 기본 공급자 '{s.default_provider}'가 공급자 목록에 없습니다.")
    for mod, pid in s.module_providers.items():
        if pid not in known:
            raise ApiError(422, "invalid", f"모듈 '{mod}'에 지정한 공급자 '{pid}'가 공급자 목록에 없습니다.")
    if s.events_root:
        root = _normalize_root(s.events_root)
        if not root.exists():
            # 만들지는 화면이 묻는다 — POST /api/setup/events-root
            raise ApiError(422, "folder_missing", f"행사 폴더가 없습니다: {root}")
        if not root.is_dir():
            raise ApiError(422, "invalid", f"행사 폴더 자리에 파일이 있습니다: {root}")
        s = s.model_copy(update={"events_root": str(root)})
    font = (s.brand_font_dir or "").strip()
    if not font:
        s = s.model_copy(update={"brand_font_dir": None})
    else:
        fp = _expand_path(font, "학교 서체 폴더")
        # 폴더가 없어도 저장은 한다 — 서체가 없으면 화면이 대체 서체로 그려질 뿐이다.
        s = s.model_copy(update={"brand_font_dir": str(fp)})
    # 5단계: 웹 앱 주소는 /exec만 저장한다(R14 — /dev·형식 밖 주소 거절). 검사는 attendee/webapp 한 곳
    from app.attendee.webapp import normalize_url_for_save
    try:
        url = normalize_url_for_save(s.attendee_pages.webapp_url)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    if url != s.attendee_pages.webapp_url:
        s = s.model_copy(update={"attendee_pages": s.attendee_pages.model_copy(update={"webapp_url": url})})
    return s


@router.get("/settings", response_model=SettingsView)
def get_settings(request: Request) -> SettingsView:
    return _view(load_settings(request))


@router.put("/settings", response_model=SettingsView)
def put_settings(request: Request, body: Settings) -> SettingsView:
    s = _validate(body)
    settings_mod.save(s, config_dir(request))
    return _view(s)


@router.post("/setup/events-root", response_model=SettingsView)
def setup_events_root(request: Request, body: EventsRootBody) -> SettingsView:
    root = _normalize_root(body.path)
    if root.exists() and not root.is_dir():
        raise ApiError(422, "invalid", f"행사 폴더 자리에 파일이 있습니다: {root}")
    if not root.exists():
        if not body.create:
            raise ApiError(422, "folder_missing", f"행사 폴더가 없습니다: {root}")
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ApiError(422, "invalid", f"행사 폴더를 만들지 못했습니다: {root} ({e.strerror or e})") from e
    s = load_settings(request).model_copy(update={"events_root": str(root)})
    settings_mod.save(s, config_dir(request))
    return _view(s)


@router.put("/secrets/{name}", status_code=204)
def put_secret(name: str, body: SecretBody) -> Response:
    if name.startswith("webapp:"):
        # 웹 앱 관리 열쇠는 전용 경로(/api/attendee-pages/key·key/import)로만 — 형식 검사·연결 확인을 거친다
        raise ApiError(422, "invalid", "웹 앱 관리 열쇠는 참석자 페이지 설정 화면에서 만들거나 넣으세요")
    if name.startswith(("frsubmit:", "frinbox:")):
        # 7단계 제출 토큰·요청함 관리 열쇠는 기능 요청 화면의 전용 경로로만(형식 검사·연결 확인, S9)
        raise ApiError(422, "invalid", "기능 요청의 요청 받는 곳 코드·관리 열쇠는 기능 요청 화면에서 넣으세요")
    try:
        secret_store.set_secret(name, body.value)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return Response(status_code=204)


@router.delete("/secrets/{name}", status_code=204)
def delete_secret(name: str) -> Response:
    try:
        secret_store.delete_secret(name)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return Response(status_code=204)


@router.post("/providers/check", response_model=ProviderStatus)
async def check_unsaved_provider(body: ProviderConfig) -> ProviderStatus:
    """저장하지 않은 공급자 설정을 점검한다(처음 실행 화면·공급자 추가 중, D7).

    CLI는 설치·판 번호·로그인(짧은 실제 호출)을, API는 키·주소를 본다. 키는 같은 id로 저장된 것이 있으면 쓴다.
    """
    try:
        secret = secret_store.get_secret(secret_store.provider_key(body.id))
    except (secret_store.SecretStoreError, ValueError):
        secret = None
    return await llm_router.check_provider(body, secret)


@router.post("/providers/{provider_id}/check", response_model=ProviderStatus)
async def check_provider(request: Request, provider_id: str) -> ProviderStatus:
    """저장된 공급자의 [연결 시험](D7). 응답 모양은 ProviderStatus(ok·detail·installed·version·logged_in·guide·alternatives)."""
    s = load_settings(request)
    config = next((p for p in s.providers if p.id == provider_id), None)
    if config is None:
        raise ApiError(404, "not_found", f"등록되지 않은 공급자입니다: {provider_id}")
    secret = secret_store.get_secret(secret_store.provider_key(provider_id))
    try:
        return await llm_router.check_provider(config, secret)
    except ProviderError as e:
        raise ApiError(502, "provider", str(e)) from e


@router.get("/modules", response_model=list[ModuleView])
def list_modules(request: Request) -> list[ModuleView]:
    s = load_settings(request)
    out: list[ModuleView] = []
    for m in all_modules():
        provider_id: str | None = None
        if m.uses_llm:  # AI를 쓰지 않는 모듈에 공급자를 보이면 헷갈린다
            try:
                provider_id = llm_router.resolve(s, m.id).id
            except ProviderError:
                provider_id = None
        out.append(ModuleView(
            id=m.id, name=m.name, stage=m.stage, description=m.description,
            implemented=m.implemented,
            handles_personal_data=m.handles_personal_data, uses_llm=m.uses_llm,
            provider_id=provider_id, doc_kind=m.doc_kind, screen=m.screen,
            scope=m.scope, preview=is_preview(m), env_flag=m.id in enabled_flags(),
        ))
    return out
