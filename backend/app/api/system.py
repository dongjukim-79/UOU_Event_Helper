"""설정·비밀값·처음 실행·공급자·모듈 등록부 API."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import platformdirs
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app import secrets as secret_store
from app import settings as settings_mod
from app.api.deps import ApiError, config_dir, load_settings
from app.contracts import ModuleView, Settings, SettingsView
from app.llm import models as llm_models
from app.llm import router as llm_router
from app.llm.base import CLI_KINDS, ProviderConfig, ProviderError, ProviderKind, ProviderStatus
from app.modules.registry import all_modules, enabled_flags, is_preview

router = APIRouter(prefix="/api", tags=["system"])


class SecretBody(BaseModel):
    value: str = Field(min_length=1)


class EventsRootBody(BaseModel):
    path: str = Field(min_length=1)
    create: bool = False


class SetupDefaults(BaseModel):
    """처음 실행·설정 화면이 칸을 미리 채우고 예시를 보일 때 쓰는 이 PC의 기본 경로."""
    events_root: str        # 문서 폴더/행사도우미 (전체 경로)
    documents_dir: str      # 이 PC의 문서 폴더 (전체 경로)
    sep: str                # 경로 구분 문자 ('/' 또는 '\\')


DEFAULT_ROOT_NAME = "행사도우미"


def _documents_dir() -> Path:
    """이 PC의 문서 폴더. 못 찾으면 홈 폴더 아래 Documents."""
    try:
        d = platformdirs.user_documents_dir()
    except Exception:  # noqa: BLE001 — OS마다 실패 모양이 달라 기본값으로 넘어간다
        d = ""
    p = Path(d) if d else Path.home() / "Documents"
    return p if p.is_absolute() else Path.home() / "Documents"


def default_events_root() -> Path:
    """README가 말하는 기본 행사 루트: 문서/행사도우미."""
    return _documents_dir() / DEFAULT_ROOT_NAME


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
        example = default_events_root() if what == "행사 폴더" else _documents_dir() / "폴더 이름"
        raise ApiError(422, "invalid", f"{what}는 전체 경로로 적어야 합니다: {raw} (예: {example})")
    return p


def _normalize_root(raw: str) -> Path:
    return _expand_path(raw, "행사 폴더")


def _validate(s: Settings, create_root: bool = False) -> Settings:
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
    make_root: Path | None = None
    if s.events_root:
        root = _normalize_root(s.events_root)
        if root.exists() and not root.is_dir():
            raise ApiError(422, "invalid", f"행사 폴더 자리에 파일이 있습니다: {root}")
        if not root.exists():
            # 만들지는 화면이 묻는다 — create_root(설정 화면) 또는 POST /api/setup/events-root(처음 실행)
            if not create_root:
                raise ApiError(422, "folder_missing", f"행사 폴더가 없습니다: {root}")
            make_root = root  # 다른 칸 검사를 모두 통과한 뒤에 만든다(저장이 거절되면 폴더도 생기지 않게)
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
    if make_root is not None:
        _make_root(make_root)
    return s


def _make_root(root: Path) -> None:
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ApiError(422, "invalid", f"행사 폴더를 만들지 못했습니다: {root} ({e.strerror or e})") from e


@router.get("/settings", response_model=SettingsView)
def get_settings(request: Request) -> SettingsView:
    return _view(load_settings(request))


@router.get("/setup/defaults", response_model=SetupDefaults)
def setup_defaults() -> SetupDefaults:
    """이 PC의 기본 행사 루트(문서/행사도우미)와 문서 폴더 — 처음 실행 칸을 미리 채운다. 폴더는 만들지 않는다."""
    return SetupDefaults(events_root=str(default_events_root()), documents_dir=str(_documents_dir()), sep=os.sep)


@router.put("/settings", response_model=SettingsView)
def put_settings(request: Request, body: Settings, create_root: bool = False) -> SettingsView:
    """create_root가 참이면 없는 행사 폴더를 만든 뒤 저장한다(설정 화면의 [폴더 만들고 저장])."""
    s = _validate(body, create_root)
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
        _make_root(root)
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
async def check_unsaved_provider(request: Request, body: ProviderConfig) -> ProviderStatus:
    """저장하지 않은 공급자 설정을 점검한다(처음 실행 화면·공급자 추가 중, D7).

    CLI는 설치·판 번호·로그인(짧은 실제 호출)을, API는 키·주소를 본다. 키는 같은 id로 저장된 것이 있으면 쓴다.
    결과는 위쪽 막대 'AI 준비됨' 표시에 쓰려고 기록한다(같은 설정일 때만 그 기록을 믿는다).
    """
    try:
        secret = secret_store.get_secret(secret_store.provider_key(body.id))
    except (secret_store.SecretStoreError, ValueError):
        secret = None
    status = await llm_router.check_provider(body, secret)
    _record_check(request, body, status.ok)
    return status


@router.post("/providers/{provider_id}/check", response_model=ProviderStatus)
async def check_provider(request: Request, provider_id: str) -> ProviderStatus:
    """저장된 공급자의 [연결 시험](D7). 응답 모양은 ProviderStatus(ok·detail·installed·version·logged_in·guide·alternatives)."""
    s = load_settings(request)
    config = next((p for p in s.providers if p.id == provider_id), None)
    if config is None:
        raise ApiError(404, "not_found", f"등록되지 않은 공급자입니다: {provider_id}")
    secret = secret_store.get_secret(secret_store.provider_key(provider_id))
    try:
        status = await llm_router.check_provider(config, secret)
    except ProviderError as e:
        _record_check(request, config, False)
        raise ApiError(502, "provider", str(e)) from e
    _record_check(request, config, status.ok)
    return status


# ---- 모델 고르기 목록(피드백 1.2) ------------------------------------------------------------

@router.get("/providers/{provider_id}/models", response_model=llm_models.ModelList)
async def provider_models(request: Request, provider_id: str, kind: ProviderKind | None = None,
                          refresh: bool = False) -> llm_models.ModelList:
    """모델 선택칸의 선택지. '기본(권장)'(값 비움)은 화면이 맨 위에 붙인다.

    저장된 공급자면 저장된 설정(주소)과 키로, 저장 전이면 kind로 본다(CLI·내장 목록만 — API 키는 같은 id로
    저장된 것이 있으면 쓴다). 설정을 열 때마다 CLI를 띄우지 않게 결과를 캐시한다(refresh=true면 다시 읽음).
    """
    import asyncio
    s = load_settings(request)
    config = next((p for p in s.providers if p.id == provider_id), None)
    if config is not None and kind is not None and config.kind != kind:
        config = None   # 화면에서 종류를 바꾼 중 — 저장된 주소·모델은 새 종류에 맞지 않는다
    if config is None:
        if kind is None:
            raise ApiError(404, "not_found", f"등록되지 않은 공급자입니다: {provider_id}")
        config = ProviderConfig(id=provider_id, kind=kind)
    if config.kind in CLI_KINDS:
        return await asyncio.to_thread(llm_models.cli_models, config.kind, refresh=refresh)
    try:
        secret = secret_store.get_secret(secret_store.provider_key(provider_id))
    except (secret_store.SecretStoreError, ValueError):
        secret = None
    return await llm_models.api_models(config, secret, refresh=refresh)


# ---- 위쪽 막대 AI 상태(앱 시작 때 CLI를 새로 부르지 않는 값만) --------------------------------

CHECKS_FILE = "provider_checks.json"   # 앱 설정 폴더 — 마지막 [연결 시험] 결과(공급자 id → ok·시각·설정 지문)


def _fingerprint(p: ProviderConfig) -> str:
    return "|".join([p.kind, (p.base_url or "").rstrip("/"), p.model or ""])


def _read_checks(request: Request) -> dict:
    try:
        data = json.loads((config_dir(request) / CHECKS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _record_check(request: Request, p: ProviderConfig, ok: bool) -> None:
    data = _read_checks(request)
    data[p.id] = {"ok": bool(ok), "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "fp": _fingerprint(p)}
    path = config_dir(request) / CHECKS_FILE
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass   # 기록을 못 해도 연결 시험 결과는 그대로 돌려준다


class AiStatus(BaseModel):
    """위쪽 막대 상태 칩. ready = 마지막 연결 시험 성공, check = 확인 필요(이유는 detail)."""
    state: Literal["ready", "check"]
    detail: str = ""
    provider_id: str | None = None
    provider_name: str | None = None
    last_check_at: str | None = None
    active_jobs: int = 0


def _active_jobs(request: Request) -> int:
    from app.jobs.api import get_manager
    return get_manager(request).active_count()


@router.get("/ai/status", response_model=AiStatus)
def ai_status(request: Request) -> AiStatus:
    """설정·마지막 연결 시험 기록·진행 중 작업 수만 본다(CLI·서버를 새로 부르지 않는다)."""
    s = load_settings(request)
    active = _active_jobs(request)
    try:
        p = llm_router.resolve(s, None)
    except ProviderError:
        return AiStatus(state="check", detail="사용할 AI가 정해지지 않았습니다.", active_jobs=active)
    base = {"provider_id": p.id, "provider_name": p.name or p.id, "active_jobs": active}
    if p.kind.startswith("api_"):
        try:
            has_key = secret_store.has_secret(secret_store.provider_key(p.id))
        except (secret_store.SecretStoreError, ValueError):
            has_key = False
        if not has_key:
            return AiStatus(state="check", detail="API 키가 저장돼 있지 않습니다.", **base)
        if not p.model:
            return AiStatus(state="check", detail="모델을 고르지 않았습니다.", **base)
    rec = _read_checks(request).get(p.id)
    if not isinstance(rec, dict) or rec.get("fp") != _fingerprint(p):
        return AiStatus(state="check", detail="아직 연결 시험을 하지 않았습니다.", **base)
    at = rec.get("at") if isinstance(rec.get("at"), str) else None
    if not rec.get("ok"):
        return AiStatus(state="check", detail="마지막 연결 시험이 실패했습니다.", last_check_at=at, **base)
    return AiStatus(state="ready", detail="마지막 연결 시험이 성공했습니다.", last_check_at=at, **base)


class KindDefaultsView(BaseModel):
    """행사 종류별 기본 문서 구성(registry.KIND_DEFAULT_MODULES 하나에서 내려 보낸다)."""
    base: list[str]
    kinds: dict[str, list[str]]


@router.get("/modules/kind-defaults", response_model=KindDefaultsView)
def kind_defaults() -> KindDefaultsView:
    from app.modules.registry import BASE_DEFAULT_MODULES, KIND_DEFAULT_MODULES
    return KindDefaultsView(base=list(BASE_DEFAULT_MODULES),
                            kinds={k: list(v) for k, v in KIND_DEFAULT_MODULES.items()})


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
