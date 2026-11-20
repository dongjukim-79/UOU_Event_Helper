"""시그니처(로고) 고르기(docs/stage4-design.md 2-3, 질문 12·13, 6-4 — 자산(S) 갈래).

파일: `Claude_Design_MD_UOU/UOU_CI/svg/` 기본 18개(흰색판 4개 포함)와 응용형 343개(`applied/index.json`).

고르는 순서(질문 12 확정 (a)):
1. `organizer.department`와 응용형 `items[].name`을 정규화(공백·가운뎃점 제거)해 **완전 일치**로만 찾는다.
   부분 일치는 후보 목록으로만 돌려주고 자동으로 고르지 않는다(잘못된 부서 로고 인쇄는 되돌릴 수 없다).
2. 같은 이름이 두 구역에 있으면 개편 후(지금은 `의과대학` 하나).
3. 개편 후에 없으면 개편 전(행정부서는 개편 전에만 있다).
4. 그래도 없으면 학교 기본 `uou-signature-uou-horizontal/vertical` + '로고' 주의.
고른 값(PromoSignature)은 inputs.json에 적는다 — 저장하는 것은 가로형 파일이고, 세로로 긴 판(tall)에서는
`logo_for`가 같은 부서·같은 구역의 세로형 짝을 찾는다(한 판 안에서는 한 형만).

짙은 바탕(질문 13 확정 (a)): 흰색판이 있는 학교 기본(uou 가로·세로)은 공식 흰색판(`white="official"`),
흰색판이 없는 것(기린형·응용형)은 **흰 바탕 상자 위 원색**(`white="box"`). fill을 바꾸는 재채색은 하지 않는다.
`*-address`(서식 머리용, 자리표시 전화번호) 응용형은 쓰지 않는다.

AI에는 보내지 않는다. 껍데기가 `<img src="assets/logo/<asset_id>.svg">`로 끼우고 렌더 엔진이 `page.route`로
`asset_path(asset_id)`의 파일을 공급한다(4-1). asset_id는 허용 목록 파일의 해시라 경로 조각이 밖으로 나가지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from app.contracts import PromoSignature

CI_ROOT = Path(__file__).resolve().parents[3] / "Claude_Design_MD_UOU" / "UOU_CI"
INDEX_REL = "svg/applied/index.json"

Orientation = Literal["horizontal", "vertical"]

# 학교 기본 시그니처(흰색판이 있는 것). 'file'은 CI_ROOT 기준 상대 경로
BASE_FILES: dict[Orientation, str] = {
    "horizontal": "svg/uou-signature-uou-horizontal.svg",
    "vertical": "svg/uou-signature-uou-vertical.svg",
}
BASE_WHITE: dict[str, str] = {
    "svg/uou-signature-uou-horizontal.svg": "svg/uou-signature-uou-horizontal-white.svg",
    "svg/uou-signature-uou-vertical.svg": "svg/uou-signature-uou-vertical-white.svg",
}
# 사용자가 고를 수 있는 기본 시그니처(흰색판이 없는 기린형 포함). 형 짝: 가로 ↔ 세로
BASE_PAIRS: dict[str, dict[Orientation, str]] = {
    "uou": {"horizontal": "svg/uou-signature-uou-horizontal.svg", "vertical": "svg/uou-signature-uou-vertical.svg"},
    "kirin": {"horizontal": "svg/uou-signature-kirin-horizontal.svg", "vertical": "svg/uou-signature-kirin-vertical.svg"},
    "kirin-ko": {"horizontal": "svg/uou-signature-kirin-horizontal-ko.svg",
                 "vertical": "svg/uou-signature-kirin-vertical-ko.svg"},
}
# 응용형 종류별 형. 세로는 기린 세로형을 먼저, 없으면 UOU 세로형(가로형과 같은 기린 계열을 이어 쓰려고)
APPLIED_TYPES: dict[Orientation, tuple[str, ...]] = {
    "horizontal": ("kirin-horizontal",),
    "vertical": ("kirin-vertical", "uou-vertical"),
}
EXCLUDED_TYPES = frozenset({"kirin-horizontal-address", "uou-horizontal-address"})
SECTION_ORDER = ("개편 후", "개편 전")

# 정규화에서 지우는 글자: 공백류, 가운뎃점류(· ㆍ ‧ • ・ ･), 마침표 아닌 구분점
_DROP = set("\u00b7\u318d\u119e\u2027\u2022\u30fb\uff65\u2219\u22c5")


def normalize(name: str | None) -> str:
    """이름 정규화(2-3 1번): 가운뎃점 제거 → NFKC → 다시 가운뎃점·공백 제거, 영문 소문자.

    NFKC는 'ㆍ'(U+318D)를 'ᆞ'(U+119E)로 바꾸므로 앞뒤로 두 번 지운다."""
    s = "".join(ch for ch in (name or "") if ch not in _DROP)
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if ch not in _DROP and not ch.isspace()).casefold()


@dataclass(frozen=True)
class AppliedEntry:
    type: str
    section: str          # '개편 후' | '개편 전'
    name: str
    file: str             # CI_ROOT 기준 상대 경로(svg/applied/…)
    width_pt: float
    height_pt: float

    @property
    def key(self) -> str:
        return normalize(self.name)


@lru_cache(maxsize=4)
def load_index(ci_root: Path = CI_ROOT) -> tuple[AppliedEntry, ...]:
    """응용형 목록(address형 제외). 파일이 없으면 빈 목록 — 학교 기본으로 대신한다."""
    p = ci_root / INDEX_REL
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    out = []
    for it in data.get("items", []):
        t = it.get("type", "")
        if t in EXCLUDED_TYPES or it.get("section") not in SECTION_ORDER:
            continue
        out.append(AppliedEntry(type=t, section=it["section"], name=it.get("name", ""),
                                file="svg/applied/" + it["file"],
                                width_pt=float(it.get("width_pt") or 0), height_pt=float(it.get("height_pt") or 0)))
    return tuple(out)


@dataclass
class SignatureChoice:
    """자동 고르기 결과. signature는 inputs.json에 적을 값(가로형 파일)."""
    signature: PromoSignature
    candidates: list[PromoSignature]   # 부분 일치 후보(자동으로 고르지 않음)
    warning: str | None = None         # 학교 기본으로 대신했을 때 '로고' 주의 문구


def _sig(e: AppliedEntry, matched: Literal["exact", "user", "fallback"]) -> PromoSignature:
    return PromoSignature(file=e.file, section=e.section, matched=matched)  # type: ignore[arg-type]


def base_signature(orientation: Orientation = "horizontal") -> PromoSignature:
    return PromoSignature(file=BASE_FILES[orientation], section="기본", matched="fallback")


def _find(entries: tuple[AppliedEntry, ...], key: str, types: tuple[str, ...]) -> AppliedEntry | None:
    """정규화 완전 일치 — 개편 후 → 개편 전, 같은 구역 안에서는 types 순서."""
    for section in SECTION_ORDER:
        for t in types:
            for e in entries:
                if e.type == t and e.section == section and e.key == key:
                    return e
    return None


def candidates(department: str, *, ci_root: Path = CI_ROOT, limit: int = 20) -> list[PromoSignature]:
    """부분 일치 후보(가로형, 개편 후 먼저). 두 글자 미만이면 후보를 내지 않는다."""
    key = normalize(department)
    if len(key) < 2:
        return []
    out: list[PromoSignature] = []
    for section in SECTION_ORDER:
        for e in load_index(ci_root):
            if e.type != "kirin-horizontal" or e.section != section or e.key == key:
                continue
            if key in e.key or e.key in key:
                out.append(_sig(e, "user"))
    return out[:limit]


def choose(department: str | None, *, ci_root: Path = CI_ROOT) -> SignatureChoice:
    """부서 이름 → 시그니처(질문 12 (a)). 완전 일치가 없으면 학교 기본 + 주의, 부분 일치는 후보만."""
    key = normalize(department)
    entries = load_index(ci_root)
    if key:
        hit = _find(entries, key, APPLIED_TYPES["horizontal"])
        if hit is not None:
            return SignatureChoice(signature=_sig(hit, "exact"), candidates=candidates(department or "", ci_root=ci_root))
    cands = candidates(department or "", ci_root=ci_root) if key else []
    why = "주관 부서가 비어 있어" if not key else "주관 부서 이름과 같은 부서 시그니처가 없어"
    return SignatureChoice(signature=base_signature("horizontal"), candidates=cands,
                           warning=f"{why} 학교 기본 시그니처를 씁니다. 부서 시그니처가 있으면 직접 고르세요.")


def effective(sig: PromoSignature | None, department: str | None) -> PromoSignature:
    """저장된 시그니처 → 지금 쓸 시그니처. 사용자가 고른 것(matched='user')만 그대로 쓰고, 자동으로 고른 것
    (exact·fallback)은 지금 주관 부서로 다시 고른다 — 부서가 빈 채 고른 학교 기본·옛 부서 시그니처가 inputs.json에
    박혀 부서를 채우거나 바꿔도 그대로 인쇄됐다(검토 2026-11-17)."""
    if sig is not None and sig.matched == "user":
        return sig
    now = choose(department).signature
    if sig is not None and sig.file == now.file and sig.matched == now.matched:
        return sig
    return now


# ---- 허용 목록·사용자 지정 -----------------------------------------------------------------

def _entry_by_file(file: str, ci_root: Path = CI_ROOT) -> AppliedEntry | None:
    for e in load_index(ci_root):
        if e.file == file:
            return e
    return None


def _base_pair_of(file: str) -> tuple[str, Orientation] | None:
    for name, pair in BASE_PAIRS.items():
        for o, f in pair.items():
            if f == file:
                return name, o
    return None


def is_allowed(file: str, ci_root: Path = CI_ROOT) -> bool:
    """inputs.json에 적을 수 있는 시그니처 파일인가(응용형 목록 또는 기본 시그니처). address형·흰색판은 아님."""
    return _base_pair_of(file) is not None or _entry_by_file(file, ci_root) is not None


def user_signature(file: str, *, ci_root: Path = CI_ROOT) -> PromoSignature:
    """사용자가 후보에서 고른 파일 → PromoSignature(matched='user'). 허용 목록 밖이면 ValueError."""
    e = _entry_by_file(file, ci_root)
    if e is not None:
        return _sig(e, "user")
    if _base_pair_of(file) is not None:
        return PromoSignature(file=file, section="기본", matched="user")
    raise ValueError("고를 수 없는 시그니처 파일입니다.")


# ---- 판형·바탕에 맞는 파일 ------------------------------------------------------------------

@dataclass(frozen=True)
class LogoAsset:
    """한 판에 그릴 로고 파일. file은 CI_ROOT 기준 상대 경로."""
    file: str
    orientation: Orientation
    white: Literal["none", "official", "box"]
    section: str
    warning: str | None = None            # 형 짝이 없어 학교 기본으로 대신함 등('로고' 주의)

    @property
    def asset_id(self) -> str:
        return asset_id(self.file)

    @property
    def src(self) -> str:
        return f"assets/logo/{self.asset_id}.svg"

    def img_html(self) -> str:
        """`data-slot="logo"` 안에 넣을 <img>. 크기는 틀 CSS가 높이 하나로만 정한다(비율 유지)."""
        return (f'<img class="logo" src="{self.src}" alt="울산대학교 시그니처" '
                f'data-orientation="{self.orientation}" data-white="{self.white}">')


def asset_id(file: str) -> str:
    return hashlib.sha256(file.encode("utf-8")).hexdigest()[:16]


def _all_files(ci_root: Path = CI_ROOT) -> list[str]:
    files = [f for pair in BASE_PAIRS.values() for f in pair.values()]
    files += list(BASE_WHITE.values())
    files += [e.file for e in load_index(ci_root)]
    return files


@lru_cache(maxsize=4)
def _asset_map(ci_root: Path = CI_ROOT) -> dict[str, str]:
    return {asset_id(f): f for f in _all_files(ci_root)}


def asset_path(name: str, *, ci_root: Path = CI_ROOT) -> Path | None:
    """`assets/logo/<id>.svg`의 '<id>.svg' 또는 '<id>' → 실제 파일. 허용 목록 밖·없는 파일은 None."""
    aid = name[:-4] if name.endswith(".svg") else name
    rel = _asset_map(ci_root).get(aid)
    if rel is None:
        return None
    p = ci_root / rel
    return p if p.is_file() else None


def logo_for(sig: PromoSignature | None, orientation: Orientation, *, dark: bool = False,
             ci_root: Path = CI_ROOT) -> LogoAsset:
    """저장된 시그니처 → 이 판형(가로·세로)·바탕에 그릴 파일(2-3 '형은 판형이 정한다', 질문 13).

    - 응용형: 같은 이름·같은 구역의 목표 형(가로: 기린 가로 / 세로: 기린 세로 → UOU 세로).
      짝이 없으면(개편 전 '공학교육혁신센터' 세로형 없음) 학교 기본 + 주의.
    - 기본: 같은 묶음의 목표 형. uou는 짙은 바탕에서 공식 흰색판, 그 밖(기린형)은 흰 바탕 상자.
    - 응용형은 흰색판이 없으므로 짙은 바탕이면 늘 white='box'(재채색 금지).
    """
    warning: str | None = None
    file: str | None = None
    section = "기본"
    if sig is not None:
        e = _entry_by_file(sig.file, ci_root)
        if e is not None:
            section = e.section
            if e.type in APPLIED_TYPES[orientation]:
                file = e.file
            else:
                for t in APPLIED_TYPES[orientation]:
                    twin = next((x for x in load_index(ci_root)
                                 if x.type == t and x.section == e.section and x.key == e.key), None)
                    if twin is not None:
                        file = twin.file
                        break
            if file is None:
                section = "기본"
                warning = "이 판형에 맞는 부서 시그니처 형이 없어 학교 기본 시그니처를 씁니다."
        else:
            bp = _base_pair_of(sig.file)
            if bp is not None:
                file = BASE_PAIRS[bp[0]][orientation]
            else:
                warning = "저장된 시그니처 파일을 찾지 못해 학교 기본 시그니처를 씁니다."
    if file is None:
        file = BASE_FILES[orientation]
    if warning is None and (sig is None or sig.matched == "fallback"):
        warning = "부서 시그니처를 찾지 못해 학교 기본 시그니처를 씁니다."
    if not dark:
        return LogoAsset(file=file, orientation=orientation, white="none", section=section, warning=warning)
    if file in BASE_WHITE:
        return LogoAsset(file=BASE_WHITE[file], orientation=orientation, white="official", section=section,
                         warning=warning)
    return LogoAsset(file=file, orientation=orientation, white="box", section=section, warning=warning)


def describe(sig: PromoSignature, ci_root: Path = CI_ROOT) -> str:
    """화면·지시서용 이름(어떤 부서형인지). 지시서 '시그니처' 칸(3-2-1)."""
    e = _entry_by_file(sig.file, ci_root)
    if e is not None:
        return f"{e.name}({e.section}, {Path(e.file).name})"
    return f"학교 기본({Path(sig.file).name})"
