"""문서 생성 파이프라인(docs/stage2-design.md 2장 공통 흐름, 3장, 7-4).

    ① 입력 검사 → ② 지침 조립 → ③ 초안(AI, 표식 원고)
    → ④ 검사용 사본(경계 주석 없이 블록을 끼운 사본)을 check_module_document로 검사
    → ⑤ [서술 문서만] AI 검토 → 필요하면 재작성(상한 1회) → ④ 다시. 재작성이 더 나쁘면 버린다.
       검토 응답을 읽지 못하면(잘림·형식 틀림) '검토 실패'로 두고 재작성하지 않는다.
       재작성 지시 = AI 검토 의견 + 코드 검사 '오류' 문구(이름·연락처 값은 지움)
    → ⑥ 고정 블록 끼우기(경계 주석 포함, 한 번만) → 생성본 저장·채택 판정(ds.commit_generation_async)

AI 단계에는 언제나 표식이 그대로 있는 원고만 보낸다. 표(예산·진행표 담당자)·연락처·내빈 이름은 AI 요청에 나가지 않는다.

준비(prepare)는 동기 함수다 — 작업을 받기 전에 입력 오류(필수 항목·사후형 보도자료·골격)를 422로 돌려준다.
2026-11-20 대표 결정 D3·D4·D6: 학내/학외 구분·가림(내빈 소속 표식으로 보내기 포함)·정밀 모드를 없앴다.
본문(run)은 JobManager에 넘기는 async 콜러블이다. 자리를 쥔 채 router.generate(..., queue=같은 줄)로 부른다.
"""
from __future__ import annotations

import asyncio
import dataclasses
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.blocks import check_blocks, insert_blocks, required_from_skeleton, strip_boundaries
from app.blocks.generators import BuiltBlocks, approval_body
from app.blocks.markers import MARKER_RE
from app.blocks.venue_rules import manager_check_task, venue_rule
from app.contracts import (
    BudgetInputs, Finding, GenerateRequest, PlanInputs, ReviewNote, ScheduleFile, Settings,
)
from app.docs import store as ds
from app.jobs import JobContext
from app.llm import router as llm_router
from app.llm.base import GenRequest, GenResult, ProviderConfig, ProviderError
from app.llm.queue import ProviderQueue
from app.checks.guests import marker_findings
from app.checks.module_check import check_module_document
from app.pipeline import ext
from app.pipeline.context import DocContext, prompt_key
from app.pipeline.names import scrub, secret_values
from app.prompting import (
    REVIEW_SCHEMA, AssembledPrompt, PromptError, assemble, build_values, format_feedback, parse_review,
    split_approval_lead,
)
from app.prompting.skeleton import SKELETON_MODULES

REVIEW_MAX_TOKENS = 3000
DEFAULT_REWRITE_ROUNDS = 1
MAX_REWRITE_ROUNDS = 3
DEFAULT_MAX_TOKENS = 4096

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*[ \t]*\n(?P<body>.*?)\n```\s*$", re.S)
# AI가 '[확인 필요: …]'를 표식 괄호로 쓴 꼴(〔확인 필요: 발표자〕). 표식으로 읽히지도, 확인 필요 검사에 잡히지도 않아
# 그대로 내보내졌다(종단 확인 2026-11-16, 시나리오). 대괄호 꼴로 바로잡는다.
_BRACKET_CHECK_RE = re.compile(r"〔\s*(확인\s*필요[^〔〕\n]*)〕")
_VENUE_LINE = {"purpose": re.compile(r"^\s*□?\s*사용\s*목적\s*[:：]\s*(?P<v>.+?)\s*$"),
               "content": re.compile(r"^\s*□?\s*사용\s*내용\s*[:：]\s*(?P<v>.+?)\s*$")}
_BOUNDARY_PAIR = "경계 주석 짝"


class PipelineError(Exception):
    """작업을 받기 전에 막는 입력 오류(422). code는 ErrorBody.code."""

    def __init__(self, message: str, code: str = "invalid", status: int = 422, detail: Any = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.detail = detail


# ---- 공급자 ------------------------------------------------------------------------

def resolve_provider(settings: Settings, module_id: str) -> tuple[Settings, ProviderConfig]:
    """이 생성에 쓸 (라우터에 넘길 설정, 공급자). 모듈별 지정 또는 전역 기본 공급자."""
    try:
        config = llm_router.resolve(settings, module_id)
    except ProviderError as e:
        raise PipelineError(str(e), code="provider") from e
    return settings, config


def rewrite_limit(req_rounds: int | None, config: ProviderConfig) -> int:
    """재작성 상한: 요청 값 → 공급자 설정 options.rewrite_rounds → 1. 0~3으로 자른다."""
    raw: Any = req_rounds if req_rounds is not None else config.options.get("rewrite_rounds", DEFAULT_REWRITE_ROUNDS)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = DEFAULT_REWRITE_ROUNDS
    return max(0, min(MAX_REWRITE_ROUNDS, n))


# ---- 준비 --------------------------------------------------------------------------

# 진행 표시의 part 이름(7단계 — AI part가 둘인 모듈만 앞에 붙인다)
PART_LABELS = {ds.MAIN: "상세", "summary": "1장 요약", "approval_body": "기안 본문"}


@dataclass
class PartPrep:
    """AI가 쓰는 part 하나의 지침(7단계 P-10, 질문 7-1). 1~6단계 문서는 main 하나."""
    part: str
    key: str                            # 지침·골격 열쇠(context.prompt_key)
    values: dict[str, str]
    sections: set[str]
    draft_prompt: AssembledPrompt
    prose_hashes: dict[str, str] = field(default_factory=dict)   # '@fact:*' — 지침 값에 쓴 사실 부분(part별)


@dataclass
class Prepared:
    ctx: DocContext
    request: GenerateRequest
    settings: Settings                  # 라우터에 넘길 설정
    provider: ProviderConfig | None     # None = AI 호출 없음(예산표 문서)
    snapshot: ds.Snapshot
    values: dict[str, str] = field(default_factory=dict)
    sections: set[str] = field(default_factory=set)
    draft_prompt: AssembledPrompt | None = None
    secrets: list[str] = field(default_factory=list)     # 재작성 지시의 검사 문구에서 지울 값(names.scrub — 품질 장치)
    rewrite_rounds: int = 0
    # ---- 7단계 P-10(질문 7-1) ----
    # AI가 쓸 part를 차례대로(main → summary). 1~6단계 문서는 main 하나(values·sections·draft_prompt와 같은 것)
    parts: list[PartPrep] = field(default_factory=list)
    # 코드가 짓는 부속 part(계획서·결과보고 기안 본문). 계획서는 main 초안의 기안 전문을 쓴다
    code_parts: list[str] = field(default_factory=list)
    include_main: bool = True           # False = main을 만들지 않음(part='summary' 다시 만들기, 상세를 끈 프로필)

    @property
    def module_id(self) -> str:
        return self.ctx.module_id

    @property
    def multi_part(self) -> bool:
        """AI part가 둘 이상일 수 있는 모듈(결과보고) — 진행 표시에 part 이름을 붙인다."""
        return self.ctx.module_id in ds.AI_PARTS

    @property
    def uses_ai(self) -> bool:
        return self.provider is not None


def venue_extra(ctx: DocContext) -> dict[str, object]:
    """장소 확보 지침의 extra 값(venue_submit_to·venue_deadline·venue_via, I 단위 venue_rules)."""
    rule = venue_rule(ctx.event, ctx.inputs, ctx.options.venue_rules_extra, ctx.holiday_set)  # type: ignore[arg-type]
    submit = "[확인 필요: 관리부서]" if rule.needs_manager_check else rule.submit_to
    return {"venue_submit_to": submit, "venue_deadline": rule.deadline, "venue_via": rule.via_text}


# GenerateRequest.part를 받는 모듈(AI가 쓰는 part가 둘 — main·summary, 질문 7-1)
PART_GENERATE_MODULES: frozenset[str] = frozenset({"report"})


def enabled_parts(ctx: DocContext) -> list[str]:
    """이 행사에서 켠 part(7단계 결과보고 — ReportInputs.effective_parts, 질문 7). 1~6단계 문서는 main + 모듈 부속."""
    mid = ctx.module_id
    if mid not in ds.AI_PARTS:
        return [ds.MAIN] + [p for p, mods in ds.PART_MODULES.items() if mid in mods]
    fn = ext.lookup(ext.PARTS, mid)
    if fn is not None:
        got = list(fn(ctx))
    else:
        eff = getattr(ctx.inputs, "effective_parts", None)
        got = list(eff()) if callable(eff) else list(ds.ai_parts(mid))
    return [p for p in dict.fromkeys(got) if p == ds.MAIN or mid in ds.PART_MODULES.get(p, set())]


def plan_parts(ctx: DocContext, request: GenerateRequest) -> tuple[list[str], list[str]]:
    """(AI part 차례, 코드 part). part를 주면 그 AI part 하나만(다른 part 원고·meta는 그대로 — 3-1-5)."""
    mid = ctx.module_id
    ai_order = ds.ai_parts(mid)
    if request.part is not None:
        if request.part not in ai_order:
            raise PipelineError(f"이 문서에는 AI가 쓰는 '{request.part}' 부분이 없습니다")
        return [request.part], []
    on = enabled_parts(ctx)
    ai = [p for p in ai_order if p in on]
    code = [p for p in on if p not in ai_order]
    if not ai and not code:
        raise PipelineError("켠 부분이 없습니다 — 문서별 입력에서 만들 부분을 하나 이상 고르세요")
    return ai, code


def fact_prose(ctx: DocContext, part: str) -> dict[str, str]:
    """지침 값에 쓴 사실 부분의 해시('@fact:*', 2-2 4항). 사실 묶음이 없는 모듈은 빈 dict."""
    fn = ext.lookup(ext.FACT_PROSE, ctx.module_id)
    if fn is None or ctx.report_facts is None:
        return {}
    return dict(fn(ctx.report_facts, part))


def missing_labels(fields: list[str]) -> list[str]:
    """빈 필수 칸의 화면 이름(장소·일시 등). 'venue.name' 같은 내부 칸 이름은 보여 주지 않는다."""
    from app.events.artifacts import FIELD_LABELS
    return list(dict.fromkeys(FIELD_LABELS.get(f, FIELD_LABELS.get(f.split(".")[0], "기타 기본정보")) for f in fields))


def missing_text(fields: list[str]) -> str:
    return ("필수 기본정보가 비어 있습니다: " + ", ".join(missing_labels(fields))
            + " — 행사 화면 오른쪽 위 [기본정보 수정]에서 채운 뒤 다시 만드세요.")


def prepare(ctx: DocContext, request: GenerateRequest) -> Prepared:
    """입력을 검사하고 초안 지침을 조립한다. 막을 일이면 PipelineError."""
    mid = ctx.module_id
    # 7단계: part 지정 생성은 AI part가 둘인 결과보고만(docs/stage7-design.md 3-1-5)
    if request.part is not None and mid not in PART_GENERATE_MODULES:
        raise PipelineError("이 문서는 부분(part)별로 다시 만들 수 없습니다")
    missing = ds.missing_requires(ctx.event, mid)
    if missing:
        raise PipelineError(missing_text(missing), detail=missing)
    snapshot = ds.take_snapshot(ctx.event, ctx.folder, mid)
    if mid == "budget_table":   # 예산표 문서는 코드가 전부 만든다(AI 호출 없음)
        return Prepared(ctx=ctx, request=request, settings=ctx.settings, provider=None, snapshot=snapshot)
    ai_parts, code_parts = plan_parts(ctx, request)
    if mid in ds.AI_PARTS and not ai_parts:
        # 결과보고: 기안 본문만 켠 경우 — AI 호출 없이 코드 part만 짓는다
        return Prepared(ctx=ctx, request=request, settings=ctx.settings, provider=None, snapshot=snapshot,
                        code_parts=code_parts, include_main=False,
                        secrets=secret_values(ctx.event, ctx.names, ctx.settings, ctx.roster))
    settings, provider = resolve_provider(ctx.settings, mid)
    extra = venue_extra(ctx) if mid == "venue" else None
    preps: list[PartPrep] = []
    for part in ai_parts:
        key = prompt_key(mid, part)
        sections = ctx.sections(part)
        try:
            values = build_values(mid, ctx.event, ctx.inputs, options=ctx.options, related_inputs=ctx.related,
                                  milestones=ctx.milestones(), extra=extra, today=ctx.today,
                                  part=part, facts=ctx.report_facts)
            prompt = assemble(key, "draft", values, sections=sections, skeleton=ctx.skeleton_override(part),
                              bundle_guide=ctx.bundle.guide(key), extra_instruction=request.extra_instruction)
        except PromptError as e:
            raise PipelineError(str(e)) from e
        preps.append(PartPrep(part=part, key=key, values=values, sections=sections, draft_prompt=prompt,
                              prose_hashes=fact_prose(ctx, part)))
    first = preps[0]
    if ds.MAIN in ai_parts:
        main_pp = next(p for p in preps if p.part == ds.MAIN)
        if main_pp.prose_hashes:
            snapshot = snapshot.model_copy(update={"prose_hashes": {**snapshot.prose_hashes,
                                                                    **main_pp.prose_hashes}})
    rounds = rewrite_limit(request.rewrite_rounds, provider) if ctx.module.review_rewrite else 0
    return Prepared(ctx=ctx, request=request, settings=settings, provider=provider, snapshot=snapshot,
                    values=first.values, sections=first.sections, draft_prompt=first.draft_prompt,
                    secrets=secret_values(ctx.event, ctx.names, ctx.settings, ctx.roster), rewrite_rounds=rounds,
                    parts=preps, code_parts=code_parts,
                    include_main=ds.MAIN in ai_parts)


# ---- 원고 다루기 ---------------------------------------------------------------------

def clean_reply(text: str) -> str:
    """AI 답의 앞뒤 공백·코드 울타리(```markdown … ```)를 떼고, 경계 주석 꼴 글자를 지운다
    (AI가 쓴 '<!-- block:… -->'가 코드가 끼운 블록 경계로 읽히지 않게)."""
    t = (text or "").strip()
    m = _FENCE_RE.match(t)
    if m:
        t = m.group("body").strip()
    t = _BRACKET_CHECK_RE.sub(lambda m: f"[{m.group(1).strip()}]", t)
    return strip_boundaries(t).strip() + "\n"


# 공문 두문의 수신 줄. '수신자 참조'처럼 코드가 정한 값을 AI가 '시설팀장, 홍보팀장 참조'로 바꿔 쓴 일이 있다
# (종단 확인 2026-11-16, 협조 공문). 수신 줄은 지침이 아니라 코드 값이므로 생성 직후 되돌린다.
_RECIPIENT_LINE = re.compile(r"^(\s*)수신(?!자)[ \t]+\S.*$")
_RECIPIENT_VALUE = {"coop_letter": "recipient", "venue": "venue_recipient"}
_LETTER_HEADING = "협조 공문 초안"


# 〔소속:n〕을 같은 번호 〔내빈:n〕 바로 앞에 쓴 꼴. 내빈 표식이 소속을 이미 담아 소속이 두 번 나온다(질문 6).
# 2026-11-20 D4로 지침은 내빈 소속을 늘 그대로 싣고 〔소속:n〕 표식을 쓰라고 하지 않는다. 그래도 AI가 그 꼴을 쓰면
# 코드가 끼우는 표식(blocks.markers)이라 그대로 받으므로, 바꿔 쓴 꼴 되돌리기·겹침 줄이기는 남겨 둔다.
# 사이에 조사 '의'나 한 낱말(대개 직위)이 끼어도 같다:
# '〔소속:1〕 원장 〔내빈:1〕', '〔소속:1〕의 〔내빈:1〕'(적대적 검토 2026-11-17). 내빈 블록이 직위도 담는다
_AFFIL_BEFORE_GUEST = re.compile(r"〔소속:(\d{1,3})〕(?:의)?[ \t]*(?:[^\s〔〕|]{1,15}[ \t]+)?(?=〔내빈:\1〕)")
# AI가 표식을 바꿔 쓴 꼴 → 〔소속:n〕. 표 칸의 '소속:n 표식'을 그대로 옮기거나 대괄호로 쓴 경우(값 쪽 괄호가 [ ]라서)
_AFFIL_VARIANTS = re.compile(
    r"〔\s*소속\s*[:：]\s*(\d{1,3})\s*표식\s*〕"
    r"|\[\s*소속\s*[:：]\s*(\d{1,3})\s*(?:표식\s*)?\]"
    r"|(?<![〔\[:：\w])소속\s*[:：]\s*(\d{1,3})[ \t]*표식"
)


def fold_affiliation_markers(module_id: str, body: str) -> str:
    """시나리오 원고의 〔소속:n〕을 손질한다: 바꿔 쓴 꼴('[소속:n]'·'소속:n 표식')은 〔소속:n〕으로 되돌리고,
    '〔소속:n〕 (직위|의) 〔내빈:n〕'은 '〔내빈:n〕'으로 줄인다."""
    if module_id != "scenario":
        return body
    body = _AFFIL_VARIANTS.sub(lambda m: f"〔소속:{m.group(1) or m.group(2) or m.group(3)}〕", body)
    return _AFFIL_BEFORE_GUEST.sub("", body)


def pin_press_head(values: dict[str, str], body: str) -> str:
    """보도자료 머리 줄('보도자료  부서 / 배포일 …')을 코드 값으로 되돌린다.

    재작성본이 머리 줄을 통째로 빠뜨린 일이 있다(종단 확인 2026-11-16 2차, 경진대회 보도자료 재작성 2회 중 1회).
    첫 제목('#') 앞의 '보도자료'로 시작하는 줄은 코드 값으로 바꾸고, 없으면 맨 앞에 넣는다.
    """
    want = values.get("press_head", "")
    if not want:
        return body
    lines = body.split("\n")
    for i, line in enumerate(lines):
        if line.lstrip().startswith("#"):
            break
        if line.strip().startswith("보도자료"):
            lines[i] = want
            return "\n".join(lines)
    return want + "\n\n" + body.lstrip("\n")


def pin_recipient(module_id: str, values: dict[str, str], body: str) -> str:
    """공문 두문의 '수신' 줄을 지침 값(values)으로 되돌린다. 장소 확보는 '협조 공문 초안' 구획 안의 줄만 본다.
    보도자료는 수신 줄 대신 머리 줄을 되돌린다(pin_press_head)."""
    if module_id == "press":
        return pin_press_head(values, body)
    want = values.get(_RECIPIENT_VALUE.get(module_id, ""), "")
    if not want:
        return body
    lines = body.split("\n")
    in_scope = module_id != "venue"
    for i, line in enumerate(lines):
        if not in_scope:
            in_scope = line.lstrip().startswith("#") and _LETTER_HEADING in line
            continue
        m = _RECIPIENT_LINE.match(line)
        if m:
            lines[i] = f"{m.group(1)}수신  {want}"
            break
    return "\n".join(lines)


def tidy_draft(module_id: str, values: dict[str, str], text: str) -> tuple[str, str | None]:
    """초안 글(AI 답 또는 바깥 Claude가 쓴 표식 원고) → (표식 원고, 계획서 기안 전문).

    정리 순서는 한곳에만 둔다: clean_reply(울타리·경계 주석 꼴 지우기) → pin_recipient(수신·머리 줄 고정)
    → fold_affiliation_markers(소속 표식 손질) → [계획서] split_approval_lead. 앱 [만들기](write_part)와
    MCP 커넥터 바깥 초안(app.pipeline.external)이 같은 함수를 부른다(docs/mcp-design.md 7-1).
    """
    body = fold_affiliation_markers(module_id, pin_recipient(module_id, values, clean_reply(text)))
    lead = None
    if module_id == "plan":
        body, lead = split_approval_lead(body)
    return body, lead


def part_blocks(ctx: DocContext, body: str) -> BuiltBlocks:
    """표식 원고에 끼울 고정 블록. 장소 확보는 원고의 '사용 목적·내용' 문장을 정리표 칸에 넣는다."""
    if ctx.module_id == "venue":
        purpose, content = venue_lines(body)
        return ctx.blocks(venue_purpose=purpose, venue_content=content)
    return ctx.blocks()


def lost_markers(before: str, after: str) -> list[str]:
    """재작성 전 원고에 있던 고정 블록 표식 중 재작성본에서 사라진 것.

    재작성 지침이 표식을 그대로 두라고 해도 AI가 표를 직접 그려 표식을 모두 잃은 일이 있다(종단 확인
    2026-11-16, 계획서: 오류는 줄었지만 코드가 블록 4개를 보충하고 AI 표가 겹쳐 남음). 오류 수만 비교하면
    받아들여지므로, 표식을 잃은 재작성본은 버리고 직전 판을 둔다.
    """
    had = {m.group(1) for m in MARKER_RE.finditer(before)}
    now = {m.group(1) for m in MARKER_RE.finditer(after)}
    return sorted(had - now)


def venue_lines(markdown: str) -> tuple[str, str]:
    """장소 확보 원고의 '□ 사용 목적: …'·'□ 사용 내용: …' 문장(정리표 칸에 넣는다)."""
    got = {"purpose": "", "content": ""}
    for line in markdown.splitlines():
        for k, pat in _VENUE_LINE.items():
            m = pat.match(line)
            if m and not got[k]:
                got[k] = m.group("v").strip()
    return got["purpose"], got["content"]


def required_blocks(ctx: DocContext, part: str = ds.MAIN):
    """빠졌을 때 보충할 필수 표식(part의 골격 기준 — 7단계 결과보고 요약은 'report_summary' 골격)."""
    key = prompt_key(ctx.module_id, part)
    if key not in SKELETON_MODULES:
        return []
    return required_from_skeleton(ctx.chosen_skeleton(part), key)


@dataclass
class Checked:
    """원고 한 판의 검사 결과(검사용 사본 기준)."""
    body: str                       # 표식 원고(AI가 쓴 글)
    copy: str                       # 블록을 끼운 검사용 사본(경계 주석 없음)
    findings: list[Finding]

    @property
    def errors(self) -> int:
        return sum(1 for f in self.findings if f.level == "오류")

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings if f.level == "주의")

    def worse_than(self, other: "Checked") -> bool:
        """오류가 늘었거나, 오류가 같고 주의가 늘었으면 더 나쁘다(2-5 규칙 3)."""
        return (self.errors, self.warnings) > (other.errors, other.warnings)


def check_copy(prep: Prepared, body: str, built: BuiltBlocks, part: str = ds.MAIN) -> Checked:
    """검사용 사본: 표식 원고를 복사해 경계 주석 없이 블록을 끼우고 모듈 검사만 돌린다(check_blocks는 겹쳐 부르지 않는다).
    7단계: part별 골격·검사 설정(sub_checks[part]), 폴더에서 읽는 허용 날짜·인원·금액(ds.ext_dates·extra_people·
    extra_amounts — 저장 검사 default_checker와 같은 값)."""
    ctx = prep.ctx
    ins = insert_blocks(body, built.blocks, required=required_blocks(ctx, part), wrap_boundaries=False)
    found = check_module_document(
        ctx.module_id, ds.normalize_for_check(ins.markdown), ctx.event, ctx.inputs, ctx.options,
        part=None if part == ds.MAIN else part,
        extra_dates=list(ctx.manual_dates) + ds.ext_dates(ctx.event, ctx.folder, ctx.module_id),
        related_inputs={**ctx.check_related, **ctx.related},
        extra_people=ds.extra_people(ctx.event, ctx.folder, ctx.module_id),
        extra_amounts=ds.extra_amounts(ctx.event, ctx.folder, ctx.module_id))
    if part == ds.MAIN:
        # 내빈 역할·'님' 검사는 표식이 남은 원고(body)에서만 할 수 있다(사본은 표식이 이름으로 바뀜).
        # 줄 번호는 표식 원고 기준이라 사본과 다를 수 있다 — 이 값은 재작성 판단(주의 수)에만 쓴다.
        found += marker_findings(ctx.module_id, body, ctx.inputs)
    # 7단계 결과보고 전용 검사(5-1, pipeline.ext.CHECKS) — 표식 원고(body)로: 블록 안 숫자는 서술이 아니다
    found += ds.module_findings(ctx.event, ctx.folder, ctx.module_id, part, body, ctx.inputs)
    return Checked(body=body, copy=ins.markdown, findings=list(ins.findings) + found)


@dataclass
class Final:
    markdown: str
    findings: list[Finding]
    block_hashes: dict[str, str]
    supplemented: list[str] = field(default_factory=list)   # 원고에 없어 코드가 보충한 필수 표식
    inserted: list[str] = field(default_factory=list)       # 끼운 표식


def finalize(prep: Prepared, body: str, built: BuiltBlocks, part: str = ds.MAIN) -> Final:
    """고정 블록을 경계 주석과 함께 끼운 최종 원고와 그 대조 결과.

    대조 결과 = 저장 경로와 같은 검사(ds.run_check — 줄 번호가 최종 원고와 맞는다) + 끼우기 결과(보충 '주의'·
    자리 없음 '오류') + 블록 입력 부족 '주의' + 경계 주석 짝 '주의'(check_blocks에서 그 종류만).
    """
    ctx = prep.ctx
    ins = insert_blocks(body, built.blocks, required=required_blocks(ctx, part), wrap_boundaries=True)
    md = ins.markdown
    found = ds.run_check(ctx.event, ctx.folder, ctx.module_id, part, md)
    pairs = [f for f in check_blocks(md) if f.level == "주의" and _BOUNDARY_PAIR in f.message]
    notes = [f for f in built.findings if _note_applies(f, ins.inserted)]
    return Final(markdown=md, findings=list(ins.findings) + notes + pairs + found,
                 block_hashes=dict(ins.block_hashes), supplemented=list(ins.supplemented),
                 inserted=list(ins.inserted))


# 블록 입력 부족 '주의' 중 특정 블록에 딸린 것 — 그 블록을 골격이 쓰지 않으면(값 줄을 지침이 채움) 뺀다.
# 예: 협조 공문 골격은 '관련' 줄을 자리표시자로 채우므로 〔관련〕 블록 주의는 맞지 않는다('[확인 필요]' 주의가 대신 뜬다)
_NOTE_BLOCKS = {"'관련' 줄": "관련"}


def _note_applies(f: Finding, inserted: list[str]) -> bool:
    for words, key in _NOTE_BLOCKS.items():
        if words in f.message and key not in inserted:
            return False
    return True


def code_errors(prep: Prepared, checked: Checked) -> list[str]:
    """재작성 지시에 넣을 코드 검사 '오류' 문구. 블록 안 값(이름·연락처)은 지우고 위치만 남긴다."""
    out = []
    for f in checked.findings:
        if f.level != "오류":
            continue
        where = f"{f.line}행 " if f.line else ""
        out.append(scrub(f"{where}{f.kind}: {f.message}", prep.secrets))
    return list(dict.fromkeys(out))


# ---- AI 호출 -----------------------------------------------------------------------

Caller = Callable[[GenRequest], Awaitable[GenResult]]


@dataclass
class CallLog:
    model: str | None = None

    def add(self, res: GenResult) -> None:
        self.model = res.model or self.model


def make_caller(prep: Prepared, queue: ProviderQueue, log: CallLog) -> Caller:
    async def call(req: GenRequest) -> GenResult:
        res = await llm_router.generate(prep.settings, prep.module_id, req, queue=queue)
        log.add(res)
        return res
    return call


def _request(prep: Prepared, p: AssembledPrompt, *, temperature: float | None, max_tokens: int | None,
             json_schema: dict | None = None) -> GenRequest:
    m = prep.ctx.module
    return GenRequest(system=p.system, messages=p.messages(), json_schema=json_schema, temperature=temperature,
                      max_tokens=max_tokens or DEFAULT_MAX_TOKENS, module_id=m.id, timeout_s=m.timeout_s)


def _pp(prep: Prepared, pp: PartPrep | None) -> tuple[str, dict[str, str], set[str], AssembledPrompt | None]:
    """(지침 열쇠, 값, 구획, 초안 지침). pp가 없으면 main(1~6단계 호출 그대로)."""
    if pp is None:
        return prep.ctx.module.id, prep.values, prep.sections, prep.draft_prompt
    return pp.key, pp.values, pp.sections, pp.draft_prompt


def with_references(prep: Prepared, p: AssembledPrompt) -> AssembledPrompt:
    """행사 폴더 참고 자료(docs/event-import-design.md 4-2)를 user 끝에 붙인다. 없으면 p 그대로(바이트 단위로 같다).
    초안·재작성 요청에서만 부른다 — 검토는 행사 사실만 본다."""
    refs = getattr(prep.ctx, "references", None)
    if not refs:
        return p
    from app.importer.references import render_block
    return dataclasses.replace(p, user=p.user + "\n\n" + render_block(refs))


def draft_request(prep: Prepared, pp: PartPrep | None = None) -> GenRequest:
    m = prep.ctx.module
    _, _, _, prompt = _pp(prep, pp)
    assert prompt is not None
    return _request(prep, with_references(prep, prompt), temperature=m.temperature, max_tokens=m.max_tokens)


def review_request(prep: Prepared, body: str, pp: PartPrep | None = None) -> GenRequest:
    m = prep.ctx.module
    key, values, sections, _ = _pp(prep, pp)
    p = assemble(key, "review", {**values, "draft": body}, sections=sections)
    return _request(prep, p, temperature=m.review_temperature, max_tokens=REVIEW_MAX_TOKENS,
                    json_schema=REVIEW_SCHEMA)


def rewrite_request(prep: Prepared, body: str, feedback: str, pp: PartPrep | None = None) -> GenRequest:
    m = prep.ctx.module
    key, values, sections, _ = _pp(prep, pp)
    p = assemble(key, "rewrite", {**values, "draft": body, "feedback": feedback}, sections=sections,
                 bundle_guide=prep.ctx.bundle.guide(key), extra_instruction=prep.request.extra_instruction)
    temp = m.rewrite_temperature if m.rewrite_temperature is not None else m.temperature
    return _request(prep, with_references(prep, p), temperature=temp, max_tokens=m.max_tokens)


# ---- 결과 -------------------------------------------------------------------------

@dataclass
class Outcome:
    """작업 결과(JobManager.result). 화면은 JobView.generation_id로 문서를 다시 읽는다."""
    generation_id: str
    adopted: bool
    kept_parts: list[str]
    rejected_generation_id: str | None = None
    review_failed: bool = False
    rewrite_rounds: int = 0
    adopted_parts: list[str] = field(default_factory=list)   # 7단계: 현재본이 된 part(main·summary·approval_body)
    reviewed: bool = False              # 바깥 초안(external)에 앱 검토·재작성을 돌렸는지
    first_created: bool = False         # 이 커밋으로 문서가 처음 생겼는지


@dataclass
class ExternalSource:
    """바깥 Claude(MCP 커넥터)가 쓴 표식 원고(docs/mcp-design.md 7-1·12장). run(external=)에 넘긴다.

    초안 AI 호출 대신 이 글을 초안으로 쓰고, 정리·블록·검사·검토·재작성·저장은 앱 [만들기]와 같은 함수를 탄다.
    저장은 adopt='never'(첫 생성만 현재본), 생성 기록 kind는 'external'."""
    markdown: dict[str, str]                 # part → 표식 원고(1차는 main 하나)
    note: str = ""
    author: str = "external:claude-mcp"


# ---- 본문 --------------------------------------------------------------------------

@dataclass
class PartWritten:
    """AI part 하나를 쓴 결과(초안 → 대조 → 검토 → 재작성 → 다시 대조)."""
    part: str
    body: str
    built: BuiltBlocks
    review: list[ReviewNote] = field(default_factory=list)
    review_failed: bool = False
    rounds: int = 0
    rejected: Checked | None = None
    lead: str | None = None             # 계획서 기안 전문(초안 끝 〔기안 전문〕 줄)


def _label(prep: Prepared, part: str, text: str) -> str:
    return f"{PART_LABELS.get(part, part)} — {text}" if prep.multi_part else text


async def write_part(prep: Prepared, pp: PartPrep, job: JobContext, call: Caller | None, *,
                     given: str | None = None) -> PartWritten:
    """AI part 하나: 초안 → 검사용 사본 대조 → [서술 문서] 검토 → 재작성(상한) → 다시 대조. 더 나쁘면 버린다.

    given을 주면 초안을 AI에게 받지 않고 그 글(바깥 Claude가 쓴 표식 원고, docs/mcp-design.md 12장 4)을 초안으로
    쓴다. 그 뒤 정리·검사·검토·재작성은 앱 [만들기]와 같다. 검토하지 않는 모듈이면 call이 없어도 된다.
    """
    ctx = prep.ctx
    mid = ctx.module_id
    part = pp.part
    out = PartWritten(part=part, body="", built=BuiltBlocks(blocks={}))
    if given is None:
        assert call is not None
        job.set_state("drafting", _label(prep, part, "초안 쓰는 중"))
        res = await call(draft_request(prep, pp))
        text = res.text
    else:
        text = given
    body, out.lead = tidy_draft(mid, pp.values, text)
    built = part_blocks(ctx, body)
    out.built = built
    job.set_state("checking", _label(prep, part, "검사하는 중"))
    current = await asyncio.to_thread(check_copy, prep, body, built, part)

    if ctx.module.review_rewrite and call is not None:
        limit = max(1, prep.rewrite_rounds)
        for n in range(1, limit + 1):
            job.set_state("reviewing", _label(prep, part, f"검토하는 중 {n}/{limit}"))
            try:
                rres = await call(review_request(prep, current.body, pp))
                result = parse_review(rres.parsed if rres.parsed is not None else rres.text)
            except ProviderError:
                result = None      # 검토 응답을 받지 못함(잘림·형식 틀림) → 검토 실패, 재작성 안 함
            if result is None:
                out.review_failed = True
                break
            out.review = list(result.feedback)
            errors = code_errors(prep, current)
            if (result.approved and not errors) or n > prep.rewrite_rounds:
                break
            job.set_state("rewriting", _label(prep, part, f"검토 후 다시 쓰는 중 {n}/{prep.rewrite_rounds}"))
            feedback = format_feedback(result.feedback if not result.approved else
                                       [x for x in result.feedback if x.severity == "고칠 것"], errors)
            wres = await call(rewrite_request(prep, current.body, feedback, pp))
            new_body, _ = tidy_draft(mid, pp.values, wres.text)   # 계획서 기안 전문은 초안 것을 쓴다(검토·재작성 밖)
            out.rounds = n
            job.set_state("checking", _label(prep, part, "다시 쓴 원고 검사하는 중"))
            checked = await asyncio.to_thread(check_copy, prep, new_body, built, part)
            if checked.worse_than(current) or lost_markers(current.body, new_body):
                out.rejected = checked     # 더 나쁘면 버리고 직전 판을 둔다(재작성본은 생성 기록에 남김)
                break
            current = checked
    out.body = current.body
    return out


async def run(prep: Prepared, job: JobContext, queue: ProviderQueue, *,
              store=None, event_id: str | None = None, external: ExternalSource | None = None) -> Outcome:
    """JobManager에 넘기는 작업 본문. store·event_id를 주면 처음 만들 때 일정 업무를 '진행 중'으로 올린다.

    7단계(질문 7-1): AI part가 둘인 모듈(결과보고)은 한 작업 안에서 켜진 part를 main → summary 차례로 쓰고,
    코드 part(기안 본문)는 마지막에 짓는다. 한 번에 커밋한다(part='summary'면 그 part만 — main 원고·meta 그대로).

    external(MCP 커넥터 바깥 초안)을 주면 초안 AI 호출만 건너뛰고 그 원고로 나머지 단계를 똑같이 밟는다.
    현재본은 바꾸지 않는다(첫 생성 예외). 일정 '진행 중'·장소 할 일은 현재본이 새로 생긴 때만 넣는다.
    """
    ctx = prep.ctx
    mid = ctx.module_id
    log = CallLog()
    # 읽는 문서(reads_artifacts)의 해시는 선행 작업을 기다린 뒤 지금 다시 잡는다(7-4). 준비 때 잡으면 '6종 모두
    # 만들기'에서 계획서·예산표가 생기기 전 값('')이 남아 끝나자마자 '계획서(안) 바뀜'이 붙는다.
    # 필드·입력 해시와 검사 지문은 지침을 조립한 준비 때 값을 그대로 둔다(그 뒤 바뀐 입력은 바뀜으로 보여야 한다).
    snapshot = await asyncio.to_thread(refresh_artifact_hashes, prep)

    written: dict[str, PartWritten] = {}
    reviewed = False
    if external is not None:
        if not prep.uses_ai:
            raise PipelineError("이 문서는 바깥 초안을 받지 않습니다")
        reviewed = bool(ctx.module.review_rewrite)
        call = make_caller(prep, queue, log) if reviewed else None
        job.set_state("checking", "바깥 초안 검사하는 중")
        for pp in prep.parts:
            if pp.part in external.markdown:
                written[pp.part] = await write_part(prep, pp, job, call, given=external.markdown[pp.part])
        job.release_slot()
    elif mid == "budget_table" and not prep.uses_ai:
        job.set_state("checking", "예산표 만드는 중")
        written[ds.MAIN] = PartWritten(part=ds.MAIN, body=code_body(ctx), built=ctx.blocks())
    elif prep.uses_ai:
        call = make_caller(prep, queue, log)
        for pp in prep.parts:
            written[pp.part] = await write_part(prep, pp, job, call)
        job.release_slot()

    job.set_step("저장하는 중")
    main = written.get(ds.MAIN)
    final = await asyncio.to_thread(finalize, prep, main.body, main.built) if main is not None else None
    parts: dict[str, str] = {}
    part_findings: dict[str, list[Finding]] = {}
    part_meta: dict[str, ds.PartMeta] = {}
    finals: dict[str, Final] = {}
    for part, w in written.items():
        if part == ds.MAIN:
            continue
        f = await asyncio.to_thread(finalize, prep, w.body, w.built, part)
        finals[part] = f
        parts[part] = f.markdown
        part_findings[part] = f.findings
        pp = next(x for x in prep.parts if x.part == part)
        part_meta[part] = ds.PartMeta(
            field_hashes=dict(snapshot.field_hashes), artifact_hashes=dict(snapshot.artifact_hashes),
            prose_hashes={**prep.snapshot.prose_hashes, **pp.prose_hashes}, block_hashes=dict(f.block_hashes),
            review=w.review, review_failed=w.review_failed, rewrite_rounds=w.rounds,
            rejected_rewrite=w.rejected is not None)
    for part in prep.code_parts:
        text = await asyncio.to_thread(code_part_text, prep, part, main.lead if main is not None else None)
        if text is None:
            continue
        parts[part] = text
        part_findings[part] = await asyncio.to_thread(ds.run_check, ctx.event, ctx.folder, mid, part, text)
    if main is None and not parts:
        raise PipelineError("만들 부분이 없습니다", code="invalid")
    head = main or next(iter(written.values()), None)
    info = record_info(prep, job, log, review=head.review if head else [],
                       review_failed=head.review_failed if head else False,
                       rounds=head.rounds if head else 0,
                       rejected=bool(head and head.rejected is not None))
    kind = "ai" if prep.uses_ai else "code"
    if external is not None:
        kind = "external"
        info = {**info, "author": external.author, "note": external.note}
        if not reviewed:   # 검토하지 않았으면 앱 공급자는 이 원고에 손대지 않았다
            info.update(provider_id=None, model=None, temperature=None)
    draft = ds.GenerationDraft(markdown=final.markdown if final else "", parts=parts,
                               findings=final.findings if final else [], part_findings=part_findings,
                               block_hashes=final.block_hashes if final else {}, snapshot=snapshot, info=info,
                               kind=kind, include_main=final is not None,
                               part_meta=part_meta)
    if external is not None:
        commit = await ds.commit_generation_async(ctx.event, ctx.folder, mid, draft, False, adopt="never")
    else:
        commit = await ds.commit_generation_async(ctx.event, ctx.folder, mid, draft, prep.request.replace_current)
    job.set_generation(commit.generation.id)
    rejected_id = None
    for part, w in written.items():
        if w.rejected is None:
            continue
        rej_final = await asyncio.to_thread(finalize, prep, w.rejected.body, w.built, part)
        if part == ds.MAIN:
            rej = ds.GenerationDraft(markdown=rej_final.markdown, findings=rej_final.findings,
                                     block_hashes=rej_final.block_hashes, snapshot=snapshot,
                                     info={**info, "rejected_rewrite": True, "discarded_rewrite": True, "review": []})
        else:
            rej = ds.GenerationDraft(markdown="", include_main=False, parts={part: rej_final.markdown},
                                     part_findings={part: rej_final.findings}, snapshot=snapshot,
                                     info={**info, "rejected_rewrite": True, "discarded_rewrite": True, "review": []},
                                     part_meta={part: part_meta[part].model_copy(update={
                                         "block_hashes": dict(rej_final.block_hashes), "review": [],
                                         "rejected_rewrite": True})})
        rec = await asyncio.to_thread(ds.archive_generation, ctx.event, ctx.folder, mid, rej)
        rejected_id = rejected_id or rec.id
    if store is not None and event_id is not None and (external is None or commit.adopted_parts):
        await asyncio.to_thread(after_commit, prep, store, event_id, commit.first_created)
    first = written.get(ds.MAIN) or next(iter(written.values()), None)
    return Outcome(generation_id=commit.generation.id, adopted=commit.adopted, kept_parts=commit.kept_parts,
                   rejected_generation_id=rejected_id, review_failed=any(w.review_failed for w in written.values()),
                   rewrite_rounds=first.rounds if first else 0, adopted_parts=commit.adopted_parts,
                   reviewed=reviewed, first_created=commit.first_created)


def code_body(ctx: DocContext) -> str:
    """AI 없이 코드가 전부 만드는 문서(행사 예산표)의 표식 원고. 표 다시 채우기의 재생성도 이것을 쓴다."""
    title = ctx.event.title.replace("〔", "[").replace("〕", "]")
    return f"# {title} 예산표\n\n〔표:예산〕\n"


def refresh_artifact_hashes(prep: Prepared) -> ds.Snapshot:
    """준비 때 스냅숏에서 artifact_hashes만 지금 값으로 바꾼다."""
    ctx = prep.ctx
    now = ds.take_snapshot(ctx.event, ctx.folder, ctx.module_id)
    return prep.snapshot.model_copy(update={"artifact_hashes": now.artifact_hashes})


def code_part_text(prep: Prepared, part: str, lead: str | None) -> str | None:
    """코드가 짓는 부속 part의 본문. 계획서 기안 본문은 AI 전문(lead)을 쓰고, 그 밖(결과보고 기안 본문)은 모듈 전용
    패키지가 pipeline.ext.CODE_PARTS[(모듈, part)]에 등록한 함수가 짓는다. 등록이 없으면 None(만들지 않음)."""
    if part == "approval_body" and prep.module_id == "plan":
        return approval_doc(prep, lead)
    fn = ext.lookup(ext.CODE_PARTS, (prep.module_id, part))
    return fn(prep.ctx) if fn is not None else None


def approval_doc(prep: Prepared, lead: str | None) -> str:
    """계획서 부속: 내부결재 기안 본문. 코드가 사실·재원 줄을 채우고 AI는 전문 1문장만 쓴다."""
    ctx = prep.ctx
    plan_in = ctx.inputs if isinstance(ctx.inputs, PlanInputs) else PlanInputs()
    budget_in = ds.read_inputs(ctx.folder, "budget_table", strict=False)
    assert budget_in is None or isinstance(budget_in, BudgetInputs)
    return approval_body(ctx.event, plan_in, budget_in, intro=(lead or "").strip(), options=ctx.options,
                         end_mark=True)


def record_info(prep: Prepared, job: JobContext, log: CallLog, *, review: list[ReviewNote],
                review_failed: bool, rounds: int, rejected: bool) -> dict[str, Any]:
    p = prep.provider
    m = prep.ctx.module
    return {
        "provider_id": p.id if p else None,
        "model": (log.model or (p.model if p else None)) if p else None,
        "temperature": m.temperature if p else None,
        "rewrite_rounds": rounds,
        "rejected_rewrite": rejected,
        "review": review,
        "review_failed": review_failed,
        "bundle_id": prep.ctx.bundle.id,
        "bundle_sha256": prep.ctx.bundle.sha256,
        "elapsed_s": job.elapsed_s,
        "queue_wait_s": job.queue_wait_s,
        "llm_s": job.llm_s,
    }


def after_commit(prep: Prepared, store, event_id: str, first_created: bool) -> None:
    """저장 뒤 부수 효과: 처음 만들면 일정 업무 '진행 중', 장소 관리부서 확인 할 일."""
    ctx = prep.ctx
    if first_created:
        try:
            ds.mark_tasks_in_progress(store, event_id, ctx.module_id)
        except Exception:   # noqa: BLE001 — 문서는 이미 저장됐다. 일정 쪽 실패로 작업을 실패시키지 않는다
            pass
    if ctx.module_id == "venue":
        try:
            add_manager_check_task(prep, store, event_id)
        except Exception:   # noqa: BLE001
            pass


def add_manager_check_task(prep: Prepared, store, event_id: str) -> bool:
    """규정·등록값이 없는 시설이면 일정표에 '관리부서 확인' 할 일을 넣는다(3-4). 이미 있으면 그대로."""
    ctx = prep.ctx
    rule = venue_rule(ctx.event, ctx.inputs, ctx.options.venue_rules_extra, ctx.holiday_set)  # type: ignore[arg-type]
    task = manager_check_task(rule, ctx.event.start_date)
    if task is None:
        return False
    with store.schedule_lock(event_id):
        sf: ScheduleFile = store.read_schedule(event_id)
        if any(c.key == task.key for c in sf.custom):
            return False
        sf = sf.model_copy(update={"custom": [*sf.custom, task]})
        store.write_schedule(event_id, sf)
    return True
