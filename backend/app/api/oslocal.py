"""운영체제 창 API: 폴더 선택 창 띄우기, 폴더를 파일 탐색기(Finder)로 열기.

인증·Host·CSRF는 main.py의 _guard가 모든 /api에 그대로 건다(MCP 토큰은 허용 목록에 없어 403).
창은 사용자가 고를 때까지 기다리므로 asyncio.to_thread로 돌린다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app import oslocal
from app import settings as settings_mod
from app.api.deps import ApiError, config_dir, events_root, load_settings

router = APIRouter(prefix="/api/system", tags=["system"])


class PickFolderBody(BaseModel):
    purpose: Literal["events_root", "font", "retro_share", "other"] = "other"
    initial: str | None = Field(default=None, max_length=4096)


class PickFolderResult(BaseModel):
    path: str | None
    cancelled: bool
    error: str | None = None


class OpenFolderBody(BaseModel):
    event_id: str | None = Field(default=None, max_length=200)
    path: str | None = Field(default=None, max_length=4096)
    # 행사 루트 바로 아래 폴더 이름(읽지 못한 행사 폴더 — 목록은 이름만 준다). 경로 구분자·'..'는 받지 않는다.
    folder: str | None = Field(default=None, max_length=255)


class OpenFolderResult(BaseModel):
    ok: bool
    error: str | None = None


def _allowed_roots(request: Request) -> list[Path]:
    roots = [config_dir(request)]
    try:
        s = settings_mod.load(config_dir(request))
    except settings_mod.SettingsError:
        return roots
    if s.events_root:
        roots.append(Path(s.events_root))
    return roots


@router.post("/pick-folder", response_model=PickFolderResult)
async def pick_folder(body: PickFolderBody) -> PickFolderResult:
    r = await asyncio.to_thread(oslocal.pick_folder, body.purpose, body.initial)
    return PickFolderResult(path=r.path, cancelled=r.cancelled, error=r.error)


@router.post("/open-folder", response_model=OpenFolderResult)
async def open_folder(request: Request, body: OpenFolderBody) -> OpenFolderResult:
    given = [x for x in (body.event_id, body.path, body.folder) if x]
    if len(given) != 1:
        raise ApiError(422, "invalid", "열 행사나 폴더 하나를 알려 주세요.")
    if body.event_id:
        from app.api.events import _store   # 행사 저장소 캐시를 같이 쓴다
        store, _ = _store(request)
        target: str | Path = store.folder(body.event_id)
    elif body.folder:
        name = body.folder
        if name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
            raise ApiError(422, "invalid", "폴더 이름이 올바르지 않습니다.")
        target = events_root(load_settings(request)) / name
    else:
        target = body.path or ""
    r = await asyncio.to_thread(oslocal.open_folder, target, _allowed_roots(request))
    return OpenFolderResult(ok=r.ok, error=r.error)
