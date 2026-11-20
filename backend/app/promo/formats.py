"""홍보물 판형 표(docs/stage4-design.md 2-2 '판형', 2-4, 2-7, 3-2, 6-2 — 자산(S) 갈래).

- 앱 최종 판형 6종은 계약(A)이 `contracts.PROMO_FORMATS`에 두었다. 이 파일은 그 위에
  현수막·배너 판형(치수 프리셋·품목 치수), 설정 덮어쓰기(PromoSettings.min_pt·qr_min·safe_mm),
  X배너 아일렛 금지 구역, 판형 토큰(--page-w·--page-h·--u·--safe·--fs-floor)을 더한다.
- 틀 배정은 `contracts.frame_for`(방향 + 비율) 하나로 한다. 이 파일은 그 값을 그대로 PromoFormat.frame에 싣는다.

값은 모두 **(추정)·설정값**이다(설계 11-1): 현수막 안전 여백 70mm(W1 공정 오차 상한), X배너 30mm,
최소 글자 현수막 120pt·X배너 36pt, QR 최소 한 변 현수막 300mm·X배너 100mm, 아일렛 금지 구역 60×60mm.

판형 갈래(PromoSettings 덮어쓰기 키):
- 'banner'  = 가로 현수막·세로 현수막(시안 PDF 1:10 축척, 질문 17)
- 'xbanner' = X배너·가로등 배너·입간판(시안 PDF 1:1 실치수)
덮어쓰기는 갈래 키 다음에 판형 id 키를 적용한다(판형 id가 더 구체적이라 이긴다).
"""
from __future__ import annotations

import re
from typing import Literal

from app.contracts import (
    BANNER_DRAFT_KINDS,
    BANNER_PRESETS,
    PROMO_FORMATS,
    BannerItem,
    PromoFormat,
    PromoSettings,
    frame_for,
)

MM_PX = 96 / 25.4          # CSS px / mm
PT_MM = 25.4 / 72          # mm / pt

FormatGroup = Literal["app", "banner", "xbanner"]

# 판형 갈래별 기본값(3-2, 2-4, 6-2 — 모두 추정·설정값)
GROUP_DEFAULTS: dict[str, dict[str, float]] = {
    # 가로·세로 현수막: 안전 여백 70mm, 최소 글자 120pt(약 42mm), QR 최소 300mm, 시안 PDF 1:10
    "banner": {"safe": 70.0, "min_pt": 120.0, "qr_min": 300.0, "pdf_scale": 0.1},
    # X배너·가로등 배너·입간판: 안전 여백 30mm, 최소 글자 36pt, QR 최소 100mm, 시안 PDF 1:1
    "xbanner": {"safe": 30.0, "min_pt": 36.0, "qr_min": 100.0, "pdf_scale": 1.0},
}
KIND_GROUP: dict[str, str] = {
    "가로 현수막": "banner", "세로 현수막": "banner",
    "X배너": "xbanner", "가로등 배너": "xbanner", "입간판": "xbanner",
}
# X배너 네 모서리 아일렛 자리(3-2, 모서리마다 60×60mm — 추정, 업계 관행). 다른 품목에는 두지 않는다
EYELET_MM = 60.0
EYELET_KINDS = frozenset({"X배너"})

# 안내 표시판 주제어 최소 글자(3-3, 6-2 — 추정). 표시판은 A4·A3 판형을 그대로 쓴다
SIGNAGE_MAIN_MIN_PT: dict[str, float] = {"a4_p": 60, "a4_l": 60, "a3_p": 85, "a3_l": 85}

_ID_SAFE = re.compile(r"[^A-Za-z0-9_-]")


# ---- 판형 갈래·덮어쓰기 -----------------------------------------------------------------

def group_of(kind: str | None) -> FormatGroup:
    """품목 종류 → 판형 갈래. 종류가 없으면(앱 최종 판형) 'app'."""
    if not kind:
        return "app"
    g = KIND_GROUP.get(kind)
    if g is None:
        raise ValueError(f"시안을 만들지 않는 품목입니다: {kind}")
    return g  # type: ignore[return-value]


def with_overrides(fmt: PromoFormat, settings: PromoSettings | None, group: str | None = None) -> PromoFormat:
    """PromoSettings.min_pt·qr_min·safe_mm 덮어쓰기를 적용한 사본. 갈래 키 → 판형 id 키 순(id가 이긴다)."""
    if settings is None:
        return fmt
    upd: dict[str, float] = {}
    keys = [k for k in (group, fmt.id) if k and k != "app"]
    for field, table in (("min_pt", settings.min_pt), ("qr_min", settings.qr_min), ("safe", settings.safe_mm)):
        for k in keys:
            if k in table:
                v = float(table[k])
                if v <= 0:
                    raise ValueError(f"판형 설정값은 0보다 커야 합니다: {field}[{k}]")
                upd[field] = v
    return fmt.model_copy(update=upd) if upd else fmt


# ---- 현수막·배너 판형 -------------------------------------------------------------------

def _keepout(kind: str, w: float, h: float) -> list[tuple[float, float, float, float]]:
    if kind not in EYELET_KINDS:
        return []
    e = min(EYELET_MM, w / 2, h / 2)
    return [(0.0, 0.0, e, e), (w - e, 0.0, e, e), (0.0, h - e, e, e), (w - e, h - e, e, e)]


def banner_format(kind: str, w_mm: float, h_mm: float, *, id: str | None = None,
                  settings: PromoSettings | None = None) -> PromoFormat:
    """현수막·배너 품목 치수로 판형을 만든다(final=False — 앱은 시안까지, 결정 23)."""
    if kind not in BANNER_DRAFT_KINDS:
        raise ValueError(f"시안을 만들지 않는 품목입니다: {kind}")
    if w_mm <= 0 or h_mm <= 0:
        raise ValueError("판형 크기는 0보다 커야 합니다")
    group = group_of(kind)
    d = GROUP_DEFAULTS[group]
    fid = id or f"bn_{int(round(w_mm))}x{int(round(h_mm))}"
    fmt = PromoFormat(
        id=fid, label=f"{kind} {int(round(w_mm))}×{int(round(h_mm))}mm", w=float(w_mm), h=float(h_mm), unit="mm",
        frame=frame_for(w_mm, h_mm), final=False, safe=d["safe"], keepout=_keepout(kind, w_mm, h_mm),
        min_pt=d["min_pt"], qr_min=d["qr_min"], pdf_scale=d["pdf_scale"],
    )
    return with_overrides(fmt, settings, group)


def item_format_id(item: BannerItem) -> str:
    """품목 판형 id — formats/<id>.<font>.json 파일 이름 조각이라 영문·숫자·_·-만."""
    return "item_" + (_ID_SAFE.sub("_", item.id)[:40] or "x")


def format_for_item(item: BannerItem, settings: PromoSettings | None = None) -> PromoFormat:
    return banner_format(item.kind, item.w_mm, item.h_mm, id=item_format_id(item), settings=settings)


def preset_formats(settings: PromoSettings | None = None) -> dict[str, PromoFormat]:
    """치수 프리셋(3-2) 판형 — 'bn_<w>x<h>'. 같은 치수가 두 종류에 있으면 앞의 것."""
    out: dict[str, PromoFormat] = {}
    for kind, w, h in BANNER_PRESETS:
        f = banner_format(kind, w, h, settings=settings)
        out.setdefault(f.id, f)
    return out


# ---- 조회 ------------------------------------------------------------------------------

def app_format(format_id: str, settings: PromoSettings | None = None) -> PromoFormat:
    """앱 최종 판형 6종(PROMO_FORMATS)에 설정 덮어쓰기를 적용."""
    fmt = PROMO_FORMATS.get(format_id)
    if fmt is None:
        raise KeyError(f"모르는 판형입니다: {format_id}")
    return with_overrides(fmt, settings)


def get_format(format_id: str, settings: PromoSettings | None = None,
               items: list[BannerItem] | None = None) -> PromoFormat:
    """판형 id → PromoFormat. 앱 최종 6종 → 품목('item_…') → 프리셋('bn_…') 순."""
    if format_id in PROMO_FORMATS:
        return app_format(format_id, settings)
    for it in items or ():
        if item_format_id(it) == format_id and it.kind in BANNER_DRAFT_KINDS:
            return format_for_item(it, settings)
    pf = preset_formats(settings)
    if format_id in pf:
        return pf[format_id]
    raise KeyError(f"모르는 판형입니다: {format_id}")


# ---- 크기·토큰 ---------------------------------------------------------------------------

def to_px(value: float, unit: str) -> float:
    return value * MM_PX if unit == "mm" else float(value)


def page_px(fmt: PromoFormat) -> tuple[float, float]:
    """판형의 CSS px 크기(실치수 렌더 뷰포트)."""
    return to_px(fmt.w, fmt.unit), to_px(fmt.h, fmt.unit)


def u_value(fmt: PromoFormat) -> float:
    """--u = 짧은 변의 1%(판형 단위)."""
    return min(fmt.w, fmt.h) / 100.0


def min_font_px(fmt: PromoFormat) -> float:
    """글자 하한(6-2)을 CSS px로. mm 판형의 min_pt는 pt, px 판형은 px."""
    return fmt.min_pt * 96 / 72 if fmt.unit == "mm" else float(fmt.min_pt)


def _num(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s or "0"


def format_vars(fmt: PromoFormat) -> dict[str, str]:
    """2-2 '판형' 토큰 묶음 — 껍데기(엔진)가 :root에 싣는다. --fs-scale은 맞춤 고리 몫이라 넣지 않는다."""
    u = fmt.unit
    floor = f"{_num(fmt.min_pt)}pt" if u == "mm" else f"{_num(fmt.min_pt)}px"
    return {
        "--page-w": f"{_num(fmt.w)}{u}",
        "--page-h": f"{_num(fmt.h)}{u}",
        "--u": f"{_num(u_value(fmt))}{u}",
        "--safe": f"{_num(fmt.safe)}{u}",
        "--fs-floor": floor,
    }


def format_vars_css(fmt: PromoFormat) -> str:
    return ":root{" + ";".join(f"{k}:{v}" for k, v in format_vars(fmt).items()) + "}"


def keepout_px(fmt: PromoFormat) -> list[tuple[float, float, float, float]]:
    """금지 구역을 CSS px로(측정 스크립트 입력)."""
    return [tuple(to_px(v, fmt.unit) for v in k) for k in fmt.keepout]  # type: ignore[misc]


def same_proportion(a: PromoFormat, b: PromoFormat, tol: float = 0.01) -> bool:
    """같은 방향·같은 비율(A4 세로 ↔ A3 세로 등, 2-7) — 대표 시안 CSS를 그대로 쓸 수 있는 짝."""
    if (a.h >= a.w) != (b.h >= b.w):
        return False
    ra = max(a.w, a.h) / min(a.w, a.h)
    rb = max(b.w, b.h) / min(b.w, b.h)
    return abs(ra - rb) / ra <= tol


def orientation_of(fmt: PromoFormat) -> Literal["horizontal", "vertical"]:
    """시그니처 형(2-3): 세로로 긴 판(tall)만 세로형, 나머지(포스터 하단·가로 판)는 가로형."""
    return "vertical" if fmt.frame == "tall" else "horizontal"
