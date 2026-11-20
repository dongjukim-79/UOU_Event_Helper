"""예산 항목 제안(docs/stage2-design.md 3-2, 결정 24) — AI는 제안만 하고 사용자가 골라 event.budget에 넣는다.

- 구조화 출력(BUDGET_SUGGEST_SCHEMA)으로 받는다. 받은 값은 코드가 다시 다듬는다:
  단가 한도(묶음 unit_limits)에 항목명·비목이 없으면 단가 0 + 비고 '[확인 필요]',
  한도를 넘으면 한도로 낮추고 비고에 적는다. 이미 있는 항목 이름은 뺀다.
- 결과는 작업 결과(JobManager.result)로 두고, 화면은 GET …/budget/suggest/{job_id}로 받는다.
  저장은 사용자가 고른 항목을 기본정보 PUT(revision 확인)으로 한다 — 여기서는 저장하지 않는다.
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.contracts import BudgetSuggestion
from app.events.schema import BudgetItem
from app.jobs import JobContext
from app.llm import router as llm_router
from app.llm.base import GenRequest
from app.llm.queue import ProviderQueue
from app.pipeline.context import DocContext
from app.pipeline.generate import PipelineError, resolve_provider
from app.pipeline.names import mask_names
from app.prompting import BUDGET_SUGGEST_SCHEMA, PromptError, assemble, build_values

CHECK = "[확인 필요]"
SUGGEST_TEMPERATURE = 0.2
SUGGEST_MAX_TOKENS = 1500


class SuggestPrepared:
    def __init__(self, ctx: DocContext, request: GenRequest, settings, provider, names: list[str]):
        self.ctx = ctx
        self.request = request
        self.settings = settings
        self.provider = provider
        self.names = names


def prepare_suggest(ctx: DocContext, extra_instruction: str = "") -> SuggestPrepared:
    if not ctx.event.title:
        raise PipelineError("행사명이 비어 있습니다")
    settings, provider = resolve_provider(ctx.settings, "budget_table", False)
    try:
        values = build_values("budget_table", ctx.event, ctx.inputs, options=ctx.options)
        p = assemble("budget_table", "suggest", values, bundle_guide=ctx.bundle.guide("budget_table"),
                     extra_instruction=extra_instruction)
    except PromptError as e:
        raise PipelineError(str(e)) from e
    m = ctx.module
    req = GenRequest(system=p.system, messages=p.messages(), json_schema=BUDGET_SUGGEST_SCHEMA,
                     temperature=m.temperature if m.temperature is not None else SUGGEST_TEMPERATURE,
                     max_tokens=m.max_tokens or SUGGEST_MAX_TOKENS, module_id="budget_table")
    return SuggestPrepared(ctx, req, settings, provider, mask_names(ctx.event, ctx.names, ctx.roster))


def _limit_for(item: BudgetItem, limits: dict[str, int]) -> int | None:
    if item.name in limits:
        return limits[item.name]
    if item.category and item.category in limits:
        return limits[item.category]
    return None


def _with_note(note: str, add: str) -> str:
    note = note.strip()
    if add in note:
        return note
    return f"{note} {add}".strip()


def tidy(raw: Any, existing: list[BudgetItem], limits: dict[str, int]) -> BudgetSuggestion:
    """AI 제안을 규칙대로 다듬는다. 읽을 수 없는 항목은 버린다."""
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    have = {i.name.strip() for i in existing}
    items: list[BudgetItem] = []
    for it in data.get("items") or []:
        if not isinstance(it, dict):
            continue
        try:
            item = BudgetItem.model_validate({
                "name": str(it.get("name", "")).strip(),
                "unit_price": max(0, int(it.get("unit_price") or 0)),
                "quantity": max(0, int(it.get("quantity") or 0)),
                "unit": str(it.get("unit") or ""), "note": str(it.get("note") or ""),
                "category": str(it.get("category") or ""), "basis": str(it.get("basis") or ""),
            })
        except (ValidationError, TypeError, ValueError):
            continue
        if not item.name or item.name in have:
            continue
        limit = _limit_for(item, limits)
        if limit is None:
            item = item.model_copy(update={"unit_price": 0, "note": _with_note(item.note, CHECK)})
        elif item.unit_price > limit:
            item = item.model_copy(update={"unit_price": limit,
                                           "note": _with_note(item.note, f"(1인당 한도 {limit:,}원으로 맞춤)")})
        have.add(item.name)
        items.append(item)
    return BudgetSuggestion(items=items, rationale=str(data.get("rationale") or "")[:300])


async def run_suggest(prep: SuggestPrepared, job: JobContext, queue: ProviderQueue) -> BudgetSuggestion:
    job.set_state("drafting", "예산 항목 제안 받는 중")
    res = await llm_router.generate(prep.settings, "budget_table", prep.request, names=prep.names, queue=queue)
    job.release_slot()
    job.set_state("checking", "제안 다듬는 중")
    return tidy(res.parsed if res.parsed is not None else res.text, prep.ctx.event.budget.items,
                prep.ctx.options.unit_limits)
