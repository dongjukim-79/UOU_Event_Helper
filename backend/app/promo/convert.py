"""판형 변환·검사 문서 만들기·출력(docs/stage4-design.md 2-7 4번, 3-1, 4장, 5장, 질문 4·15·16·33).

판형 하나의 렌더 문서(`BuiltDoc`)는 두 길 가운데 하나로 만든다.

1. **시안 CSS 그대로**(대표 판형, 그리고 같은 방향·같은 비율 판형 — A4 세로 ↔ A3 세로): 정제된 시안
   `<style>`+`<main>`에 사실 값을 끼우고, `data-slot` 자리에 로고·QR을 넣는다. 크기 단위가 `--u`·`--fs-*`라
   판형 토큰 값만 바뀐다. 절대 단위가 남은 시안(계약 5 위반)은 이 길을 쓰지 않는다.
2. **판형 틀**(방향·비율이 다른 판형): 자산(S) `templates.assemble`로 블록을 옮긴다(인라인 마크업·글자 그대로,
   facts·program은 표식 값으로 다시 짓고, 테마 변수·판형별 문구 덮어쓰기를 함께 옮긴다).

사실 값은 언제나 **지금 값**으로 채운다(현재본의 사실 조각도 다시 채운다, values.refill_spans). 렌더·측정·맞춤 고리는
엔진(R) `render.py`가 하고, 이 모듈은 문서를 짓고 결과를 Finding·출력 파일로 묶는다. 렌더는 스레드에서만 돌고
옮기기·meta 기록은 이벤트 루프 쪽(`promo_store.record_render`)에서 취소 확인 뒤에만 한다(4-1 8번).
"""
from __future__ import annotations

import io
import re
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.checks import promo as cp
from app.contracts import (
    PROMO_FORMATS, Finding, PromoExport, PromoFormat, PromoFormatResult, PromoInputs, Settings,
)
from app.events.schema import Event
from app.promo import contract_check as cc
from app.promo import formats as pf
from app.promo import qr as pq
from app.promo import render as R
from app.promo import signature as sg
from app.promo import store as ps
from app.promo import templates as tpl
from app.promo import values as pv
from app.promo.sanitize import PromoHtmlError, sanitize
from app.promo.templates.blocks import extract, read_theme

BASE_FORMAT = "a4_p"          # 대표 판형(3-1)
THUMB_LONG = 480              # 썸네일 긴 변(4-4)
MODULE_LABEL = {"poster": "포스터", "banner": "현수막"}

# 시안 CSS를 그대로 쓸 때 로고·QR·식순 자리 모양(틀 base.css와 같은 규칙, 토큰만). 껍데기 뒤·시안 <style> 앞에
# 들어가므로 같은 특이도면 시안 CSS가 이긴다 — 하한(min-*)만 강제한다
SLOT_CSS = (
    ":root{--logo-h:calc(7 * var(--u))}"
    # 장식(deco)은 글자 뒤에 깐다 — 판 전체를 덮는 투명 장식 상자가 글자 위에 오면 '가림' 오류가 났다(실측 2026-11-17).
    # main을 쌓임 맥락으로 만들어 z-index:-1 장식이 판 바탕 위·글자 아래에 그려지게 한다
    'main[data-role="poster"]{isolation:isolate}'
    '[data-role="deco"]{z-index:-1!important;pointer-events:none}'
    '[data-slot="logo"]{min-height:var(--logo-h);line-height:0}'
    '[data-slot="logo"] img.logo{display:block;height:var(--logo-h);width:auto;max-width:100%}'
    '[data-slot="logo"][data-white="box"]{background:var(--c-canvas);padding:calc(var(--logo-h) * 0.18);'
    "border-radius:var(--radius,0);display:inline-block}"
    # content-box: 시안이 QR 상자에 테두리를 두르면 border-box에서 QR이 하한보다 2px 작아졌다(실측 run7, 111.8 < 113.4px)
    '[data-slot="qr"]{min-width:var(--qr-side);min-height:var(--qr-side);background:var(--c-canvas);line-height:0;'
    'box-sizing:content-box!important}'
    '[data-slot="qr"] svg{display:block;width:100%;height:100%}'
)
PROGRAM_CSS = (
    ".ueh-program{border-collapse:collapse}"
    ".ueh-program td{padding:0 0.6em 0.1em 0;vertical-align:top;text-align:left}"
    ".ueh-program td.ueh-t{white-space:nowrap}"
)


class ConvertError(ValueError):
    """대표 시안 없이 변환 요청(409 promo_no_variant) 등."""

    def __init__(self, message: str, code: str = "invalid", status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


# ---- 사실·자산 묶음 ---------------------------------------------------------------------------

@dataclass
class Facts:
    """한 번 출력에 쓰는 사실 값·식순표·QR·시그니처(모두 지금 값)."""
    values: dict[str, str]
    program: str                         # 식순표 HTML('' = 식순 끔·없음)
    qr: pq.QrSvg | None
    inputs: PromoInputs
    warnings: list[str] = field(default_factory=list)


def facts_for(event: Event, inputs: PromoInputs) -> Facts:
    warnings: list[str] = []
    qr = None
    if inputs.qr_url and inputs.qr_url.strip():
        try:
            qr = pq.make_qr(inputs.qr_url)
        except pq.QrError as e:
            warnings.append(str(e))
    return Facts(values=pv.fact_values(event, inputs), program=pv.program_html(event, inputs), qr=qr,
                 inputs=inputs, warnings=warnings)


def ensure_signature(event: Event, inputs: PromoInputs) -> PromoInputs:
    """시그니처가 비었거나 자동으로 고른 것이면 지금 주관 부서 이름으로 고른다(2-3 1~4번, signature.effective).
    사용자가 고른 시그니처는 그대로. 고른 값은 부르는 쪽이 inputs.json에 적는다."""
    sig = sg.effective(inputs.signature, event.organizer.department)
    if sig is inputs.signature:
        return inputs
    return inputs.model_copy(update={"signature": sig})


# ---- 문서 짓기 -------------------------------------------------------------------------------

@dataclass
class BuiltDoc:
    doc: R.PromoDoc
    fmt: PromoFormat
    frame: str
    template: bool                       # True = 판형 틀로 옮김, False = 시안 CSS 그대로
    slots: list[str]
    optional: list[str]
    theme_replaced: bool = False
    warnings: list[str] = field(default_factory=list)
    logo_file: str | None = None
    visible_text: str = ""               # 사실 대조용 글자(태그를 지운 main 글자)
    source_sha256: str = ""


def _inject(body: str, slot: str, inner: str, attrs: str = "") -> str:
    """`<div data-slot="X" …>…</div>`의 안을 inner로 바꾼다(첫 번째만 — 계약 4는 정확히 1개)."""
    rx = re.compile(r'(<(div|span|figure|p)\b[^>]*\bdata-slot="' + re.escape(slot) + r'"[^>]*)>', re.S)
    m = rx.search(body)
    if not m:
        return body
    tag = m.group(2)
    # 짝 닫는 태그를 깊이로 찾는다 — 비탐욕 '(.*?)</div>'는 슬롯 안 <div>의 닫는 태그에서 끊겨 남은 </div>가
    # 바깥 블록을 일찍 닫았다(검토 2026-11-17)
    tok = re.compile(r"<(/?)" + tag + r"\b[^>]*?(/?)>", re.I)
    depth = 1
    for t in tok.finditer(body, m.end()):
        if t.group(1):
            depth -= 1
        elif not t.group(2):
            depth += 1
        if depth == 0:
            return body[:m.start()] + m.group(1) + attrs + ">" + inner + f"</{tag}>" + body[t.end():]
    return body[:m.start()] + m.group(1) + attrs + ">" + inner + f"</{tag}>"


def _text_of(html_text: str) -> str:
    import html as h
    import re
    t = re.sub(r"<style\b.*?</style>", " ", html_text or "", flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"</(p|div|h[1-6]|li|tr|section|header|footer)>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return h.unescape(t)


def _logo_files(logo: sg.LogoAsset | None) -> dict[str, Path]:
    if logo is None:
        return {}
    p = sg.asset_path(logo.asset_id)
    return {logo.src: p} if p is not None else {}


def build_variant_doc(source_html: str, fmt: PromoFormat, facts: Facts, *, settings: Settings,
                      module: str = "poster", title: str = "") -> BuiltDoc:
    """길 1 — 시안 CSS 그대로. source_html은 시안 원고(표식) 또는 현재본(사실 조각)."""
    res = sanitize(source_html, require=False)
    body = pv.refill_spans(pv.fill_markers(res.body, facts.values, facts.program), facts.values)
    theme, replaced = tpl.normalize_theme(read_theme(res.css))
    dark = tpl.is_dark(theme)
    logo = sg.logo_for(facts.inputs.signature, pf.orientation_of(fmt), dark=dark)
    body = _inject(body, "logo", logo.img_html(), f' data-white="{logo.white}"')
    extra = [SLOT_CSS, PROGRAM_CSS]
    slots, optional = ["logo"], []
    if facts.qr is not None:
        body = _inject(body, "qr", facts.qr.svg)
        extra.append(f":root{{--qr-side:{pq.box_side_css(fmt, facts.qr, settings.promo)}}}")
        slots.append("qr")
    else:
        extra.append(':root{--qr-side:0px}[data-slot="qr"]{display:none!important}')
        optional.append("qr")
    if not facts.program:
        extra.append('[data-role="program"]{display:none!important}')
        optional.append("program")
    content = (f"<style>{res.css}</style>" if res.css else "") + body
    warnings = list(facts.warnings) + ([logo.warning] if logo.warning else [])
    doc = R.PromoDoc(content=content, module=module, files=_logo_files(logo), title=title or "홍보물",
                     extra_css="".join(extra))
    return BuiltDoc(doc=doc, fmt=fmt, frame=fmt.frame, template=False, slots=slots, optional=optional,
                    theme_replaced=replaced, warnings=warnings, logo_file=logo.file, visible_text=_text_of(body))


def build_frame_doc(source_html: str, fmt: PromoFormat, facts: Facts, *, settings: Settings,
                    overrides: dict[str, str] | None = None, include: dict[str, bool] | None = None,
                    module: str = "poster", title: str = "") -> BuiltDoc:
    """길 2 — 판형 틀(templates.assemble)."""
    inc = dict(include or {})
    if not facts.program:
        inc.setdefault("program", False)
    fd = tpl.assemble(source_html, fmt, signature=facts.inputs.signature, qr=facts.qr, include=inc or None,
                      overrides=overrides, facts=facts.values, program_html=facts.program, settings=settings.promo)
    slots = ["logo"] + (["qr"] if fd.qr is not None else [])
    files = _logo_files(fd.logo)
    doc = R.PromoDoc(content=fd.main_html, module=module, files=files, title=title or "홍보물",
                     extra_css=fd.css + PROGRAM_CSS)
    warnings = list(facts.warnings) + list(fd.warnings)
    if fd.rejected_overrides:
        warnings.append("표식이 원래 블록과 달라 쓰지 않은 문구 덮어쓰기: " + ", ".join(fd.rejected_overrides))
    return BuiltDoc(doc=doc, fmt=fmt, frame=fd.frame, template=True, slots=slots, optional=list(fd.omitted),
                    theme_replaced=fd.theme_replaced, warnings=warnings,
                    logo_file=fd.logo.file if fd.logo else None, visible_text=_text_of(fd.main_html))


def has_abs_units(source_html: str) -> bool:
    try:
        res = sanitize(source_html, require=False)
    except PromoHtmlError:
        return True
    return cc.uses_frame_for_same_ratio(cc.check_contract(res))


def build_doc(source_html: str, fmt: PromoFormat, facts: Facts, *, settings: Settings,
              base: PromoFormat | None = None, abs_units: bool | None = None,
              overrides: dict[str, str] | None = None, module: str = "poster", title: str = "",
              force_template: bool = False) -> BuiltDoc:
    """판형 하나의 렌더 문서. 같은 방향·비율이고 절대 단위가 없고 덮어쓰기가 없으면 시안 CSS, 아니면 틀."""
    base = base or PROMO_FORMATS[BASE_FORMAT]
    au = has_abs_units(source_html) if abs_units is None else abs_units
    if not force_template and not overrides and tpl.use_variant_css(base, fmt, absolute_units=au):
        return build_variant_doc(source_html, fmt, facts, settings=settings, module=module, title=title)
    return build_frame_doc(source_html, fmt, facts, settings=settings, overrides=overrides, module=module,
                           title=title)


# ---- 검사 결과 → Finding ------------------------------------------------------------------------

def render_findings(built: BuiltDoc, result: PromoFormatResult, event: Event, facts: Facts) -> list[Finding]:
    """판형 하나의 검사(6장): 측정 → Finding + 보이는 글자 사실 대조 + 틀 경고."""
    label = built.fmt.label
    out = cp.issue_findings(result.issues, built.fmt)
    shown = {k: v for k, v in facts.values.items() if k in ("행사명", "일시", "장소") and v}
    inserted = list(facts.values.values()) + [_text_of(facts.program)]
    out += cp.visible_text_findings(built.visible_text, event, values=shown, prefix=label, inserted=inserted)
    if built.theme_replaced:
        out.append(Finding(level="주의", kind="토큰", message=f"{label}: 테마 변수가 허용 짝 밖이거나 없어 밝은 바탕으로 "
                                                             "대신했습니다."))
    for w in built.warnings:
        kind = "QR" if "QR" in w else ("로고" if "시그니처" in w else "슬롯")
        out.append(Finding(level="주의", kind=kind, message=f"{label}: {w}"))
    return out


def input_findings(inputs: PromoInputs) -> list[Finding]:
    """입력 검사(판형과 무관): 문의처 형태(6-1), QR 주소(6-4), 시그니처 대체(6-4)."""
    out = cp.contact_findings(inputs.contact)
    out += pq.url_findings(inputs.qr_url)
    out += cp.signature_findings(inputs.signature)
    return out


def dedupe(findings: list[Finding]) -> list[Finding]:
    seen: set[tuple[str, str, str]] = set()
    out = []
    for f in findings:
        k = (f.level, f.kind, f.message)
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


# ---- 출력(판형별 PDF·PNG·HTML 묶음) ------------------------------------------------------------

@dataclass
class FormatPlan:
    format_id: str
    built: BuiltDoc
    variant_id: str | None
    source_sha256: str
    static: list[Finding] = field(default_factory=list)   # 원고 정적 계약 검사 + 문구 덮어쓰기 검사


def source_static_findings(source_html: str) -> list[Finding]:
    """원고(현재본·판형 고정 생성본)의 정적 계약 검사(표식 밖 숫자·영문 기관명·표식 누락·슬롯 수·토큰 등).
    출력 결과가 meta.findings를 바꿀 때 이것이 빠지면 인쇄 직전에 지은 회차·연도 경고가 사라졌다(검토 2026-11-17)."""
    from app.promo import generate as gen    # generate가 convert를 들여오므로 늦게
    try:
        res = sanitize(source_html or "")
    except PromoHtmlError as e:
        return [Finding(level="오류", kind="슬롯", message=str(e))]
    return cc.to_findings(gen.static_violations(res))


@dataclass
class RenderOutcome:
    """스레드 결과(임시 폴더). 옮기기는 루프 쪽에서."""
    results: list[PromoFormatResult]
    findings: list[Finding]
    files: dict[Path, tuple[str, str, str, float]]   # 임시 파일 → (형식, 판형 id, 글꼴 해시, 축척)
    plans: list[FormatPlan]


def plan_formats(event: Event, folder: Path, module: str, format_ids: list[str], *, settings: Settings,
                 inputs: PromoInputs) -> list[FormatPlan]:
    """요청 판형마다 원천(판형 고정 생성본 또는 현재본)과 문서를 정한다. 대표가 없으면 409 promo_no_variant."""
    meta = ps.read_meta(folder, module)
    cur = ps.read_current(folder, module)
    if meta is None or meta.chosen_variant is None or cur is None:
        raise ConvertError("대표 시안을 먼저 고르세요.", code="promo_no_variant", status=409)
    facts = facts_for(event, inputs)
    cur_abs = has_abs_units(cur)
    static_cache: dict[str, list[Finding]] = {}
    plans = []
    for fid in format_ids:
        try:
            fmt = pf.get_format(fid, settings.promo)
        except KeyError as e:
            raise ConvertError(f"모르는 판형입니다: {fid}") from e
        vid = meta.format_variants.get(fid)
        if vid:
            src = ps.read_variant(folder, module, vid)
            base = fmt                     # 그 판형용으로 쓴 시안 — 원래 CSS를 그대로 쓴다
            sha = ps.find_variant(meta, vid).sha256
            abs_u = has_abs_units(src)
        else:
            src, base, sha, abs_u = cur, PROMO_FORMATS[BASE_FORMAT], ps.current_sha(folder, module) or "", cur_abs
        built = build_doc(src, fmt, facts, settings=settings, base=base, abs_units=abs_u,
                          overrides=meta.overrides.get(fid), module=module, title=event.title)
        built.source_sha256 = ps.format_sha(sha, meta.overrides.get(fid))   # 판형 원고 = 원고 + 그 판형 덮어쓰기
        if sha not in static_cache:
            static_cache[sha] = source_static_findings(src)
        static = list(static_cache[sha])
        if vid:
            static = [f.model_copy(update={"message": f"{fmt.label} 판형 시안 · {f.message}"}) for f in static]
        static += cc.override_findings(meta.overrides.get(fid), fmt.label)
        plans.append(FormatPlan(format_id=fid, built=built, variant_id=vid, source_sha256=built.source_sha256,
                                static=static))
    return plans


def render_plans(plans: list[FormatPlan], tmp: Path, *, settings: Settings, outputs: tuple[str, ...],
                 event: Event, facts: Facts, cancel: threading.Event, browser=None,
                 fonts: list[R.RenderFont] | None = None) -> RenderOutcome:
    """스레드에서 부른다. 글꼴마다(기본 1개) 판형별로 측정·맞춤·PDF·PNG를 임시 폴더에 낸다(4-1 9번)."""
    fonts = fonts or R.fonts_for_outputs(settings)
    jobs: list[R.RenderJob] = []
    for font in fonts:
        for p in plans:
            jobs.append(R.RenderJob(doc=p.built.doc, fmt=p.built.fmt, font=font, source_sha256=p.source_sha256,
                                    variant_id=p.variant_id, outputs=tuple(o for o in outputs if o in ("pdf", "png")),
                                    kwargs={"slots": p.built.slots, "optional_slots": p.built.optional}))
    done = R.render_formats(jobs, tmp, cancel=cancel, browser=browser, settings=settings)
    results, findings = [], []
    for p in plans:
        findings += p.static
    files: dict[Path, tuple[str, str, str, float]] = {}
    for job, fr in zip(jobs, done):
        plan = next(p for p in plans if p.built.doc is job.doc)
        results.append(fr.result)
        findings += render_findings(plan.built, fr.result, event, facts)
        for kind in ("pdf", "png"):
            if kind in fr.files:
                files[fr.files[kind]] = (kind, plan.format_id, job.font.sha256, plan.built.fmt.pdf_scale
                                         if kind == "pdf" else 1.0)
        if "html" in outputs:
            z = tmp / f"{plan.format_id}.{job.font.sha256[:8]}.zip"
            z.write_bytes(html_bundle(plan.built, job.font, settings=settings, fs_scale=fr.result.fs_scale))
            files[z] = ("zip", plan.format_id, job.font.sha256, 1.0)
    return RenderOutcome(results=results, findings=findings, files=files, plans=plans)


def html_bundle(built: BuiltDoc, font: R.RenderFont, *, settings: Settings, fs_scale: float = 1.0) -> bytes:
    """편집 가능한 원본 내보내기(5장 'HTML 묶음'): index.html(자원은 상대 경로) + assets/logo/*.svg + fonts/ +
    (Pretendard면) fonts/LICENSE(OFL 2항). 브라우저에서 바로 열린다. 스크립트 없음.
    fs_scale: 맞춤 고리 배율(같은 판형 PDF·PNG와 같은 배치). 껍데기 CSP에 외부 자원 제한(img·font·style·default)도 단다."""
    from app.printing import fonts as pfonts
    page = R.build_html(built.doc, built.fmt, font, settings=settings, fs_scale=fs_scale)
    page = page.replace(R.SHELL_CSP, R.BUNDLE_CSP, 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("index.html", page)
        for rel, src in built.doc.files.items():
            z.writestr(rel, src.read_bytes() if isinstance(src, Path) else src)
        for rel, p in font.served().items():
            z.write(p, rel)
        lic = None
        if font.kind == "pretendard":
            lic = pfonts.bundled_license()
        if lic is not None and Path(lic).is_file():
            z.write(lic, "fonts/LICENSE")
    return buf.getvalue()


def export_names(folder: Path, module: str, event: Event, outcome: RenderOutcome) -> dict[Path, str]:
    """임시 파일 → exports/ 이름('포스터_A4세로_2026-12-10_01.pdf'). 같은 판형 묶음은 같은 번호(5장)."""
    day = event.starts_at.date().isoformat()
    head = MODULE_LABEL.get(module, module)
    out: dict[Path, str] = {}
    groups: dict[tuple[str, str], list[Path]] = {}
    for p, (_, fid, font, _) in outcome.files.items():
        groups.setdefault((fid, font), []).append(p)
    fonts = sorted({f for _, f in groups})
    taken: set[str] = set()
    for (fid, font), paths in groups.items():
        raw = next((pl.built.fmt.label for pl in outcome.plans if pl.format_id == fid), fid)
        # 윈도우 파일 이름에 ':'를 쓸 수 없다 — '16:9 화면' → '16x9화면'
        fmt_label = re.sub(r"[^0-9A-Za-z가-힣]", "", raw.replace(":", "x"))
        extra = f"_{font[:6]}" if len(fonts) > 1 else ""
        stem = f"{head}_{fmt_label}{extra}_{day}"
        exts = tuple("." + outcome.files[p][0] for p in paths)
        n = ps.next_stem(folder, module, stem, exts)
        while any(f"{n}{e}" in taken for e in exts):
            base, num = n.rsplit("_", 1)
            n = f"{base}_{int(num) + 1:02d}"
        for p in paths:
            name = f"{n}.{outcome.files[p][0]}"
            out[p] = name
            taken.add(name)
    return out


def export_records(outcome: RenderOutcome, names: dict[Path, str], *, at) -> list[PromoExport]:
    recs = []
    for p, name in names.items():
        kind, fid, font, scale = outcome.files[p]
        plan = next(pl for pl in outcome.plans if pl.format_id == fid)
        res = next((r for r in outcome.results if r.format_id == fid and r.font_sha256 == font), None)
        warn = []
        if res is not None:
            errs = [f for f in cp.issue_findings(res.issues, plan.built.fmt) if f.level == "오류"]
            if errs:
                warn.append(f"오류 {len(errs)}건")
        recs.append(PromoExport(format=kind, format_id=fid, file=name, from_sha256=plan.source_sha256,
                                font_sha256=font, at=at, scale=scale, warnings=warn))
    return recs
