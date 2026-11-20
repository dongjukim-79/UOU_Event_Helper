"""지침 조립기(2단계 D 단위, docs/stage2-design.md 2-2·3장).

지침 문장은 `app/prompts/`의 파일에 있고, 여기서는 읽고·고르고·채워서 조립만 한다.
ReportAI(github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의 기법을 참고했다:
역할·단계별 지침 파일 분리, 자리표시자 치환, 출력 골격 강제, 검토 결과 JSON 한 줄, 단계별 온도 차등.

쓰는 법(H 파이프라인):
    sections = select_sections(module_id, event, inputs, options=bundle.options, related_inputs=...)
    values = build_values(module_id, event, inputs, options=..., milestones=..., extra=...)
    p = assemble(module_id, "draft", values, sections=sections, skeleton=bundle_skeleton,
                 bundle_guide=guide_text, extra_instruction=req.extra_instruction)
    GenRequest(system=p.system, messages=p.messages(), ...)
    # 검토: assemble(m, "review", {**values, "draft": 원고}) + json_schema=REVIEW_SCHEMA → parse_review
    # 재작성: assemble(m, "rewrite", {**values, "draft": 원고, "feedback": format_feedback(notes, errors)}, ...)
"""
from app.prompting.assembler import (
    PROMO_PROMPT_MODULES, STAGES, AssembledPrompt, assemble, render_skeleton, required_values,
)
from app.prompting.review import (
    BUDGET_SUGGEST_SCHEMA, REVIEW_SCHEMA, ReviewResult, format_feedback, parse_review, split_approval_lead,
)
from app.prompting.skeleton import (
    APPROVAL_LEAD, PAGE_BREAK, SKELETON_MODULES, SkeletonError, check_skeleton, default_skeleton, markers_in,
    required_markers, skeleton_anchors, validate_skeleton,
)
from app.prompting.template import MissingPlaceholderError, PromptError, placeholders, render
from app.prompting.values import build_values, fact_table, md_table, select_sections

__all__ = [
    "APPROVAL_LEAD", "BUDGET_SUGGEST_SCHEMA", "PAGE_BREAK", "PROMO_PROMPT_MODULES", "REVIEW_SCHEMA",
    "SKELETON_MODULES", "STAGES",
    "AssembledPrompt", "MissingPlaceholderError", "PromptError", "ReviewResult", "SkeletonError",
    "assemble", "build_values", "check_skeleton", "default_skeleton", "fact_table", "format_feedback",
    "markers_in", "md_table", "parse_review", "placeholders", "render", "render_skeleton", "required_markers",
    "required_values", "select_sections", "skeleton_anchors", "split_approval_lead", "validate_skeleton",
]
