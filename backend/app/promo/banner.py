"""현수막·배너 — 품목표·설치 방식·품목 상태·업체 시안 확인·품목별 시안 출력(docs/stage4-design.md 3-2·3-2-1·6-6,
질문 9·16·17·19·21·28 — 현수막(B) 갈래).

품목(BannerItem)은 `outputs/banner/inputs.json`(BannerInputs)에 있다. 이 파일은 그 위에서 다음을 한다.

- **품목표 저장 규칙**: 품목 id 검사, 상태·업체 시안 확인(vendor_checks)은 디스크 값을 지킨다(상태 API로만 바뀜).
  상태·확인 칸은 시안 내용이 아니므로 '@inputs' 바뀜 해시에서 뺀다(`hash_view`).
- **품목 상태**: 준비 → 의뢰 → 업체 시안 받음 → 수정 요청 → 확정 → 설치 → 철거. 사람이 바꾼다(어느 방향이든).
  '확정'으로 바꿀 때 업체 시안 확인 4항목(오탈자·날짜요일·수량·사이즈)이 다 체크되지 않으면 '주의'만 띄우고
  막지 않는다(3-2-1, 6-6). 업체 시안 파일은 앱에 넣지 않는다(질문 19).
- **확정 전 점검 화면**(`review`): 문구 원고·event.json 사실(날짜·요일)·수량·치수를 나란히.
- **품목별 시안**(질문 9·28): 시안은 앞 다섯 종류(BANNER_DRAFT_KINDS)만. 출처는
  1) 품목에 고정한 생성본(`variant_source="own"` + `variant_id`, '이 판형만 AI 시안') →
  2) 포스터 대표 시안 현재본(`outputs/poster/current.html`) → 3) 둘 다 없으면 학교 기본 띠(코드 블록)
  순이다. 틀(strip·tall·landscape)로 옮기고(자산 S `templates.assemble`), 엔진(R) `render_format`으로 잰다.
- **출력**(질문 17): 확인용 PNG(긴 변 4,000px), 시안 PDF(가로·세로 현수막 1:10 축척, X배너·가로등 배너·입간판
  1:1 — `PromoFormat.pdf_scale`), 문구 원고 `.txt`. 글꼴은 앱 밖 글꼴(`fonts.resolve_vendor`, 질문 10 (b)).

포스터(P) 갈래와 닿는 곳(계약 7-1대로 가정):
- 포스터 현재본은 `promo.store.current_path(folder, "poster")`, 입력은 `read_inputs(folder, "poster")`(PromoInputs)를
  읽기만 한다. 현수막 생성본은 `outputs/banner/variants/<vid>.html` + `PromoMeta(banner).variants`(포스터 갈래의
  생성 작업이 쓴다). '이 판형만 AI 시안'이 끝나면 생성 쪽이 `pin_item_variant`를 부른다.
- 사실 값 서식(날짜 `2026. 12. 10.(목)`, 24시각제)은 2단계 `prompting.values.datetime_text`·`format_date_ko`를
  쓴다. 포스터 갈래가 홍보물 공용 사실 값 함수를 두면 `event_facts`를 그쪽으로 바꾼다.
"""
from __future__ import annotations

import html as html_mod
import re
import secrets
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, Field

from app.checks import promo as cp
from app.contracts import (
    BANNER_DRAFT_KINDS, BANNER_PRESETS, VENDOR_CHECKS, BannerInputs, BannerItem, BannerStatus, Finding, OrderSheet,
    PromoExport, PromoFormat, PromoFormatResult, PromoInputs, PromoMeta, PromoSignature, Settings,
)
from app.events.schema import Event, format_date_ko
from app.events.store import atomic_write_text
from app.promo import formats as pf
from app.promo import store as ps

MODULE = "banner"

MOUNTS: tuple[str, ...] = ("벽면", "지정게시대", "지주", "가림막", "실내")
FINISHING: tuple[str, ...] = ("열재단", "아일렛", "각목", "큐방", "로프", "봉미싱")
# 가공 용어 풀이(지시서 비고 — 대응은 추정, 3-2-1 품목표 근거 칸)
FINISHING_NOTE: dict[str, str] = {"아일렛": "금속링", "큐방": "흡착 고무", "봉미싱": "봉 넣을 자리 박음질"}
STANDS: tuple[str, ...] = ("없음", "실내", "실외 물통")
STATUSES: tuple[str, ...] = ("준비", "의뢰", "업체 시안 받음", "수정 요청", "확정", "설치", "철거")
# 파일 이름 머리(5장 '현수막_01_5000x900_1-10.pdf')
KIND_PREFIX: dict[str, str] = {
    "가로 현수막": "현수막", "세로 현수막": "현수막", "X배너": "X배너", "가로등 배너": "가로등배너", "입간판": "입간판",
    "포토존": "포토존", "바닥 스티커": "바닥스티커", "기타": "기타",
}
PNG_LONG_SIDE = 4000                         # 확인용 PNG 긴 변(3-2 출력, 4-4)
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
# 상태·확인 칸은 시안 내용이 아니다 — '@inputs' 바뀜 해시에서 뺀다
_WORKFLOW_KEYS = ("status", "vendor_checks")


class BannerError(ValueError):
    """품목표·상태 요청이 규칙에 맞지 않음(화면에 그대로 보일 한국어). API는 422로 낸다."""


# ---- 품목표 -------------------------------------------------------------------------------

def presets() -> list[dict]:
    """치수 프리셋(3-2) — 화면 고르기용. 자유 입력도 받는다."""
    return [{"kind": k, "w_mm": w, "h_mm": h, "label": f"{k} {w}×{h}mm"} for k, w, h in BANNER_PRESETS]


def new_item_id() -> str:
    return "bi_" + secrets.token_hex(4)


def is_draft_kind(kind: str) -> bool:
    """시안을 만드는 품목인가(질문 28). 포토존·바닥 스티커·기타는 지시서 품목 행만."""
    return kind in BANNER_DRAFT_KINDS


def orientation_label(item: BannerItem) -> str:
    if item.w_mm == item.h_mm:
        return "정사각"
    return "가로" if item.w_mm > item.h_mm else "세로"


def size_label(item: BannerItem) -> str:
    return f"{item.w_mm}×{item.h_mm}mm"


def validate_items(items: list[BannerItem]) -> None:
    """품목 id(파일·판형 id 조각) 형식과 겹침, 가공·업체 확인 항목 이름을 본다."""
    seen: set[str] = set()
    for n, it in enumerate(items, 1):
        if not _ID_RE.match(it.id or ""):
            raise BannerError(f"{n}번 품목 id는 영문·숫자·_·-로 40자 이하여야 합니다.")
        if it.id in seen:
            raise BannerError(f"품목 id가 겹칩니다: {it.id}")
        seen.add(it.id)
        bad = [f for f in it.finishing if f not in FINISHING]
        if bad:
            raise BannerError(f"{n}번 품목: 모르는 가공입니다({', '.join(bad)}). {'·'.join(FINISHING)} 중에서 고르세요.")
        bad = [k for k in it.vendor_checks if k not in VENDOR_CHECKS]
        if bad:
            raise BannerError(f"{n}번 품목: 업체 시안 확인 항목은 {'·'.join(VENDOR_CHECKS)}뿐입니다.")
        if it.variant_source == "own" and not is_draft_kind(it.kind):
            raise BannerError(f"{n}번 품목({it.kind})은 시안을 만들지 않는 품목입니다.")


def merge_for_save(disk: BannerInputs, incoming: BannerInputs) -> BannerInputs:
    """품목표 저장(PUT). 상태·업체 시안 확인은 디스크 값을 지킨다 — 상태 API로만 바뀐다. 새 품목은 '준비'."""
    validate_items(incoming.items)
    old = {it.id: it for it in disk.items}
    items = []
    for it in incoming.items:
        prev = old.get(it.id)
        # 시안 고정(variant_source·variant_id)은 고정 API(PUT items/{item}/variant)와 품목 AI 시안 작업만 바꾼다 —
        # 작업 전에 불러온 화면 초안을 저장해도 서버에 걸린 고정이 풀리지 않게 디스크 값을 지킨다(검토 2026-11-17)
        upd = {"status": prev.status, "vendor_checks": dict(prev.vendor_checks),
               "variant_source": prev.variant_source, "variant_id": prev.variant_id} if prev else \
            {"status": "준비", "vendor_checks": {}}
        if not is_draft_kind(it.kind):
            upd.update(show_qr=False, variant_source="poster", variant_id=None)
        items.append(it.model_copy(update=upd))
    return incoming.model_copy(update={"items": items})


# 품목 시안 고정 칸 — 품목별 '내보낸 파일 오래됨'(stale_items 'source')이 맡으므로 '@inputs' 해시에서 뺀다
_SOURCE_KEYS = ("variant_source", "variant_id")


def hash_view(data: dict, *, keep_variant: bool = False) -> dict:
    """'@inputs' 바뀜 해시용 사본 — 품목 상태·업체 확인 칸과 시안 고정 칸을 뺀다(시안 내용이 아님 / 품목 줄이 맡음).
    `promo.store.inputs_hash`가 부른다. keep_variant: 옛 방식(2026-11-19 전) 해시 — 옛 meta 받아 주기용."""
    drop = _WORKFLOW_KEYS if keep_variant else _WORKFLOW_KEYS + _SOURCE_KEYS
    items = [{k: v for k, v in it.items() if k not in drop} for it in data.get("items", [])]
    return {**data, "items": items}


def find_item(inputs: BannerInputs, item_id: str) -> tuple[int, BannerItem]:
    for n, it in enumerate(inputs.items, 1):
        if it.id == item_id:
            return n, it
    raise ps.PromoNotFound("품목을 찾을 수 없습니다.")


# ---- 품목 상태·업체 시안 확인(3-2-1, 질문 19) --------------------------------------------------------

def set_status(inputs: BannerInputs, item_id: str, status: BannerStatus,
               vendor_checks: dict[str, bool] | None = None) -> tuple[BannerInputs, list[Finding]]:
    """품목 상태·업체 시안 확인 4항목을 바꾼다. '확정'인데 4항목이 다 체크되지 않았으면 '주의'(막지 않음)."""
    if status not in STATUSES:
        raise BannerError(f"모르는 상태입니다: {status}")
    checks = dict(vendor_checks) if vendor_checks is not None else None
    if checks is not None:
        bad = [k for k in checks if k not in VENDOR_CHECKS]
        if bad:
            raise BannerError(f"업체 시안 확인 항목은 {'·'.join(VENDOR_CHECKS)}뿐입니다.")
    n, item = find_item(inputs, item_id)
    upd: dict = {"status": status}
    if checks is not None:
        upd["vendor_checks"] = {k: bool(checks.get(k, False)) for k in VENDOR_CHECKS}
    new_item = item.model_copy(update=upd)
    items = [new_item if it.id == item_id else it for it in inputs.items]
    return inputs.model_copy(update={"items": items}), cp.vendor_check_findings(new_item, n, VENDOR_CHECKS)


def mark_requested(inputs: BannerInputs) -> tuple[BannerInputs, list[str]]:
    """지시서를 내보내면 '준비'인 품목을 '의뢰'로(3-2-1 품목 상태). 바꾼 품목 id를 돌려준다."""
    changed = [it.id for it in inputs.items if it.status == "준비"]
    items = [it.model_copy(update={"status": "의뢰"}) if it.status == "준비" else it for it in inputs.items]
    return inputs.model_copy(update={"items": items}), changed


# ---- 사실 값(표식 끼우기) ------------------------------------------------------------------------

def event_facts(event: Event, poster: PromoInputs | None = None, *, order: OrderSheet | None = None) -> dict[str, str]:
    """표식 값(2-5 — 코드가 끼운다). 포스터(P) 갈래의 `promo.values.fact_values`를 그대로 쓰고(날짜
    `2026. 12. 10.(목)`, 24시각제), 문의처만 포스터 입력이 비면 지시서 담당 연락 → 주관 부서 이름으로 채운다."""
    from app.promo import values as pv
    facts = pv.fact_values(event, poster)
    if not facts.get("문의"):
        facts["문의"] = ((order.contact_line if order else "") or event.organizer.department).strip()
    return facts


def program_html(event: Event, poster: PromoInputs | None = None) -> str:
    """식순표(시각·순서명만 — 발표자 이름 기본 끔, 3-1 코드). 포스터 입력의 식순 켬/끔을 따른다."""
    from app.promo import values as pv
    return pv.program_html(event, poster)


# ---- 시안 출처(질문 9) ----------------------------------------------------------------------

@dataclass
class ItemSource:
    """품목 시안의 원고. html이 None이면 학교 기본 띠(코드 블록)."""
    origin: str                     # 'own' | 'poster' | 'code'
    html: str | None
    sha256: str                     # 원고 해시(코드 블록이면 '') — PromoExport.from_sha256
    variant_id: str | None = None
    note: Finding | None = None     # 출처를 대신한 까닭(정보)


def _variant_path(folder: Path, vid: str) -> Path | None:
    if not _ID_RE.match(vid or ""):
        return None
    p = ps.artifact_dir(folder, MODULE) / ps.VARIANTS_DIR / f"{vid}.html"
    return p if p.is_file() else None


def item_source(folder: Path, item: BannerItem) -> ItemSource:
    """1) 품목 고정 생성본 → 2) 포스터 대표 시안 현재본 → 3) 학교 기본 띠."""
    note = None
    if item.variant_source == "own":
        p = _variant_path(folder, item.variant_id or "")
        if p is not None:
            data = p.read_bytes()
            return ItemSource("own", data.decode("utf-8", "replace"), ps.ds.sha256_bytes(data), item.variant_id)
        note = Finding(level="정보", kind="슬롯",
                       message="이 품목에 고정한 시안을 찾지 못해 포스터 대표 시안(없으면 학교 기본 띠)으로 만들었습니다.")
    cur = ps.current_path(folder, "poster")
    try:
        data = cur.read_bytes()
    except FileNotFoundError:
        data = None
    if data is not None:
        return ItemSource("poster", data.decode("utf-8", "replace"), ps.ds.sha256_bytes(data), None, note)
    return ItemSource("code", None, "", None, note or Finding(
        level="정보", kind="슬롯",
        message="포스터 대표 시안이 없어 학교 기본 띠로 만들었습니다. 포스터를 먼저 고르거나 이 품목만 AI 시안을 만드세요."))


def pin_item_variant(folder: Path, item_format_id: str, vid: str | None) -> BannerInputs:
    """'이 판형만 AI 시안'(질문 4·9) 결과를 품목에 고정하거나(vid) 푼다(None). 잠금은 부르는 쪽이 쥔다."""
    inputs: BannerInputs = ps.read_inputs(folder, MODULE, strict=True)   # type: ignore[assignment]
    items = []
    hit = False
    for it in inputs.items:
        if pf.item_format_id(it) == item_format_id:
            hit = True
            it = it.model_copy(update={"variant_source": "own" if vid else "poster", "variant_id": vid})
        items.append(it)
    if not hit:
        raise ps.PromoNotFound("품목을 찾을 수 없습니다.")
    out = inputs.model_copy(update={"items": items})
    ps.write_inputs(folder, MODULE, out)
    return out


# ---- 틀로 옮기기 ------------------------------------------------------------------------------

@dataclass
class BuiltItem:
    number: int
    item: BannerItem
    fmt: PromoFormat
    group: str
    source: ItemSource
    frame: object                    # templates.FrameDoc
    doc: object                      # render.PromoDoc
    slots: list[str]
    findings: list[Finding] = field(default_factory=list)


def _signature(event: Event, inputs: BannerInputs, poster: PromoInputs | None) -> PromoSignature:
    from app.promo import signature as sg
    dept = event.organizer.department
    if inputs.signature is not None:
        return sg.effective(inputs.signature, dept)
    if poster is not None and poster.signature is not None:
        return sg.effective(poster.signature, dept)
    return sg.choose(dept).signature


def _theme_hex(value: str | None) -> str | None:
    from app.promo.render import COLORS
    m = re.match(r"^var\(\s*--c-([a-z-]+)\s*\)$", (value or "").strip())
    return COLORS.get(m.group(1)) if m else None


def build_item(event: Event, folder: Path, number: int, item: BannerItem, settings: Settings, *,
               inputs: BannerInputs | None = None, poster: PromoInputs | None = None,
               order: OrderSheet | None = None) -> BuiltItem:
    """품목 하나를 판형 틀로 옮긴다(렌더 전 — 브라우저 없이 돈다)."""
    from app.promo import qr as pq
    from app.promo import render as R
    from app.promo import signature as sg
    from app.promo import templates as tpl

    if not is_draft_kind(item.kind):
        raise BannerError(f"{number}번 품목({item.kind})은 시안을 만들지 않는 품목입니다(지시서 행만).")
    inputs = inputs if inputs is not None else ps.read_inputs(folder, MODULE)   # type: ignore[assignment]
    poster = poster if poster is not None else ps.read_inputs(folder, "poster")   # type: ignore[assignment]
    fmt = pf.format_for_item(item, settings.promo)
    group = pf.group_of(item.kind)
    src = item_source(folder, item)
    blocks = tpl.code_blocks() if src.html is None else None
    vb = blocks if blocks is not None else tpl.extract(src.html or "")
    findings: list[Finding] = []
    if src.note is not None:
        findings.append(src.note)
    qr = None
    url = (poster.qr_url or "").strip() if poster else ""
    if item.show_qr:
        if url:
            try:
                qr = pq.make_qr(url)
            except pq.QrError as e:
                findings.append(Finding(level="오류", kind="QR", message=f"{number}번 품목: {e}"))
        else:
            findings.append(Finding(level="정보", kind="QR",
                                    message=f"{number}번 품목: 모집 QR 주소(포스터 입력)가 없어 QR을 넣지 못했습니다."))
    meta = ps.read_meta(folder, MODULE)
    overrides = (meta.overrides.get(pf.item_format_id(item)) if meta else None) or None
    facts = event_facts(event, poster, order=order)
    prog = program_html(event, poster)
    include = {"qr": bool(qr is not None)}
    if not prog and ("식순표" in vb.markers or "program" in vb.roles):
        include["program"] = False          # 식순 끔·식순 없음 — 틀이 선언한 생략(의도 생략)
    doc = tpl.assemble(src.html, fmt, signature=_signature(event, inputs, poster), qr=qr,
                       include=include, overrides=overrides, facts=facts,
                       program_html=prog or None, settings=settings.promo, blocks=blocks)
    files: dict = {}
    if doc.logo is not None:
        p = sg.asset_path(doc.logo.asset_id)
        if p is not None:
            files[doc.logo.src] = p
    pdoc = R.PromoDoc(content=doc.main_html, extra_css=doc.css, files=files, module=MODULE,
                      title=f"{KIND_PREFIX.get(item.kind, '현수막')} {size_label(item)}")
    head = f"{number}번 품목({item.kind})"
    for w in doc.warnings:
        findings.append(Finding(level="주의", kind="로고", message=f"{head}: {w}"))
    if doc.rejected_overrides:
        findings.append(Finding(level="주의", kind="표식",
                                message=f"{head}: 표식이 원래 블록과 달라 문구 덮어쓰기 {len(doc.rejected_overrides)}건을 쓰지 않았습니다."))
    from app.promo import contract_check as cc
    findings += cc.override_findings(overrides, head)
    if doc.theme_replaced and src.html is not None:
        findings.append(Finding(level="정보", kind="토큰",
                                message=f"{head}: 시안 테마가 허용 짝 밖이거나 없어 밝은 바탕으로 옮겼습니다."))
    bg = _theme_hex(doc.theme.get("bg"))
    if bg:
        findings += cp.background_findings(bg, outdoor=item.outdoor, prefix=head)
    slots = ["logo"] + (["qr"] if doc.qr is not None else [])
    return BuiltItem(number=number, item=item, fmt=fmt, group=group, source=src, frame=doc, doc=pdoc, slots=slots,
                     findings=findings)


# ---- 문구 원고(.txt) -------------------------------------------------------------------------

_BLOCK_TAGS = frozenset({"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "header", "section", "li", "tr", "table",
                         "tbody", "main", "br"})


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.cur: list[str] = []
        self.skip = 0

    def _flush(self) -> None:
        t = re.sub(r"\s+", " ", "".join(self.cur)).strip()
        if t:
            self.lines.append(t)
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "svg"):
            self.skip += 1
        elif tag in _BLOCK_TAGS:
            self._flush()
        elif tag == "td":
            self.cur.append(" ")
        elif tag == "span" and "ft-label" in (dict(attrs).get("class") or ""):
            self.label = True

    label = False

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self._flush()

    def handle_endtag(self, tag):
        if tag in ("style", "script", "svg"):
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK_TAGS:
            self._flush()
        elif tag == "span" and self.label:
            self.label = False
            self.cur.append(" ")            # 줄 이름('일시')과 값 사이(틀은 CSS 여백으로 띄운다)

    def handle_data(self, data):
        if not self.skip:
            self.cur.append(data)

    def close(self):
        super().close()
        self._flush()


def visible_lines(main_html: str) -> list[str]:
    """틀에 옮긴 `<main>`에서 보이는 글자 줄(블록마다 한 줄). 생략한 슬롯은 이미 빠져 있다."""
    p = _Text()
    p.feed(main_html or "")
    p.close()
    return p.lines


def manuscript_text(built: BuiltItem) -> str:
    """문구 원고(오탈자 확인·복사용, 3-2 출력 (3))."""
    it = built.item
    head = [f"{built.number}번 품목 문구 원고 — {it.kind} {size_label(it)} ({orientation_label(it)}), 수량 {it.qty}",
            "※ 시안 PNG·PDF와 같은 문구입니다. 오탈자·날짜(요일)를 확인해 주세요.", ""]
    return "\n".join(head + visible_lines(built.frame.main_html)) + "\n"


# ---- 확정 전 점검 화면(3-2-1, 질문 19) ---------------------------------------------------------

class BannerReview(BaseModel):
    """GET …/promo/banner/items/{item}/review — 업체 시안 확정 전 점검(문구 원고·사실·수량·치수 나란히)."""
    item: BannerItem
    number: int
    size: str
    orientation: str
    qty: int
    facts: list[dict] = Field(default_factory=list)          # [{label, value}] — 날짜는 요일까지
    manuscript: list[str] = Field(default_factory=list)       # 문구 원고 줄(시안이 없는 품목은 빈 목록)
    manuscript_file: str | None = None                        # 마지막으로 낸 원고 파일(exports/)
    checks: dict[str, bool] = Field(default_factory=dict)     # VENDOR_CHECKS 4항목
    required: list[str] = Field(default_factory=lambda: list(VENDOR_CHECKS))
    findings: list[Finding] = Field(default_factory=list)


def review(event: Event, folder: Path, item_id: str, settings: Settings) -> BannerReview:
    inputs: BannerInputs = ps.read_inputs(folder, MODULE)   # type: ignore[assignment]
    n, it = find_item(inputs, item_id)
    from app.prompting.values import datetime_text
    facts = [{"label": "행사명", "value": event.title}, {"label": "일시", "value": datetime_text(event)},
             {"label": "장소", "value": event.venue.name}]
    lines: list[str] = []
    if is_draft_kind(it.kind):
        lines = visible_lines(build_item(event, folder, n, it, settings, inputs=inputs).frame.main_html)
    meta = ps.read_meta(folder, MODULE)
    fid = pf.item_format_id(it)
    txt = None
    if meta is not None:
        for e in reversed(meta.promo_exports):
            if e.format == "txt" and e.format_id == fid:
                txt = e.file
                break
    return BannerReview(item=it, number=n, size=size_label(it), orientation=orientation_label(it), qty=it.qty,
                        facts=facts, manuscript=lines, manuscript_file=txt,
                        checks={k: bool(it.vendor_checks.get(k)) for k in VENDOR_CHECKS},
                        findings=cp.vendor_check_findings(it, n, VENDOR_CHECKS))


# ---- 출력 파일 ------------------------------------------------------------------------------

_SAFE_NAME = re.compile(r"^[0-9A-Za-z가-힣_\-.]+$")


def unique_name(directory: Path, name: str) -> str:
    """같은 이름이 있으면 `_02`, `_03`…을 붙여 덮어쓰지 않는다(5장)."""
    if not (directory / name).exists():
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    n = 2
    while True:
        cand = f"{stem}_{n:02d}" + (f".{ext}" if ext else "")
        if not (directory / cand).exists():
            return cand
        n += 1


def item_file_stem(number: int, item: BannerItem) -> str:
    """'현수막_01_5000x900'."""
    return f"{KIND_PREFIX.get(item.kind, '현수막')}_{number:02d}_{item.w_mm}x{item.h_mm}"


def scale_tag(fmt: PromoFormat) -> str:
    return "1-10" if abs(fmt.pdf_scale - 0.1) < 1e-9 else ("1-1" if fmt.pdf_scale == 1.0 else f"1-{round(1 / fmt.pdf_scale)}")


def resolve_export(folder: Path, name: str) -> Path:
    """exports/ 안 파일만(경로 탈출·숨은 파일·없는 파일은 PromoNotFound)."""
    if not name or name.startswith(".") or not _SAFE_NAME.match(name):
        raise ps.PromoNotFound("파일을 찾을 수 없습니다")
    base = ps.exports_dir(folder, MODULE).resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError) as e:
        raise ps.PromoNotFound("파일을 찾을 수 없습니다") from e
    if not target.is_relative_to(base) or target.parent != base or not target.is_file():
        raise ps.PromoNotFound("파일을 찾을 수 없습니다")
    return target


def latest_exports(meta: PromoMeta | None) -> dict[tuple[str | None, str], PromoExport]:
    """(format_id, 형식) → 마지막 출력 기록."""
    out: dict[tuple[str | None, str], PromoExport] = {}
    for e in (meta.promo_exports if meta else []):
        out[(e.format_id, e.format)] = e
    return out


def empty_meta(snapshot=None) -> PromoMeta:
    return PromoMeta(module_id=MODULE, created_at=ps_now(), files=[],
                     field_hashes=dict(snapshot.field_hashes) if snapshot else {},
                     artifact_hashes=dict(snapshot.artifact_hashes) if snapshot else {})


def ps_now() -> datetime:
    from app.events.store import now_kst
    return now_kst()


# ---- 품목 시안 렌더(스레드 쪽) ---------------------------------------------------------------------

@dataclass
class ItemRender:
    built: BuiltItem
    render: object                   # render.FormatRender
    txt: Path
    findings: list[Finding] = field(default_factory=list)


def draft_items(inputs: BannerInputs, item_ids: Iterable[str] | None = None) -> list[tuple[int, BannerItem]]:
    """시안을 만들 품목(질문 28). item_ids를 주면 그것만(모르는 id는 PromoNotFound, 시안 안 만드는 품목은 BannerError)."""
    if item_ids is None:
        return [(n, it) for n, it in enumerate(inputs.items, 1) if is_draft_kind(it.kind)]
    out = []
    for iid in dict.fromkeys(item_ids):
        n, it = find_item(inputs, iid)
        if not is_draft_kind(it.kind):
            raise BannerError(f"{n}번 품목({it.kind})은 시안을 만들지 않는 품목입니다(지시서 행만).")
        out.append((n, it))
    return out


def render_items(event: Event, folder: Path, settings: Settings, targets: list[tuple[int, BannerItem]], tmp: Path, *,
                 browser=None, cancel: threading.Event | None = None, font=None) -> list[ItemRender]:
    """스레드에서 부른다. 임시 폴더에만 쓴다(옮기기·meta는 `commit_renders`). 품목 사이마다 취소 깃발을 본다."""
    from app.printing import fonts as pfonts
    from app.promo import render as R

    font = font or R.RenderFont.of(pfonts.resolve_vendor(settings))
    inputs: BannerInputs = ps.read_inputs(folder, MODULE)   # type: ignore[assignment]
    poster: PromoInputs = ps.read_inputs(folder, "poster")   # type: ignore[assignment]
    order = read_order(folder)
    inserted = list(event_facts(event, poster, order=order).values())
    out: list[ItemRender] = []
    cancel = cancel or threading.Event()
    if cancel.is_set():
        raise R.RenderCancelled()
    with R.Renderer(browser, cancel=cancel, settings=settings) as r:
        for n, it in targets:
            r.check_cancel()
            b = build_item(event, folder, n, it, settings, inputs=inputs, poster=poster, order=order)
            fr = r.render_format(b.doc, b.fmt, font, tmp, source_sha256=b.source.sha256,
                                 variant_id=b.source.variant_id, group=b.group, outputs=("pdf", "png"),
                                 slots=b.slots, optional_slots=b.frame.omitted, png_long_side=PNG_LONG_SIDE)
            txt = tmp / f"{pf.item_format_id(it)}.txt"
            txt.write_text(manuscript_text(b), encoding="utf-8")
            head = f"{n}번 품목({it.kind})"
            fnd = list(b.findings)
            fnd += cp.issue_findings(fr.result.issues, b.fmt, prefix=f"{head} {size_label(it)}")
            fnd += cp.visible_text_findings(" ".join(visible_lines(b.frame.main_html)), event, prefix=head,
                                            inserted=inserted)
            out.append(ItemRender(built=b, render=fr, txt=txt, findings=fnd))
    return out


def commit_renders(event: Event, folder: Path, results: list[ItemRender], snapshot, font_sha: str) -> PromoMeta:
    """이벤트 루프 쪽(취소 확인 뒤): 임시 파일을 exports/로 옮기고 PromoMeta에 출력 기록·판형 결과를 적는다.
    잠금은 부르는 쪽(artifact_lock)."""
    exp = ps.exports_dir(folder, MODULE)
    exp.mkdir(parents=True, exist_ok=True)
    fdir = ps.artifact_dir(folder, MODULE) / ps.FORMATS_DIR
    fdir.mkdir(parents=True, exist_ok=True)
    meta = ps.read_meta(folder, MODULE) or empty_meta(snapshot)
    at = ps_now()
    exports = list(meta.promo_exports)
    results_files = list(meta.format_results)
    new_files: list[str] = []
    for ir in results:
        b = ir.built
        fid = b.fmt.id
        stem = item_file_stem(b.number, b.item)
        warn = [f.message for f in ir.findings if f.level in ("오류", "주의")]
        plan = []
        fr = ir.render
        if "pdf" in fr.files:
            plan.append(("pdf", fr.files["pdf"], f"{stem}_{scale_tag(b.fmt)}.pdf", b.fmt.pdf_scale))
        if "png" in fr.files:
            plan.append(("png", fr.files["png"], f"{stem}.png", 1.0))
        plan.append(("txt", ir.txt, f"{stem}_문구.txt", 1.0))
        for kind, src, name, scale in plan:
            name = unique_name(exp, name)
            shutil.move(str(src), str(exp / name))
            new_files.append(name)
            exports.append(PromoExport(format=kind, format_id=fid, file=name, from_sha256=b.source.sha256,
                                       font_sha256=font_sha, at=at, scale=scale, warnings=warn[:20]))
        res: PromoFormatResult = fr.result
        rname = f"{fid}.{font_sha[:8]}.json"
        atomic_write_text(fdir / rname, res.model_dump_json(indent=2) + "\n")
        key = f"{ps.FORMATS_DIR}/{rname}"
        if key in results_files:          # 방금 낸 결과를 끝으로(화면은 마지막을 최신으로 읽는다)
            results_files.remove(key)
        results_files.append(key)
    counts = {"오류": 0, "주의": 0, "정보": 0}
    for ir in results:
        for k, v in cp.counts(ir.findings).items():
            counts[k] = counts.get(k, 0) + v
    meta = meta.model_copy(update={
        "promo_exports": exports, "format_results": results_files, "finding_counts": counts,
        "field_hashes": dict(snapshot.field_hashes) if snapshot else meta.field_hashes,
        "artifact_hashes": dict(snapshot.artifact_hashes) if snapshot else meta.artifact_hashes,
        "files": list(dict.fromkeys([*meta.files, *new_files])),
    })
    ps.write_meta(folder, meta)
    return meta


# ---- 지시서 입력(order.json) -------------------------------------------------------------------

def read_order(folder: Path) -> OrderSheet:
    path = ps.artifact_dir(folder, MODULE) / ps.ORDER_FILE
    try:
        return OrderSheet.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return OrderSheet()
    except (OSError, ValueError):
        return OrderSheet()


def write_order(folder: Path, order: OrderSheet) -> None:
    atomic_write_text(ps.artifact_dir(folder, MODULE) / ps.ORDER_FILE, order.model_dump_json(indent=2) + "\n")


# ---- 모듈 검사(화면 오른쪽 판) ---------------------------------------------------------------------

def stale_items(folder: Path, inputs: BannerInputs, meta: PromoMeta | None, *, event: Event | None = None,
                settings: Settings | None = None) -> dict[str, str]:
    """품목 id → 오래된 까닭('source' 원고 바뀜 | 'text' 사실·문구 바뀜). 시안 파일이 아직 없는 품목은 뺀다.

    원고 해시만 보면 행사 날짜·시각·장소·식순이 바뀐 것을 모른다(검토 2026-11-17) — event·settings를 주면 지금
    사실로 다시 지은 문구 원고와 마지막으로 낸 원고 txt를 견준다."""
    out: dict[str, str] = {}
    last = latest_exports(meta)
    exp = ps.exports_dir(folder, MODULE)
    poster = ps.read_inputs(folder, "poster") if event is not None else None
    order = read_order(folder) if event is not None else None
    for n, it in enumerate(inputs.items, 1):
        if not is_draft_kind(it.kind):
            continue
        fid = pf.item_format_id(it)
        e = last.get((fid, "pdf"))
        if e is None:
            continue
        if item_source(folder, it).sha256 != e.from_sha256:
            out[it.id] = "source"
            continue
        if event is None or settings is None:
            continue
        t = last.get((fid, "txt"))
        if t is None:            # 견줄 원고 txt가 없으면(옛 기록) 판단하지 않는다
            continue
        try:
            old = (exp / t.file).read_text(encoding="utf-8")
            now_text = manuscript_text(build_item(event, folder, n, it, settings, inputs=inputs, poster=poster,
                                                  order=order))
        except (OSError, ValueError, BannerError, ps.PromoNotFound):
            continue
        if old != now_text:
            out[it.id] = "text"
    return out


def stale_render_findings(folder: Path, inputs: BannerInputs, meta: PromoMeta | None, *, event: Event | None = None,
                          settings: Settings | None = None) -> list[Finding]:
    """품목 시안 파일이 없거나 지금 원고(포스터 대표 시안·고정 생성본)·지금 사실보다 오래됨."""
    out: list[Finding] = []
    last = latest_exports(meta)
    stale = stale_items(folder, inputs, meta, event=event, settings=settings)
    for n, it in enumerate(inputs.items, 1):
        if not is_draft_kind(it.kind):
            continue
        if last.get((pf.item_format_id(it), "pdf")) is None:
            out.append(Finding(level="정보", kind="지시서 빈칸", message=f"{n}번 품목 시안 파일을 아직 만들지 않았습니다."))
            continue
        why = stale.get(it.id)
        if why == "source":
            out.append(Finding(level="주의", kind="지시서 빈칸",
                               message=f"{n}번 품목 시안 파일이 지금 원고(포스터 대표 시안 등)보다 오래됐습니다. 다시 출력하세요."))
        elif why == "text":
            out.append(Finding(level="주의", kind="지시서 빈칸",
                               message=f"{n}번 품목 시안 파일의 문구가 지금 행사 사실(일시·장소·식순 등)과 다릅니다. "
                                       "다시 출력하세요(지시서 붙임에서 뺍니다)."))
    return out


def module_findings(event: Event, folder: Path, settings: Settings) -> list[Finding]:
    """현수막 화면 검사 판: 지시서(6-6) + 업체 시안 확인 + 문의처 + 시안 파일 오래됨. 렌더 측정 결과는
    PromoFormatResult(formats/)에 있고 출력 때 finding_counts로 센다."""
    from app.promo import order as po
    inputs: BannerInputs = ps.read_inputs(folder, MODULE)   # type: ignore[assignment]
    order = read_order(folder)
    meta = ps.read_meta(folder, MODULE)
    out = po.order_checks(event, inputs, order, settings)
    for n, it in enumerate(inputs.items, 1):
        out += cp.vendor_check_findings(it, n, VENDOR_CHECKS)
    out += stale_render_findings(folder, inputs, meta, event=event, settings=settings)
    if any(it.show_qr for it in inputs.items):
        out += unpublished_qr_findings(folder)
    return out


def unpublished_qr_findings(folder: Path) -> list[Finding]:
    """QR이 행사 소개 주소인데 소개 페이지가 아직 공개 전이면 '주의'(event-page-design 6-4 '공개 전 인쇄 경고').
    현수막 QR은 포스터 qr_url을 쓴다. 소개 페이지 갈래는 지연 import(순환 import를 피함)."""
    try:
        from app.attendee import event_page
        w = event_page.unpublished_qr_warning(folder, event_page.poster_qr_url(folder))
    except Exception:   # noqa: BLE001 — 소개 페이지 입력이 없거나 깨져도 홍보물 검사는 돈다
        return []
    return [Finding(level="주의", kind="QR", message=w)] if w else []
