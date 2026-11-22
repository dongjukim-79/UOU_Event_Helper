"""설정 > 글꼴 API(피드백 1.6) — 글꼴 파일을 앱 설정 폴더 fonts/에 넣고 빼기.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/fonts | 넣은 글꼴 목록 + 학교 서체 준비 여부 + 예전에 지정한 폴더(옛 설정값, 화면에 한 줄) |
| POST | /api/fonts | multipart 'file' 하나 → 저장(.ttf·.otf·.ttc, 매직 바이트 + 표 목록·name 표 확인, 최소·최대 크기, 이름 200바이트) |
| DELETE | /api/fonts/{name} | 하나 빼기 → 204 |
| GET | /api/fonts/{name}/file | 넣은 글꼴 파일 바이트(화면 한글 편집기가 문서 글꼴로 쓴다, 결정 42). 목록에 있는 이름만 |

서버는 브라우저가 보낸 바이트만 받는다(경로를 받아 디스크를 읽지 않는다). 폴더를 놓으면 화면이 글꼴만 골라
한 파일씩 보낸다.
"""
from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from app.api.deps import ApiError, config_dir, load_settings
from app.printing import userfonts as uf

router = APIRouter(prefix="/api/fonts", tags=["fonts"])


class UserFontView(BaseModel):
    name: str                         # 저장한 파일 이름
    size: int
    families: list[str] = Field(default_factory=list)   # 글꼴 파일 안의 이름(한글 이름 포함)
    weight: int = 400
    italic: bool = False
    brand_weight: int | None = None   # 학교 서체(윤고딕)이면 굵기 400·600·700


class UserFontList(BaseModel):
    fonts: list[UserFontView] = Field(default_factory=list)
    brand_ready: bool = False                  # 넣은 글꼴 중에 윤고딕 보통 굵기(YDYGO135)가 있다
    brand_source: Literal["fonts", "legacy", "repo", "none"] = "none"   # 지금 학교 서체를 어디서 쓰나
    legacy_brand_dir: str | None = None        # 예전에 지정한 학교 서체 폴더(설정 brand_font_dir)
    legacy_font_dirs: list[str] = Field(default_factory=list)   # 예전에 지정한 글꼴 폴더(exporter.font_dirs)
    max_bytes: int = uf.MAX_FONT_BYTES
    max_fonts: int = uf.MAX_FONTS


class UserFontSaved(BaseModel):
    name: str
    status: Literal["added", "same", "renamed", "replaced"]
    state: UserFontList


def _view(f: uf.UserFont) -> UserFontView:
    return UserFontView(name=f.name, size=f.size, families=f.meta.families, weight=f.meta.weight,
                        italic=f.meta.italic, brand_weight=f.brand_weight)


def _list(request: Request) -> UserFontList:
    from app.api.brand import DEFAULT_FONT_DIR, font_dir
    cfg = config_dir(request)
    s = load_settings(request)
    fonts = uf.list_fonts(cfg)
    used = font_dir(s, cfg)
    src: Literal["fonts", "legacy", "repo", "none"] = "none"
    if used is not None:
        if used == uf.fonts_dir(cfg):
            src = "fonts"
        elif s.brand_font_dir:
            src = "legacy"
        elif used == DEFAULT_FONT_DIR:
            src = "repo"
    return UserFontList(
        fonts=[_view(f) for f in fonts],
        brand_ready=uf.brand_dir(cfg) is not None,
        brand_source=src,
        legacy_brand_dir=s.brand_font_dir or None,
        legacy_font_dirs=list(s.exporter.font_dirs),
    )


@router.get("", response_model=UserFontList)
def get_fonts(request: Request, response: Response) -> UserFontList:
    response.headers["Cache-Control"] = "no-store"
    return _list(request)


@router.post("", response_model=UserFontSaved)
async def post_font(request: Request) -> UserFontSaved:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > uf.MAX_FONT_BYTES + 64 * 1024:
        raise ApiError(413, "too_large", f"글꼴 파일이 너무 큽니다({uf.MAX_FONT_BYTES // (1024 * 1024)}MB까지).")
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise ApiError(422, "invalid", "글꼴 파일을 올려 주세요.")
    try:
        form = await request.form(max_files=1, max_fields=4)
    except Exception as e:  # noqa: BLE001 — 모양이 틀린 본문
        raise ApiError(422, "invalid", "올린 내용을 읽지 못했습니다. 글꼴 파일을 하나씩 넣어 주세요.") from e
    file = form.get("file")
    if not isinstance(file, UploadFile):
        raise ApiError(422, "invalid", "글꼴 파일을 올려 주세요.")
    data = await file.read(uf.MAX_FONT_BYTES + 1)
    name = file.filename or ""
    cfg = config_dir(request)
    try:
        saved, status = await asyncio.to_thread(uf.save_font, cfg, name, data)
    except uf.FontUploadError as e:
        raise ApiError(413 if "너무 큽니다" in str(e) else 422, "invalid", str(e)) from e
    except OSError as e:
        raise ApiError(500, "io", f"글꼴을 저장하지 못했습니다({e.strerror or e}).") from e
    return UserFontSaved(name=saved, status=status, state=_list(request))  # type: ignore[arg-type]


@router.get("/{name}/file")
def get_font_file(request: Request, name: str) -> Response:
    """넣은 글꼴 파일(목록에 있는 이름만 — 경로를 받지 않는다). 화면 한글 편집기의 글꼴 공급에 쓴다."""
    from fastapi.responses import FileResponse
    for f in uf.list_fonts(config_dir(request)):
        if f.name == name:
            return FileResponse(f.path, media_type="application/octet-stream",
                                headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
    raise ApiError(404, "not_found", "그 글꼴이 없습니다.")


@router.delete("/{name}", status_code=204)
def delete_font(request: Request, name: str) -> Response:
    if not uf.remove_font(config_dir(request), name):
        raise ApiError(404, "not_found", "그 글꼴이 없습니다.")
    return Response(status_code=204)
