"""인쇄 글꼴 고르기(docs/stage3-design.md 3-1 '글꼴', 5장, 질문 14 / docs/stage4-design.md 1-1 '글꼴', 질문 10·11).

순서: 학교 서체(윤고딕, 설정 brand_font_dir 또는 저장소 기본 폴더 — 2단계 api/brand.py와 같은 폴더·검증)
→ Pretendard(앱 동봉 TTF → 설정 exporter.font_dirs → 사용자·시스템 글꼴 폴더) → 맑은 고딕(윈도우 시스템 글꼴).
셋 다 없으면 FontNotFound. 대체 글꼴 이름만으로 조용히 인쇄하지 않는다(글자 맞춤 결과가 PC마다 달라지므로).

Pretendard는 공식 v1.3.9 릴리스의 `alternative/*.ttf` 400·600·700 원본과 LICENSE를 그대로
`app/assets/fonts/pretendard/`에 넣었다(OFL-1.1, 4단계 질문 11). 고치거나 서브셋하지 않는다.
TTF를 먼저 찾는 까닭: OTF는 Chrome PDF에 Type 3로 들어가고, TTF는 CID TrueType으로 들어간다
(render-probe.md 4-1, 2026-11-17 실측 — pdffonts 'CID TrueType' 3종).

굵기: 400·600·700. 윤고딕 400=YDYGO135, 600=YDYGO155, 700=YDYGO165(DESIGN-UOU.md). 600 파일이 없으면
선언하지 않는다(브라우저 글꼴 맞춤 규칙상 600 요청은 700 파일로 그려진다).

HTML에서는 고정 가족 이름 `UEH Brand`로 @font-face를 선언한다. 3단계의 `UEH Print`는 별칭으로 같은 파일을
함께 선언한다(기본값). PC에 같은 이름의 설치 글꼴이 있어도 파일 로드가 실패하면 html_to_pdf가 오류로 끝낸다.

앱 밖으로 나가는 파일의 글꼴(4단계 질문 10 확정 (b)): `resolve_vendor`가 Settings.promo.vendor_font를 본다.
"brand"(기본)는 `resolve` 기본 순서(윤고딕 → 동봉 Pretendard …), "pretendard"는 `resolve(include_brand=False)`.
"""
from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.contracts import Settings

FAMILY = "UEH Brand"                  # 4단계부터 하나로 통일한 가족 이름(홍보물 --font)
LEGACY_FAMILY = "UEH Print"           # 3단계 인쇄물 이름 — 별칭으로 계속 선언한다
FAMILIES = (FAMILY, LEGACY_FAMILY)

# 앱 동봉 Pretendard(원본 그대로, OFL-1.1). 시험은 bundled_dir를 바꿔 '동봉 없음'도 확인한다.
BUNDLED_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "pretendard"
LICENSE_NAME = "LICENSE"

FontKind = Literal["brand", "pretendard", "malgun"]
FontSource = Literal["brand", "bundled", "user", "system"]

# (파일 이름 후보들, 굵기). 앞 후보를 먼저 찾는다.
_BRAND = [(("YDYGO135.ttf",), 400), (("YDYGO155.ttf",), 600), (("YDYGO165.ttf",), 700)]
_PRETENDARD = [
    # TTF 먼저(OTF는 PDF에 Type 3 — 위 머리말). OTF는 TTF가 없는 PC의 마지막 대안.
    (("Pretendard-Regular.ttf", "Pretendard-Regular.otf"), 400),
    (("Pretendard-SemiBold.ttf", "Pretendard-SemiBold.otf"), 600),
    (("Pretendard-Bold.ttf", "Pretendard-Bold.otf", "Pretendard-ExtraBold.otf"), 700),
]
_MALGUN = [(("malgun.ttf", "Malgun Gothic.ttf"), 400), (("malgunbd.ttf", "Malgun Gothic Bold.ttf"), 700)]

FONT_MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"true")


class FontNotFound(RuntimeError):
    """인쇄에 쓸 글꼴 파일이 없다. 메시지는 화면에 그대로 보여 줄 한국어."""


@dataclass
class FontChoice:
    label: str                                       # '학교 서체(윤고딕)' | 'Pretendard' | '맑은 고딕'
    faces: list[tuple[Path, int]] = field(default_factory=list)   # (파일, 굵기)
    sha256: str = ""                                 # 모든 파일 바이트의 해시(굵기 순) — 글꼴 고정·'글꼴 다름'
    kind: FontKind = "brand"
    source: FontSource = "brand"                     # 어디서 찾았나(동봉·설정 폴더·시스템)
    license: Path | None = None                      # 묶음 zip에 함께 넣을 라이선스 전문(Pretendard, OFL 2항)

    def served_name(self, path: Path, weight: int) -> str:
        """route·zip 안에서 쓰는 파일 이름(예: brand-400.ttf). 원래 이름(PC마다 다름)을 드러내지 않는다."""
        return f"{self.kind}-{weight}{path.suffix.lower()}"

    def files(self) -> dict[str, Path]:
        """공급 이름 → 실제 파일(굵기 순). 4단계 렌더 route·HTML 묶음 `fonts/`가 쓴다."""
        return {self.served_name(p, w): p for p, w in sorted(self.faces, key=lambda f: f[1])}

    def css(self, url_for: Callable[[Path, int], str] | None = None, *,
            families: tuple[str, ...] = FAMILIES) -> str:
        """@font-face 선언. 기본은 파일을 file:// URI로 가리킨다(임시 HTML 파일을 goto로 열 때만 로드된다).

        url_for: (파일, 굵기) → 주소. 4단계 렌더는 가짜 상대 주소(`fonts/brand-400.ttf`)를 넣고 route로 공급한다.
        families: 선언할 가족 이름들. 기본은 `UEH Brand`와 별칭 `UEH Print`.
        """
        out = []
        for path, weight in self.faces:
            fmt = "opentype" if path.suffix.lower() == ".otf" else "truetype"
            url = url_for(path, weight) if url_for else path.resolve().as_uri()
            for fam in families:
                out.append(f"@font-face{{font-family:'{fam}';src:url('{url}') format('{fmt}');"
                           f"font-weight:{weight};font-style:normal;font-display:block}}")
        return "".join(out)

    @property
    def weights(self) -> list[int]:
        return sorted(w for _, w in self.faces)

    @property
    def stack(self) -> str:
        """font-family 값. 없는 글자(한자 등)만 시스템 글꼴로 떨어진다."""
        return f"'{FAMILY}',sans-serif"


def _is_font(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("rb") as f:
            return f.read(4) in FONT_MAGIC
    except OSError:
        return False


def _find(dirs: list[Path], names: tuple[str, ...]) -> Path | None:
    for d in dirs:
        for n in names:
            p = d / n
            if _is_font(p):
                return p
    return None


def _system_dirs() -> list[Path]:
    home = Path.home()
    cands: list[Path] = []
    if sys.platform == "darwin":
        cands += [home / "Library" / "Fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts")]
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            cands.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
        cands.append(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts")
    else:
        cands += [home / ".local" / "share" / "fonts", home / ".fonts", Path("/usr/share/fonts"),
                  Path("/usr/local/share/fonts")]
    return cands


def bundled_dir() -> Path | None:
    """앱 동봉 Pretendard 폴더(없으면 None — 저장소에서 지웠거나 패키지에 빠진 경우)."""
    try:
        return BUNDLED_DIR if BUNDLED_DIR.is_dir() else None
    except OSError:
        return None


def bundled_license() -> Path | None:
    d = bundled_dir()
    if d is None:
        return None
    p = d / LICENSE_NAME
    try:
        return p if p.is_file() and not p.is_symlink() else None
    except OSError:
        return None


def _expand(dirs: list[Path]) -> list[Path]:
    """폴더와 바로 아래 하위 폴더(리눅스 /usr/share/fonts/opentype/pretendard 같은 곳)."""
    out: list[Path] = []
    for d in dirs:
        try:
            if not d.is_dir():
                continue
        except OSError:
            continue
        out.append(d)
        try:
            for sub in sorted(d.iterdir()):
                if sub.is_dir() and not sub.is_symlink():
                    out.append(sub)
                    try:
                        out += [s for s in sorted(sub.iterdir()) if s.is_dir() and not s.is_symlink()]
                    except OSError:
                        pass
        except OSError:
            pass
    return out


def _pick(label: str, dirs: list[Path], spec, *, kind: FontKind, source: FontSource) -> FontChoice | None:
    faces: list[tuple[Path, int]] = []
    for names, weight in spec:
        p = _find(dirs, names)
        if p is None:
            if weight == 400:
                return None        # 보통 굵기가 없으면 이 글꼴은 쓰지 않는다
            continue               # 600·700만 없으면 있는 굵기로(브라우저 글꼴 맞춤·합성 굵게)
        faces.append((p, weight))
    if not faces:
        return None
    lic = bundled_license() if kind == "pretendard" else None
    return FontChoice(label=label, faces=faces, sha256=_files_sha(faces), kind=kind, source=source, license=lic)


_SHA_CACHE: dict[tuple[str, int, int], str] = {}


def _file_sha(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, int(st.st_mtime))
    got = _SHA_CACHE.get(key)
    if got is None:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        got = _SHA_CACHE[key] = h.hexdigest()
    return got


def _files_sha(faces: list[tuple[Path, int]]) -> str:
    h = hashlib.sha256()
    for path, weight in sorted(faces, key=lambda f: f[1]):
        h.update(f"{weight}:{_file_sha(path)}\n".encode())
    return h.hexdigest()


def brand_dir(settings: Settings) -> Path | None:
    """학교 서체 폴더(2단계 api/brand.py와 같은 규칙: 예전 설정값이 있으면 그것만, 없으면 설정 > 글꼴에서 넣은
    글꼴 폴더에 윤고딕이 있을 때 그 폴더, 그다음 저장소 기본 폴더)."""
    from app.api.brand import font_dir
    return font_dir(settings)


def resolve(settings: Settings, *, include_brand: bool = True) -> FontChoice:
    """인쇄 글꼴. 없으면 FontNotFound."""
    if include_brand:
        d = brand_dir(settings)
        if d is not None:
            got = _pick("학교 서체(윤고딕)", [d], _BRAND, kind="brand", source="brand")
            if got is not None:
                return got
    b = bundled_dir()
    if b is not None:
        got = _pick("Pretendard", [b], _PRETENDARD, kind="pretendard", source="bundled")
        if got is not None:
            return got
    user_dirs = []
    from app.printing import userfonts
    up = userfonts.fonts_dir()
    if up is not None:
        user_dirs.append(up)       # 설정 > 글꼴에서 넣은 글꼴(<설정 폴더>/fonts, 피드백 1.6)
    for raw in settings.exporter.font_dirs:   # 예전에 경로로 지정한 글꼴 폴더(옛 값 호환)
        try:
            user_dirs.append(Path(raw).expanduser())
        except (RuntimeError, ValueError):
            continue
    for source, dirs in (("user", _expand(user_dirs)), ("system", _expand(_system_dirs()))):
        got = _pick("Pretendard", dirs, _PRETENDARD, kind="pretendard", source=source)
        if got is not None:
            return got
    got = _pick("맑은 고딕", _expand(user_dirs + _system_dirs()), _MALGUN, kind="malgun", source="system")
    if got is not None:
        return got
    raise FontNotFound(
        "인쇄에 쓸 글꼴 파일을 찾지 못했습니다. 설정 > 고급 설정 > 글꼴에 학교 서체(윤고딕)나 Pretendard 글꼴 파일을"
        " 끌어다 놓으세요.")


def resolve_vendor(settings: Settings) -> FontChoice:
    """앱 밖으로 나가는 파일(업체 시안·지시서·슬라이드·배포 PNG·HTML 묶음)의 글꼴(4단계 질문 10 확정 (b)).

    vendor_font="brand"(기본)면 `resolve` 기본 순서와 같고, "pretendard"면 `resolve(include_brand=False)`.
    """
    return resolve(settings, include_brand=settings.promo.vendor_font != "pretendard")
