"""표 다시 채우기(docs/stage2-design.md 2-7) — 사용자가 고친 원고에서 고정 블록만 지금 값으로 다시 끼운다.

- 경계 주석 사이만 바꾸고 다른 글자는 건드리지 않는다(blocks.refill).
- 경계 주석이 사라졌거나 짝이 깨졌으면 거부하고 이유를 보여 준다(RefillRefused → 422 'refill_refused').
- 블록 안을 사용자가 고쳤으면(주석 sha와 다름) confirm=True일 때만 덮어쓴다. 아니면 저장하지 않고 needs_confirm.
- 저장은 사용자 저장과 같은 길(ds.save_doc: base 해시 비교 → 409 doc_conflict, 검사)로 한다.

다시 채운 뒤의 바뀜 표시(결정 — 2-7 "표시만 하고 자동으로 다시 만들지 않는다"):
- 고정 블록 오래됨: 다시 끼운 블록의 원천 해시(meta.block_hashes)를 새 값으로 바꿔 끈다.
- 기본정보 바뀜: 바뀐 곳이 고정 블록에만 나오는 필드만 끈다. 같은 필드가 AI 서술에도 들어갔으면(행사명·일시·
  예산 합계·진행 순서 제목 등) 블록만 새 값이 되고 서술은 옛 값이므로 남긴다. 가림은 생성 때 적어 둔
  prose_hashes(필드 중 AI 지침에 나간 부분의 해시)가 지금과 같은지로 한다. 옛 meta(prose_hashes 없음)는 끄지 않는다.
- 문서별 입력 바뀜: 같은 방식으로 가린다. 바뀐 입력이 코드가 넣는 블록·기안 본문에만 쓰이면(계획서 운영기간·
  주요내용, 협조 공문이 읽는 장소 확보 입력 중 장비 요청 밖) 끄고, AI 지침에 나간 입력이면 남긴다
  (근거 표는 ds.inputs_prose_hashes 위 주석). 옛 meta(입력의 prose_hashes 없음)는 끄지 않는다.
- 앞선 산출물·양식 묶음 바뀜: AI 서술에도 쓰이므로 남긴다. 7단계 '산출물 바뀜 해소'(docs/stage7-design.md 1-3·2-2
  4항, 질문 16): 사실 묶음을 쓰는 모듈(결과보고)은 산출물 값 중 AI 지침에 간 부분을 prose 해시 '@fact:*'로 적어 둔다.
  바뀐 산출물(과 '@roster')에 대응하는 '@fact:*'가 생성 때와 같으면(값이 표에만 쓰였으면) 다시 채운 뒤 그 산출물
  해시·'@roster'를 지금 값으로 바꿔 끈다. '@fact:*'가 다르면(서술도 낡음) 남긴다. '@fact:*'가 없는 옛 meta는 끄지 않는다.
- 7단계 part: 결과보고 1장 요약(part 'summary')은 자기 원고(summary.md)의 블록을 다시 채우고 그 part의 판정 근거
  (meta.parts['summary'])에 적는다. 결과보고 기안 본문(코드 part)은 등록 생성기(pipeline.ext.CODE_PARTS)로 다시 짓는다.
- 직접 고침: 고치지 않은 생성본을 다시 채운 원고는 '직접 고침'으로 보지 않는다(meta.refilled_sha256).
- 행사 예산표(AI 없이 코드가 전부 만드는 문서)를 고치지 않았으면 다시 채우기 = 다시 만들기다. 새 생성본(kind
  'code')으로 저장해 모든 바뀜(제목 줄의 행사명·양식 묶음 포함)이 사라진다. 고쳤으면 다른 문서와 같이 블록만 바꾼다.
- 계획서의 내부결재 기안 본문(part 'approval_body')은 경계 주석이 없는 평문이다. AI가 쓴 전문 1문장('- 아 래 -'
  앞)을 그대로 두고 나머지 줄을 코드가 지금 값으로 다시 만든다. 사용자가 전문 밖 줄을 고쳤으면 확인을 받는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.blocks import RefillRefused, refill
from app.blocks.generators import approval_body
from app.changes import doc as changes_doc
from app.contracts import BudgetInputs, GenerateRequest, PlanInputs
from app.docs import store as ds
from app.pipeline import ext
from app.pipeline.context import DocContext
from app.pipeline.generate import Prepared, code_body, finalize, venue_lines

APPROVAL = "approval_body"
LEAD_MARK = "  - 아 래 -"
CODE_MODULES = {"budget_table"}          # AI 없이 코드가 전부 만드는 문서


@dataclass
class RefillOutcome:
    saved: bool
    replaced: list[str] = field(default_factory=list)
    needs_confirm: list[str] = field(default_factory=list)    # 블록 key, 기안 본문이면 'approval_body'
    orphaned: list[str] = field(default_factory=list)
    not_in_document: list[str] = field(default_factory=list)
    first_created: bool = False
    regenerated: bool = False            # 코드 문서를 새 생성본(kind 'code')으로 다시 만들었는지
    generation_id: str | None = None     # 그때의 생성본 id
    parts_saved: list[str] = field(default_factory=list)      # main 밖에서 바꿔 저장한 part('approval_body')
    cleared_fields: list[str] = field(default_factory=list)   # '기본정보 바뀜'을 끈 필드 경로
    cleared_artifacts: list[str] = field(default_factory=list)   # 7단계: '산출물 바뀜'을 끈 산출물 id('@roster' 포함)


# ---- 바뀜 해소 ------------------------------------------------------------------------
#
# 무엇을 끌지는 app.changes.doc.refillable 한 곳이 정한다 — 바뀜 띠의 [표 다시 채우기] 처방과 실제로 꺼지는 키가
# 같은 함수에서 나온다(docs/changes-design.md 2장). 해시는 ctx가 읽어 둔 값(블록·기안 본문을 만든 값)으로 잰다 —
# 다시 채우는 도중 입력이 저장돼도 문서에 들어가지 않은 새 입력을 '해소됨'으로 적지 않는다.

def _split(keys: dict[str, str]) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """refillable 결과 → (필드·문서별 입력, 앞선 산출물 id → 해시, '@roster')."""
    fields, arts, roster = {}, {}, {}
    for k, v in keys.items():
        if k.startswith(changes_doc.ARTIFACT_KEY):
            arts[k[len(changes_doc.ARTIFACT_KEY):]] = v
        elif k == changes_doc.ROSTER_KEY:
            roster[k] = v
        else:
            fields[k] = v
    return fields, arts, roster


def resolvable(ctx: DocContext, meta: ds.DocMeta | None, part: str = ds.MAIN):
    """(필드·입력, 앞선 산출물, '@roster') — 끌 수 있는 것 → 지금 해시. meta는 part_view 전 전체 meta."""
    keys = changes_doc.refillable(ctx.event, ctx.folder, meta, ctx.module_id, part, inputs_data=_ctx_inputs(ctx),
                                  facts=ctx.report_facts, roster=ctx.roster)
    return _split(keys)


def _ctx_inputs(ctx: DocContext) -> dict[str, dict]:
    """ctx가 읽어 둔 문서별 입력(모듈 id → dict). 이 문서 입력 + reads_inputs."""
    data = dict(ctx.related)
    if ctx.inputs is not None:
        data[ctx.module_id] = ctx.inputs.model_dump(mode="json")
    return data


# ---- 내부결재 기안 본문 -------------------------------------------------------------------

@dataclass
class _PartPlan:
    disk: ds.DiskDoc
    text: str               # 다시 만든 본문
    clean: bool             # 다시 채우기 전 원고가 고치지 않은 생성본(또는 그 다시 채운 원고)인지
    needs_confirm: bool


def approval_lead(text: str) -> str | None:
    """기안 본문에서 AI가 쓴 전문 1문장('- 아 래 -' 앞). 그 줄이 없으면 None."""
    mark = LEAD_MARK.strip()
    for line in text.splitlines():
        if line.rstrip().endswith(mark):
            return line[: line.rfind(mark)].strip()
    return None


def _lead_line(text: str) -> int | None:
    for i, line in enumerate(text.splitlines()):
        if LEAD_MARK.strip() in line:
            return i
    return None


def _generated_part_text(ctx: DocContext, meta: ds.DocMeta | None, part: str) -> str | None:
    """지금 채택된 생성본의 part 원고(generations/<id>.<part>.md). 찾지 못하면 None."""
    want = ds.part_generated(meta, part)
    if meta is None or want is None:
        return None
    for rec in reversed(meta.generations):
        if rec.id.startswith(ds.USER_PREFIX):
            continue
        try:
            text = ds.read_generation(ctx.folder, ctx.module_id, rec.id, part)
        except ds.DocNotFound:
            continue
        if ds.sha256_text(text) == want:
            return text
    return None


def _only_lead_edited(generated: str, disk: str) -> bool:
    """사용자가 기안 본문에서 전문 줄만 고쳤는가(다른 줄은 생성본 그대로)."""
    g, d = generated.splitlines(keepends=True), disk.splitlines(keepends=True)
    gi, di = _lead_line(generated), _lead_line(disk)
    if gi is None or di is None or gi != di or len(g) != len(d):
        return False
    return all(a == b for i, (a, b) in enumerate(zip(g, d)) if i != gi)


def code_approval(ctx: DocContext, meta: ds.DocMeta | None, confirm: bool) -> _PartPlan | None:
    """7단계: 모듈 전용 생성기(pipeline.ext.CODE_PARTS)로 짓는 기안 본문(결과보고) 다시 만들기 계획.
    AI 전문이 없으므로 사용자가 고쳤고 다시 지은 본문과 다르면 확인을 받는다. 본문·생성기가 없으면 None."""
    fn = ext.lookup(ext.CODE_PARTS, (ctx.module_id, APPROVAL))
    if fn is None:
        return None
    disk = ds.read_part(ctx.folder, ctx.module_id, APPROVAL)
    if disk.sha256 is None:
        return None
    text = fn(ctx)
    clean = not ds.user_edited(meta, disk.sha256, APPROVAL)
    needs = not clean and not confirm and text != disk.text
    return _PartPlan(disk=disk, text=text, clean=clean, needs_confirm=needs)


def plan_approval(ctx: DocContext, meta: ds.DocMeta | None, confirm: bool) -> _PartPlan | None:
    """계획서 기안 본문 다시 만들기 계획. 본문이 없으면 None, 전문 줄을 찾지 못하면 RefillRefused.
    계획서 밖 모듈(결과보고)은 code_approval."""
    if ctx.module_id not in ds.PART_MODULES.get(APPROVAL, set()):
        return None
    if ctx.module_id != "plan":
        return code_approval(ctx, meta, confirm)
    disk = ds.read_part(ctx.folder, ctx.module_id, APPROVAL)
    if disk.sha256 is None:
        return None
    lead = approval_lead(disk.text)
    if lead is None:
        raise RefillRefused(["내부결재 기안 본문에서 '- 아 래 -' 줄을 찾을 수 없어 기안 본문을 다시 채울 수 없습니다"])
    plan_in = ctx.inputs if isinstance(ctx.inputs, PlanInputs) else PlanInputs()
    budget_in = ds.read_inputs(ctx.folder, "budget_table", strict=False)
    assert budget_in is None or isinstance(budget_in, BudgetInputs)
    text = approval_body(ctx.event, plan_in, budget_in, intro=lead, options=ctx.options, end_mark=True)
    clean = not ds.user_edited(meta, disk.sha256, APPROVAL)
    needs = False
    if not clean and not confirm and text != disk.text:
        generated = _generated_part_text(ctx, meta, APPROVAL)
        needs = generated is None or not _only_lead_edited(generated, disk.text)
    return _PartPlan(disk=disk, text=text, clean=clean, needs_confirm=needs)


# ---- 코드 문서(행사 예산표) 다시 만들기 ------------------------------------------------------

def _regenerate_code_doc(ctx: DocContext, meta: ds.DocMeta | None, disk: ds.DiskDoc) -> ds.CommitResult | None:
    """고치지 않은 코드 문서를 생성과 같은 길로 다시 만든다. 원고·판정 근거가 모두 그대로면 None(기록을 늘리지 않음)."""
    mid = ctx.module_id
    snapshot = ds.take_snapshot(ctx.event, ctx.folder, mid)
    prep = Prepared(ctx=ctx, request=GenerateRequest(), settings=ctx.settings, provider=None, snapshot=snapshot)
    final = finalize(prep, code_body(ctx), ctx.blocks())
    adopted = ds.adopted_generation(meta)
    same = (meta is not None and final.markdown == disk.text and meta.field_hashes == snapshot.field_hashes
            and meta.artifact_hashes == snapshot.artifact_hashes and meta.block_hashes == final.block_hashes
            and adopted is not None and adopted.bundle_sha256 == ctx.bundle.sha256)
    if same:
        return None
    draft = ds.GenerationDraft(markdown=final.markdown, findings=final.findings, block_hashes=final.block_hashes,
                               snapshot=snapshot, kind="code",
                               info={"bundle_id": ctx.bundle.id, "bundle_sha256": ctx.bundle.sha256})
    return ds.commit_generation(ctx.event, ctx.folder, mid, draft)


# ---- 본체 ---------------------------------------------------------------------------

def refill_document(ctx: DocContext, *, base_sha256: str | None, confirm: bool = False,
                    part: str = ds.MAIN) -> RefillOutcome:
    """현재본의 고정 블록을 다시 채운다. RefillRefused·DocConflict·DocNotFound를 올린다.

    part: 'main'(document.md, 기본 — 계획서·결과보고 기안 본문도 함께 다시 짓는다), 7단계 결과보고 'summary'(1장 요약만),
    'approval_body'(코드 part만 — 결과보고 기안 본문).
    """
    mid = ctx.module_id
    ds.check_part(mid, part)
    if part == APPROVAL:
        return _refill_code_part(ctx, base_sha256=base_sha256, confirm=confirm)
    if part != ds.MAIN and not ds.has_own_meta(mid, part):
        raise ds.DocNotFound(f"이 부분은 표 다시 채우기가 없습니다: {part}")
    disk = ds.read_part(ctx.folder, mid, part)
    if disk.sha256 is None:
        raise ds.DocNotFound("아직 만든 문서가 없습니다")
    if base_sha256 is not None and base_sha256 != disk.sha256:
        raise ds.DocConflict()
    meta = ds.read_meta(ctx.folder, mid, strict=True)
    view = ds.part_view(meta, part)
    expected = list(view.block_hashes) if view is not None and view.block_hashes else None
    kw = {}
    if mid == "venue":
        purpose, content = venue_lines(disk.text)
        kw = {"venue_purpose": purpose, "venue_content": content}
    built = ctx.blocks(**kw)
    result = refill(disk.text, built.blocks, expected=expected, confirm=confirm)
    approval = plan_approval(ctx, meta, confirm) if part == ds.MAIN else None
    out = RefillOutcome(saved=False, replaced=list(result.replaced), needs_confirm=list(result.needs_confirm),
                        orphaned=list(result.orphaned), not_in_document=list(result.not_in_document))
    if approval is not None and approval.needs_confirm:
        out.needs_confirm.append(APPROVAL)
    if out.needs_confirm:
        return out          # 하나라도 확인이 필요하면 아무것도 저장하지 않는다

    clean = not ds.user_edited(meta, disk.sha256, part)
    if mid in CODE_MODULES and clean:
        commit = _regenerate_code_doc(ctx, meta, disk)
        if commit is not None:
            out.saved = commit.adopted
            out.regenerated = True
            out.generation_id = commit.generation.id
            out.first_created = commit.first_created
        return out

    fields, arts, roster = resolvable(ctx, meta, part)
    new_sha = disk.sha256
    if result.changed:
        saved = ds.save_doc(ctx.event, ctx.folder, mid, result.markdown, disk.sha256, part=part)
        out.saved = True
        out.first_created = saved.first_created
        new_sha = saved.sha256
    if result.block_hashes or (clean and result.changed):
        ds.record_refill(ctx.event, ctx.folder, mid, part=part,
                         refilled_sha=new_sha if clean and result.changed else None,
                         block_hashes=result.block_hashes)

    if approval is not None and approval.text != approval.disk.text:
        saved = ds.save_doc(ctx.event, ctx.folder, mid, approval.text, approval.disk.sha256, part=APPROVAL)
        out.parts_saved.append(APPROVAL)
        if approval.clean:
            ds.record_refill(ctx.event, ctx.folder, mid, part=APPROVAL, refilled_sha=saved.sha256)
    # 바뀜 해소는 새 값이 들어갈 곳(본문 블록·기안 본문)을 모두 저장한 뒤에 적는다. 기안 본문 저장이
    # 409로 실패하면 운영기간·주요내용 같은 새 값은 어디에도 들어가지 않았으므로 바뀜 표시를 남긴다.
    if fields or roster or arts:
        ds.record_refill(ctx.event, ctx.folder, mid, part=part, field_hashes={**fields, **roster} or None,
                         artifact_hashes=arts or None)
    out.cleared_fields = sorted(fields)
    out.cleared_artifacts = sorted([*arts, *roster])
    return out


def _refill_code_part(ctx: DocContext, *, base_sha256: str | None, confirm: bool) -> RefillOutcome:
    """코드가 짓는 기안 본문만 다시 짓는다(7단계 결과보고 — 상세를 끈 프로필에서도 기안 본문을 새 값으로)."""
    mid = ctx.module_id
    meta = ds.read_meta(ctx.folder, mid, strict=True)
    plan = plan_approval(ctx, meta, confirm)
    if plan is None:
        raise ds.DocNotFound("다시 지을 기안 본문이 없습니다")
    if base_sha256 is not None and base_sha256 != plan.disk.sha256:
        raise ds.DocConflict()
    out = RefillOutcome(saved=False)
    if plan.needs_confirm:
        out.needs_confirm.append(APPROVAL)
        return out
    if plan.text != plan.disk.text:
        saved = ds.save_doc(ctx.event, ctx.folder, mid, plan.text, plan.disk.sha256, part=APPROVAL)
        out.saved = True
        out.parts_saved.append(APPROVAL)
        if plan.clean:
            ds.record_refill(ctx.event, ctx.folder, mid, part=APPROVAL, refilled_sha=saved.sha256)
    return out
