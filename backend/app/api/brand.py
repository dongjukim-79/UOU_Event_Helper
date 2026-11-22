"""학교 서체(윤고딕) 제공 API.

윤고딕은 상용 서체라 저장소에 넣지 않는다. 각자 PC에 있는 서체 폴더(예전 설정 brand_font_dir → 설정 > 글꼴에서
넣은 <설정 폴더>/fonts → 저장소의 Claude_Design_MD_UOU/UOU_CI_font)에서 정해 둔 세 파일만 내준다.
폴더나 파일이 없으면 빈 CSS를 돌려줘 화면이 대체 서체(Pretendard 등)로 그려지게 한다.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from app.api.deps import ApiError, config_dir, load_settings
from app.contracts import Settings

router = APIRouter(prefix="/api/brand", tags=["brand"])

# 저장소 기준 기본 위치 (backend/app/api/brand.py → 저장소 루트)
DEFAULT_FONT_DIR = Path(__file__).resolve().parents[3] / "Claude_Design_MD_UOU" / "UOU_CI_font"

FAMILY = "YoonGothic"
# DESIGN-UOU.md 'Typography Rules' 의 굵기 대응: 400→135, 600→155, 700→165
FONT_FILES: dict[str, int] = {
    "YDYGO135.ttf": 400,
    "YDYGO155.ttf": 600,
    "YDYGO165.ttf": 700,
}
FONT_CACHE = "private, max-age=86400"


# TrueType(0x00010000)·OpenType CFF('OTTO') 파일의 첫 4바이트
FONT_MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"true")


def font_dir(s: Settings, cfg: Path | None = None) -> Path | None:
    """쓸 서체 폴더. 예전 설정값(brand_font_dir)이 있으면 그것을 먼저 보고(옛 값 호환 — 그 폴더에 윤고딕이 없고
    설정 > 글꼴에 넣었으면 넣은 것), 없으면 설정 > 글꼴에서 넣은
    글꼴 폴더(<설정 폴더>/fonts, 윤고딕 보통 굵기가 있을 때 — printing/userfonts.py), 그다음 저장소 기본 폴더를 본다.

    settings.json에 쓸 수 없는 값('~없는사용자/…', NUL 문자 등)이 들어 있어도
    500을 내지 않고 None을 돌려줘 화면이 대체 서체로 그려지게 한다.
    """
    try:
        from app.printing import userfonts
        uploaded = userfonts.brand_dir(cfg)
        if s.brand_font_dir:
            d = Path(s.brand_font_dir).expanduser()
            # 예전 폴더에 윤고딕 보통 굵기가 없는데 설정 > 글꼴에 학교 서체를 넣었으면 넣은 것을 쓴다
            # (예전 폴더를 비웠거나 옮긴 뒤 새로 넣은 경우 — 넣었는데 안 쓰이는 일이 없게)
            if uploaded is not None and _safe_font_path(d, "YDYGO135.ttf") is None:
                return uploaded
        else:
            d = uploaded or DEFAULT_FONT_DIR
        return d if d.is_dir() else None
    except (RuntimeError, ValueError, OSError):
        return None


def _safe_font_path(d: Path, name: str) -> Path | None:
    """서체 폴더 안의 진짜 서체 파일일 때만 경로를 돌려준다.

    - 심볼릭 링크는 받지 않는다(링크를 따라 폴더 밖 파일이 나가는 것을 막는다).
    - 실제 위치가 서체 폴더 바로 아래가 아니면 받지 않는다.
    - 첫 4바이트가 TTF/OTF 표시가 아니면 받지 않는다.
    """
    path = d / name
    try:
        if path.is_symlink() or not path.is_file():
            return None
        resolved = path.resolve(strict=True)
        if resolved.parent != d.resolve(strict=True):
            return None
        with resolved.open("rb") as f:
            head = f.read(4)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved if head in FONT_MAGIC else None


def _available(s: Settings, cfg: Path | None = None) -> list[tuple[str, int]]:
    d = font_dir(s, cfg)
    if d is None:
        return []
    return [(name, weight) for name, weight in FONT_FILES.items() if _safe_font_path(d, name) is not None]


@router.get("/fonts.css")
def fonts_css(request: Request) -> Response:
    rules = []
    for name, weight in _available(load_settings(request), config_dir(request)):
        rules.append(
            "@font-face {\n"
            f'  font-family: "{FAMILY}";\n'
            "  font-style: normal;\n"
            f"  font-weight: {weight};\n"
            "  font-display: swap;\n"
            f'  src: url("/api/brand/fonts/{name}") format("truetype");\n'
            "}\n"
        )
    # 설정을 바꾸면 바로 반영되게 CSS 자체는 매번 확인한다.
    return Response("".join(rules), media_type="text/css; charset=utf-8",
                    headers={"Cache-Control": "no-cache"})


@router.get("/fonts/{name}")
def font_file(request: Request, name: str) -> Response:
    # 허용 목록의 이름과 정확히 같을 때만 — 이름에 섞인 경로 조작(../, 절대 경로, 다른 파일)은 여기서 걸린다.
    if name not in FONT_FILES:
        raise ApiError(404, "not_found", "제공하지 않는 서체 파일입니다")
    d = font_dir(load_settings(request), config_dir(request))
    if d is None:
        raise ApiError(404, "not_found", "학교 서체 폴더를 찾을 수 없습니다")
    # 이름이 맞아도 그 자리가 심볼릭 링크·폴더 밖 파일·서체가 아닌 파일이면 내주지 않는다.
    path = _safe_font_path(d, name)
    if path is None:
        raise ApiError(404, "not_found", f"서체 파일이 없습니다: {name}")
    return FileResponse(path, media_type="font/ttf", headers={"Cache-Control": FONT_CACHE})
