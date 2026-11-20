"""홍보물 시안 생성 작업(docs/stage4-design.md 2-5·2-7·7-4, 질문 2·3·6·7·14·4).

작업 하나 = 번호표 하나. 시안 N개(기본 3, 1~4)를 **순차로** 부른다(질문 7). 시안마다:

    drafting(i/N) → 응답 받기 → 잘림 확인 → 정제 → 정적 계약 검사 → 렌더(대표 판형) → 렌더 검사 → 맞춤 고리
    → [재작성 사유가 남으면] rewriting → 같은 검사 → 시안·썸네일·검사 결과 저장(대표는 바꾸지 않는다)

- 요청은 모두 `thinking=False`, `max_tokens=PromoSettings.max_tokens`(9,000), 온도 0.8(모듈 선언)이다(2-7).
- 잘림(`finish_reason=length` 또는 닫히지 않은 블록·`</main>`·`</style>`)은 1회 다시 쓰고, 그래도 잘리면 그 시안만 실패.
- 재작성 사유는 코드가 센 계약 위반뿐이다(2-5 표, `contract_check.needs_rewrite`·`render_violations`). 상한 1회.
  재작성 요청에는 위반 종류·위치·수치만 들어간다(행사 사실 없음).
- 말로 고치기(revise)는 사용자 요청 1회 재작성이 그 시안의 재작성이다(질문 14). 결과는 새 생성본(origin=revise).
- '이 판형만 AI 시안'(format_ai)은 그 판형 비율로 1개를 쓰고 끝나면 그 판형에 고정한다(질문 4).
- 외부로 나가는 값은 2-6 표뿐이다(values.prompt_values). 보내기 전 자유 글 사실 원문 검사(422 promo_fact_leak)와
  이름 후보 확인(외부 공급자, 422 mask_check)은 준비(prepare) 단계에서 한다.
- 렌더는 스레드에서 돈다(R.run_cancellable). 취소하면 이미 끝난 시안은 남는다.
"""
from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.checks import promo as cp
from app.contracts import PROMO_FORMATS, Finding, PromoFormat, PromoFormatResult, PromoInputs, PromoVariant, Settings
from app.docs import store as ds
from app.events.schema import Event
from app.llm import router as llm_router
from app.llm.base import GenRequest, GenResult, ProviderConfig, ProviderError
from app.llm.queue import ProviderQueue
from app.modules import registry
from app.promo import contract_check as cc
from app.promo import convert as cv
from app.promo import formats as pf
from app.promo import render as R
from app.promo import store as ps
from app.promo import values as pv
from app.promo.sanitize import PromoHtmlError, sanitize
from app.promo.templates.blocks import read_theme
from app.prompting import assemble

Mode = Literal["draft", "revise", "format_ai"]
PARTIAL_PREFIX = "일부 실패: "   # 끝난 작업 step 머리(화면 PromoJobLine이 이 머리로 알림을 띄운다)
REQUEST_TIMEOUT_S = 300.0      # 한 장 실측 68~112초(ai-probe) — 넉넉히
PROMO_TEMPERATURE = 0.8


class PromoError(Exception):
    """작업을 받기 전에 막는 입력 오류. code는 ErrorBody.code(invalid·promo_fact_leak·mask_check·provider·…)."""

    def __init__(self, message: str, code: str = "invalid", status: int = 422, detail: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.detail = detail


# ---- 렌더 검사(바꿔 끼울 수 있음 — 시험은 가짜를 넣는다) ------------------------------------------------

@dataclass
class CheckRun:
    result: PromoFormatResult | None
    thumb: bytes | None = None
    error: str | None = None          # 렌더하지 못한 까닭(브라우저 없음 등) — 정적 검사만 남는다
    seconds: float = 0.0
    fit_reason: str = ""


Checker = Callable[[cv.BuiltDoc, Settings, threading.Event], CheckRun]


def default_checker(built: cv.BuiltDoc, settings: Settings, cancel: threading.Event, *, browser=None) -> CheckRun:
    """대표 판형 한 장: 측정 → 맞춤 고리 → 화소 대비 → 썸네일(긴 변 480px). 스레드에서 부른다."""
    t0 = time.perf_counter()
    tmp = R.temp_dir()
    try:
        font = R.fonts_for_outputs(settings)[0]
        job = R.RenderJob(doc=built.doc, fmt=built.fmt, font=font, outputs=(),
                          kwargs={"slots": built.slots, "optional_slots": built.optional,
                                  "thumb_long_side": cv.THUMB_LONG})
        fr = R.render_formats([job], Path(tmp.name), cancel=cancel, browser=browser, settings=settings)[0]
        thumb = fr.files["thumb"].read_bytes() if "thumb" in fr.files else None
        return CheckRun(result=fr.result, thumb=thumb, seconds=round(time.perf_counter() - t0, 2),
                        fit_reason=fr.fit.reason if fr.fit else "")
    except R.RenderCancelled:
        raise
    except Exception as e:   # noqa: BLE001 — 렌더 실패는 시안 실패가 아니다(정적 검사만 남김)
        return CheckRun(result=None, error=str(e) or e.__class__.__name__, seconds=round(time.perf_counter() - t0, 2))
    finally:
        tmp.cleanup()


# ---- 준비 -----------------------------------------------------------------------------------

@dataclass
class PromoPrep:
    event: Event
    folder: Path
    module: str
    settings: Settings                 # 라우터에 넘길 설정
    provider: ProviderConfig
    inputs: PromoInputs
    mode: Mode
    fmt: PromoFormat                   # 시안을 쓰고 검사하는 판형(초안·말로 고치기 = A4 세로)
    count: int
    concepts: list[tuple[str, str]]
    snapshot: ds.Snapshot
    names: list[str] = field(default_factory=list)
    request: str = ""                  # 말로 고치기 요청
    base_html: str = ""                # 말로 고치기 원고(표식 그대로)
    base_vid: str | None = None
    checker: Checker | None = None
    browser: Any = None
    pin_item: str | None = None        # 현수막: 끝난 첫 시안을 이 품목 판형(item_<id>)에 고정(질문 4·9)


def missing_requires(event: Event, module: str) -> list[str]:
    """requires 필드 중 빈 것(docs.store.missing_requires는 글 문서 모듈만 받는다)."""
    from app.events.schema import get_field
    m = registry.get(module)
    out = []
    for path in (m.requires if m else []):
        v = get_field(event, path)
        if v is None or v == "" or v == []:
            out.append(path)
    return out


def _texts_for_names(inputs: PromoInputs, request: str, extra: str = "") -> list[tuple[str, str]]:
    return pv.outgoing_texts(inputs, request=request) + pv.html_outgoing_texts(extra)


def names_gate(event: Event, folder: Path, provider: ProviderConfig, inputs: PromoInputs, request: str,
               confirmed: bool, settings: Settings, *, extra: str = "") -> list[str]:
    """가림 사전을 돌려준다. 외부 공급자인데 확인하지 않은 이름 후보가 있으면 422 mask_check(2단계와 같은 규칙)."""
    from app.pipeline.names import find_candidates, mask_names
    from app.roster import store as roster_store
    try:
        roster = roster_store.read_optional(folder)
    except Exception as e:   # noqa: BLE001 — 깨진 명단은 멈춘다(이름을 빼고 보내는 것보다 안전)
        raise PromoError(f"명단을 읽지 못했습니다: {e}") from e
    names = mask_names(event, ds.read_names(folder), roster)
    if provider.locality == "external" and not confirmed:
        cands = find_candidates(_texts_for_names(inputs, request, extra), names + [settings.profile.name])
        if cands:
            listed = ", ".join(f"{c.name}({c.title})" for c in cands[:10])
            raise PromoError(f"외부 AI로 보내기 전에 이름으로 보이는 글을 확인하세요: {listed}", code="mask_check",
                             detail=[c.model_dump() for c in cands])
    return names


def prepare(event: Event, folder: Path, module: str, settings: Settings, *, mode: Mode = "draft",
            request: str = "", format_id: str | None = None, count: int | None = None,
            names_confirmed: bool = False, inputs: PromoInputs | None = None,
            draft_format: PromoFormat | None = None, pin_item: str | None = None) -> PromoPrep:
    """작업을 받기 전 검사(동기). 실패는 PromoError(422·409) 또는 values.FactLeakError(422 promo_fact_leak).

    inputs: 포스터 입력 대신 쓸 값(현수막 갈래가 포스터 입력의 행사 성격·문의처를 빌려 쓸 때). 없으면 이 모듈의
    inputs.json(포스터)을 읽는다.
    draft_format: 초안을 대표 판형(A4 세로) 대신 이 판형으로 쓰고 검사한다(현수막 품목 시안 — 통합).
    pin_item: 끝난 첫 시안을 현수막 품목에 고정한다(banner.pin_item_variant)."""
    m = registry.get(module)
    if m is None or not m.uses_llm:
        raise PromoError("AI 시안을 쓰지 않는 모듈입니다.", code="not_found", status=404)
    if inputs is None:
        try:
            raw = ps.read_inputs(folder, module, strict=True)
        except ValueError as e:
            raise PromoError(str(e)) from e
        if not isinstance(raw, PromoInputs):
            raise PromoError("이 모듈은 포스터 입력(행사 성격 한 줄)을 함께 넘겨야 합니다.")
        inputs = raw
    missing = missing_requires(event, module)
    if missing:
        raise PromoError("행사 기본정보를 먼저 채우세요: " + ", ".join(missing))
    if not inputs.brief_confirmed or not inputs.brief.strip():
        raise PromoError("행사 성격 한 줄을 확인해 주세요. 외부로 나가는 유일한 행사 설명이라 사용자가 확인한 것만 "
                         "보냅니다.")
    if mode == "revise" and not request.strip():
        raise PromoError("고칠 내용을 적으세요.")
    pv.check_fact_leak(pv.outgoing_texts(inputs, request=request), event)
    fmt = PROMO_FORMATS[cv.BASE_FORMAT]
    base_html, base_vid = "", None
    if mode == "format_ai":
        if not format_id:
            raise PromoError("판형을 고르세요.")
        try:
            fmt = pf.get_format(format_id, settings.promo)
        except KeyError as e:
            raise PromoError(f"모르는 판형입니다: {format_id}") from e
    if draft_format is not None and mode == "draft":
        fmt = draft_format
    meta = ps.read_meta(folder, module)
    if mode in ("revise", "format_ai"):
        cur = ps.read_current(folder, module)
        if meta is None or meta.chosen_variant is None or cur is None:
            raise PromoError("대표 시안을 먼저 고르세요.", code="promo_no_variant", status=409)
        base_html, base_vid = pv.to_markers(cur), meta.chosen_variant
    # 말로 고치기는 현재본 전체(표식 그대로)를 보낸다 — 사용자가 문구 표·HTML 고치기로 직접 쓴 사실·이름도
    # 같은 사실 원문 검사·이름 후보 확인을 거친다(검토 2026-11-17: 자유 글 칸만 보면 우회됐다)
    sent_html = base_html if mode == "revise" else ""
    known = ""
    if sent_html and base_vid:
        try:   # 대표로 고른 생성본(AI가 쓴 원문) — 그 안에 그대로 있는 조각은 사용자 글이 아니다
            known = pv.to_markers(ps.read_variant(folder, module, base_vid))
        except ps.PromoNotFound:
            known = ""
    pv.check_fact_leak(pv.html_outgoing_texts(sent_html, known=known), event)
    try:
        config = llm_router.resolve(settings, module)
    except ProviderError as e:
        raise PromoError(str(e), code="provider") from e
    names = names_gate(event, folder, config, inputs, request, names_confirmed, settings, extra=sent_html)
    inputs = cv.ensure_signature(event, inputs)
    if mode == "draft":
        n = count or inputs.variants
        concepts = pv.concepts_for(inputs, n)
    elif mode == "revise":
        n, concepts = 1, [("말로 고치기", request.strip())]
    else:
        th = read_theme(sanitize(base_html, require=False).css)
        theme = "; ".join(f"--t-{k}: {v}" for k, v in th.items()) or "밝은 바탕 짝"
        n, concepts = 1, [("대표 시안 이어받기", f"대표 시안과 같은 인상으로 쓴다. 테마 변수를 그대로 쓴다: {theme}. "
                                               "이 판형 비율에 맞게 배치만 새로 짠다.")]
    snap = ps.take_snapshot(event, folder, module)
    return PromoPrep(event=event, folder=folder, module=module, settings=settings, provider=config, inputs=inputs,
                     mode=mode, fmt=fmt, count=n, concepts=concepts, snapshot=snap, names=names,
                     request=request.strip(), base_html=base_html, base_vid=base_vid, pin_item=pin_item)


# ---- 요청 -----------------------------------------------------------------------------------

def _gen_request(prep: PromoPrep, system: str, user: str) -> GenRequest:
    from app.llm.base import Message
    m = registry.get(prep.module)
    temp = (m.temperature if m and m.temperature is not None else PROMO_TEMPERATURE)
    return GenRequest(system=system, messages=[Message(role="user", content=user)], temperature=temp,
                      max_tokens=prep.settings.promo.max_tokens, module_id=prep.module, timeout_s=REQUEST_TIMEOUT_S,
                      thinking=False)


def draft_request(prep: PromoPrep, concept: tuple[str, str], *, note: str = "") -> GenRequest:
    vals = pv.prompt_values(prep.event, prep.inputs, fmt=prep.fmt, concept=concept,
                            has_qr=bool(prep.inputs.qr_url and prep.inputs.qr_url.strip()))
    p = assemble(prep.module, "draft", vals, extra_instruction=note)
    return _gen_request(prep, p.system, p.user)


def rewrite_req(prep: PromoPrep, draft_html: str, feedback: str) -> GenRequest:
    vals = pv.rewrite_values(pv.prompt_values(prep.event, prep.inputs, fmt=prep.fmt,
                                              has_qr=bool(prep.inputs.qr_url and prep.inputs.qr_url.strip())),
                             draft=draft_html, feedback=feedback)
    p = assemble(prep.module, "rewrite", vals)
    return _gen_request(prep, p.system, p.user)


TRUNCATED_NOTE = ("앞선 응답이 길어 중간에 잘렸거나 형식이 틀렸습니다. ```html 블록 하나에 <style>과 "
                  "<main data-role=\"poster\">만 담고, 장식과 CSS를 줄여 더 짧게 쓰세요.")


# ---- 시안 하나 처리 -------------------------------------------------------------------------------

@dataclass
class Candidate:
    usable: bool
    html: str = ""                         # 정제된 시안(표식 그대로)
    reasons: list[str] = field(default_factory=list)          # 재작성 사유 코드(2-5 표)
    violations: list[cc.Violation] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    check: CheckRun | None = None
    abs_units: bool = False
    finish_reason: str | None = None
    removed: dict[str, int] = field(default_factory=dict)

    @property
    def score(self) -> tuple[int, int]:
        e = sum(1 for f in self.findings if f.level == "오류")
        w = sum(1 for f in self.findings if f.level == "주의")
        return (0 if self.usable else 1, len(self.reasons), e, w)   # type: ignore[return-value]


def evaluate(prep: PromoPrep, text: str, finish_reason: str | None, cancel: threading.Event) -> Candidate:
    """응답 → 잘림 확인 → 정제 → 정적 검사 → 렌더 검사(스레드에서 부른다)."""
    body, truncated = cc.extract_html(text, finish_reason)
    if body is None or truncated:
        return Candidate(usable=False, reasons=["truncated"], finish_reason=finish_reason)
    try:
        res = sanitize(body)
    except PromoHtmlError:
        return Candidate(usable=False, reasons=["promo_html"], finish_reason=finish_reason)
    viol = static_violations(res)
    abs_u = cc.uses_frame_for_same_ratio(viol)
    facts = cv.facts_for(prep.event, prep.inputs)
    built = cv.build_variant_doc(res.html, prep.fmt, facts, settings=prep.settings, module=prep.module,
                                 title=prep.event.title)
    checker = prep.checker or (lambda b, s, c: default_checker(b, s, c, browser=prep.browser))
    run = checker(built, prep.settings, cancel)
    findings = cc.to_findings(viol)
    rviol: list[cc.Violation] = []
    if run.result is not None:
        rviol = cc.render_violations(run.result.issues)
        findings += cv.render_findings(built, run.result, prep.event, facts)
    else:
        findings.append(Finding(level="정보", kind="슬롯", message="렌더 검사를 하지 못했습니다: " + (run.error or "")[:120]))
    findings += cv.input_findings(prep.inputs)
    reasons = list(dict.fromkeys(v.code for v in cc.needs_rewrite(viol + rviol)))
    return Candidate(usable=True, html=res.html, reasons=reasons, violations=viol + rviol,
                     findings=cv.dedupe(findings), check=run, abs_units=abs_u, finish_reason=finish_reason,
                     removed=dict(res.removed))


_ROLE_ATTR = re.compile(r'\bdata-role="(eyebrow|title|subtitle|facts|program|cta|host)"')


def nested_role_violations(body: str) -> list[cc.Violation]:
    """data-role 블록 안에 다른 글자 블록이 든 시안(실측 2026-11-17: deco 띠 안에 eyebrow·title·subtitle).

    판형 틀은 바깥 블록만 옮기므로(deco는 아예 옮기지 않음) 안쪽 제목·부제가 변환판에서 사라진다. 재작성 사유다."""
    from app.promo.templates.blocks import extract
    vb = extract(body)
    top: dict[str, int] = {}
    for k in vb.order:
        r = k.split("#")[0]
        top[r] = top.get(r, 0) + 1
    seen: dict[str, int] = {}
    for m in _ROLE_ATTR.finditer(body):
        seen[m.group(1)] = seen.get(m.group(1), 0) + 1
    moved = ("eyebrow", "title", "subtitle", "cta", "host")
    lost = sum(n - top.get(r, 0) for r, n in seen.items() if r in moved and n > top.get(r, 0))
    if not lost:
        return []
    return [cc.Violation("role_nested", "슬롯", "오류", True, "role", lost,
                         "data-role 블록 안에 다른 글자 블록(제목·부제 등)을 넣었습니다. 장식(deco)이나 다른 블록 안에 "
                         "넣지 말고 나란히 두세요(판형 변환이 바깥 블록만 옮깁니다).")]


_HINTS = {
    "fit_failed": "판이 넘칩니다. 가장 큰 글자 단계를 한 단계 낮추고(예: --fs-hero → --fs-display), 고정 높이·큰 여백을 "
                  "줄이고, 장식 도형이 판 밖으로 나가지 않게 하세요. 블록 높이를 1fr·flex:1로 늘리지 마세요.",
    "qr_small": "QR 자리 가로·세로를 var(--qr-side) 이상으로 잡으세요.",
    "qr_module": "QR 자리 가로·세로를 var(--qr-side) 이상으로 잡으세요.",
    "logo_small": "로고 자리 높이를 var(--logo-h) 이상으로 잡으세요.",
    "abs_unit": "mm·px·pt 같은 절대 단위를 var(--u)·var(--sp-*)·var(--safe) 배수로 바꾸세요(테두리 1~2px만 예외).",
    "theme_missing": ":root에 --t-bg·--t-fg·--t-accent·--t-deco를 허용 짝 하나 그대로 정의하세요.",
    "theme_pair": "테마 변수를 허용 짝 세 가지 가운데 하나와 글자 그대로 같게 고치세요.",
    "role_nested": "data-role 블록을 서로 겹쳐 넣지 말고 나란히 두세요(장식 deco 안에 글자 블록 금지).",
    "slot_count": "로고 자리와 QR 자리를 각각 정확히 1개만 두세요.",
}
_OVERFLOW = ("out_of_page", "page_overflow", "clipped", "text_spills", "clipped_by_ancestor", "overlap",
             "occluded", "image_out_of_page")


def rewrite_feedback(cand: "Candidate") -> str:
    """재작성 요청 — 위반 종류·위치·수치(contract_check.rewrite_request) + 넘친 곳 목록 + 고치는 법. 행사 사실 없음."""
    from app.checks.promo import where_label
    lines = [cc.rewrite_request(cc.needs_rewrite(cand.violations))]
    if cand.check and cand.check.result and any(v.code == "fit_failed" for v in cand.violations):
        spots = []
        for i in cand.check.result.issues:
            if i.check in _OVERFLOW:
                spots.append(f"{where_label(i.where)}({i.check}{'' if i.value is None else f' {i.value:g}'})")
        if spots:
            lines.append("- 넘침·겹침 위치: " + ", ".join(dict.fromkeys(spots[:8])))
    hints = [_HINTS[c] for c in dict.fromkeys(v.code for v in cand.violations if v.rewrite) if c in _HINTS]
    if hints:
        lines.append("고치는 법:\n" + "\n".join(f"- {h}" for h in hints))
    return "\n".join(x for x in lines if x)


def static_violations(res) -> list[cc.Violation]:
    """정적 계약 검사(엔진 contract_check) + 겹친 블록(포스터 갈래)."""
    return cc.check_contract(res) + nested_role_violations(res.body)


# ---- 결과 -----------------------------------------------------------------------------------

@dataclass
class PromoOutcome:
    variant_ids: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)          # 실패한 시안의 콘셉트·까닭(문구 없음)
    trace: list[dict] = field(default_factory=list)          # 실측용 기록(시간·사유·준수 — 문구 없음)


Caller = Callable[[GenRequest], Awaitable[GenResult]]


def make_caller(prep: PromoPrep, queue: ProviderQueue | None, counts: dict[str, int]) -> Caller:
    async def call(req: GenRequest) -> GenResult:
        res = await llm_router.generate(prep.settings, prep.module, req, names=prep.names, queue=queue)
        for k, n in res.masked_counts.items():
            counts[k] = counts.get(k, 0) + n
        return res
    return call


def _stats(c: Candidate) -> dict:
    """준수율 실측용(문구 없음)."""
    codes = [v.code for v in c.violations]
    return {"usable": c.usable, "reasons": c.reasons, "violations": codes,
            "fit_steps": c.check.result.fit_steps if c.check and c.check.result else None,
            "fit_reason": c.check.fit_reason if c.check else "", "render_s": c.check.seconds if c.check else None,
            "render_error": c.check.error if c.check else None,
            "errors": sum(1 for f in c.findings if f.level == "오류"),
            "warnings": sum(1 for f in c.findings if f.level == "주의"),
            "finding_kinds": sorted({f"{f.level}:{f.kind}" for f in c.findings}), "removed": c.removed}


async def one_variant(prep: PromoPrep, i: int, concept: tuple[str, str], call: Caller, job, cancel: threading.Event,
                      counts: dict[str, int]) -> tuple[PromoVariant | None, dict]:
    n = prep.count
    trace: dict = {"concept": concept[0], "calls": []}
    t0 = time.perf_counter()
    before = dict(counts)
    if prep.mode == "revise":
        job.set_state("rewriting", f"말로 고치기 반영하는 중 {i}/{n}")
        req = rewrite_req(prep, prep.base_html, "사용자 수정 요청: " + prep.request)
    else:
        job.set_state("drafting", f"시안 쓰는 중 {i}/{n}")
        req = draft_request(prep, concept)
    t = time.perf_counter()
    res = await call(req)
    trace["calls"].append({"stage": "revise" if prep.mode == "revise" else "draft",
                           "s": round(time.perf_counter() - t, 1), "finish": res.finish_reason,
                           "out_tokens": res.usage.output_tokens})
    job.set_state("checking", f"검사하는 중 {i}/{n}")
    cand = await R.run_cancellable(evaluate, prep, res.text, res.finish_reason, cancel, cancel=cancel)
    trace["first"] = _stats(cand)
    rewrites = 1 if prep.mode == "revise" else 0
    reasons = ["user_request"] if prep.mode == "revise" else []
    finish = res.finish_reason
    if cand.reasons and prep.mode != "revise":
        job.set_state("rewriting", f"계약 위반 고쳐 쓰는 중 {i}/{n}")
        reasons = list(cand.reasons)
        if not cand.usable:
            req2 = draft_request(prep, concept, note=TRUNCATED_NOTE)
        else:
            req2 = rewrite_req(prep, cand.html, rewrite_feedback(cand))
        t = time.perf_counter()
        res2 = await call(req2)
        trace["calls"].append({"stage": "rewrite", "s": round(time.perf_counter() - t, 1),
                               "finish": res2.finish_reason, "out_tokens": res2.usage.output_tokens})
        rewrites = 1
        job.set_state("checking", f"다시 쓴 시안 검사하는 중 {i}/{n}")
        cand2 = await R.run_cancellable(evaluate, prep, res2.text, res2.finish_reason, cancel, cancel=cancel)
        trace["second"] = _stats(cand2)
        if cand2.usable and (not cand.usable or cand2.score <= cand.score):
            cand, finish = cand2, res2.finish_reason
            trace["picked"] = "rewrite"
        else:
            trace["picked"] = "first"
    trace["seconds"] = round(time.perf_counter() - t0, 1)
    if not cand.usable:
        trace["failed"] = cand.reasons
        return None, trace
    job.set_step(f"시안 저장하는 중 {i}/{n}")
    masked = {k: counts.get(k, 0) - before.get(k, 0) for k in counts if counts.get(k, 0) - before.get(k, 0)}
    rec = PromoVariant(
        id=ds.new_generation_id("v"), created_at=ps.now(), file="", sha256="", concept=concept[0],
        origin=("revise" if prep.mode == "revise" else "format_ai" if prep.mode == "format_ai" else "draft"),
        for_format=prep.fmt.id if (prep.mode == "format_ai" or prep.fmt.id != cv.BASE_FORMAT) else None,
        provider_id=prep.provider.id,
        model=res.model, temperature=req.temperature, masked_counts=masked, rewrites=rewrites,
        rewrite_reasons=reasons, finish_reason=finish, summary=cp.counts(cand.findings))
    side = ps.VariantSide(findings=cand.findings, field_hashes=prep.snapshot.field_hashes,
                          artifact_hashes=prep.snapshot.artifact_hashes, format_id=prep.fmt.id,
                          abs_units=cand.abs_units)
    saved = await asyncio.to_thread(ps.add_variant, prep.event.id, prep.folder, prep.module, cand.html, rec,
                                    side=side, thumb=cand.check.thumb if cand.check else None,
                                    keep=prep.settings.promo.variant_keep)
    trace["final"] = _stats(cand)
    trace["variant_id"] = saved.id
    return saved, trace


def _pin_item(prep: PromoPrep, vid: str) -> None:
    """현수막 품목 시안: 끝난 첫 시안을 그 품목에 고정한다(나머지는 화면에서 골라 바꾼다)."""
    from app.promo import banner as bn
    with ps.artifact_lock(prep.event.id, prep.module):
        bn.pin_item_variant(prep.folder, prep.pin_item or "", vid)


async def run(prep: PromoPrep, job, queue: ProviderQueue | None) -> PromoOutcome:
    """JobManager에 넘기는 작업 본문. 번호표 하나로 N개를 순차로 부른다(질문 7)."""
    cancel = threading.Event()
    counts: dict[str, int] = {}
    call = make_caller(prep, queue, counts)
    out = PromoOutcome()
    try:
        for i, concept in enumerate(prep.concepts, 1):
            try:
                v, trace = await one_variant(prep, i, concept, call, job, cancel, counts)
            except ProviderError as e:
                out.failed.append(f"{concept[0]}: {e}")
                out.trace.append({"concept": concept[0], "provider_error": str(e)})
                continue
            out.trace.append(trace)
            if v is None:
                out.failed.append(f"{concept[0]}: 응답이 잘렸거나 형식이 틀렸습니다")
                continue
            out.variant_ids.append(v.id)
            job.set_generation(v.id)
            if prep.mode == "format_ai":
                await asyncio.to_thread(ps.set_format_variant, prep.event.id, prep.folder, prep.module,
                                        prep.fmt.id, v.id)
            if prep.pin_item and len(out.variant_ids) == 1:
                await asyncio.to_thread(_pin_item, prep, v.id)
    except asyncio.CancelledError:
        cancel.set()
        raise
    finally:
        job.release_slot()
    if not out.variant_ids:
        raise ProviderError("시안을 하나도 만들지 못했습니다: " + "; ".join(out.failed)[:400])
    if out.failed:
        # 일부만 실패해도 작업은 '끝남'이다 — 끝난 작업의 걸음 문구에 몇 개가 왜 빠졌는지 남겨 화면이 알린다
        # (검토 2026-11-17: 시안이 적게 나온 까닭이 어디에도 없었다)
        job.set_step(f"{PARTIAL_PREFIX}시안 {len(out.variant_ids)}/{len(prep.concepts)}개를 만들었습니다. 빠진 시안 — "
                     + "; ".join(out.failed)[:300])
    return out
