"""지침 조립기 — 단계별 시스템·사용자 메시지를 만든다(docs/stage2-design.md 2-2).

조립 순서(초안):
    common/facts.md → common/markdown.md → common/style.md(문서 문체 구획) → <모듈>/writer.md(골격 포함)
    --- 사용자 추가 지침 (덧붙임) ---  → 묶음 guide/<모듈>.md → 이번 요청 extra_instruction
검토: common/review.md → <모듈>/review.md (사용자 추가 지침은 붙이지 않는다 — '사소하면 통과' 기준을 고정, 결정 17)
재작성: common/facts.md → markdown.md → style.md → common/revise.md → <모듈>/revise.md → 사용자 추가 지침
예산 항목 제안: budget_table/suggest.md → 사용자 추가 지침

사용자는 지침 끝에 **덧붙이기만** 한다(결정 19). 묶음 골격 덮어쓰기는 절 제목·순서만 바꿀 수 있고
조립 전에 검사한다(skeleton.check_skeleton). 덧붙인 지침은 자리표시자 치환을 하지 않는다.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal

from app.blocks.markers import spec_of
from app.llm.base import Message
from app.prompting.skeleton import (
    APPROVAL_LEAD, PAGE_BREAK, SKELETON_MODULES, check_skeleton, default_skeleton, markers_in, required_markers,
)
from app.prompting.template import (
    PromptError, ValueFilter, placeholders, prompt_exists, read_prompt, render, sanitize_value, select_sections,
)
from app.prompting.values import STYLE_KEYS

Stage = Literal["draft", "review", "rewrite", "suggest"]

# 모듈별로 쓸 수 있는 단계. 검토·재작성은 결정 17의 서술 문서(계획서·협조 공문·보도자료)만.
STAGES: dict[str, frozenset[str]] = {
    "plan": frozenset({"draft", "review", "rewrite"}),
    "budget_table": frozenset({"suggest"}),
    "coop_letter": frozenset({"draft", "review", "rewrite"}),
    "venue": frozenset({"draft"}),
    "scenario": frozenset({"draft"}),
    "press": frozenset({"draft", "review", "rewrite"}),
    "notice": frozenset({"draft"}),     # 3단계 안내 문안 — 검토·재작성 없음(stage3-design 3-5)
    # 4단계 홍보물 시안(docs/stage4-design.md 7-1). 재작성 = 코드가 센 계약 위반 1회·말로 고치기 1회(결정 17 확장).
    # 표시판·슬라이드는 AI를 쓰지 않는다(질문 25·27)
    "poster": frozenset({"draft", "rewrite"}),
    "banner": frozenset({"draft", "rewrite"}),
    # 7단계 결과보고(docs/stage7-design.md 3-1-5, 결정 17): 상세(report)·1장 요약(report_summary) 각각 검토·재작성 1회
    "report": frozenset({"draft", "review", "rewrite"}),
    "report_summary": frozenset({"draft", "review", "rewrite"}),
}

# 홍보물 지침 모듈. 글 문서 지침(common/facts.md·common/markdown.md)과 사실 표를 쓰지 않고, 홍보물 껍데기 지침
# promo/shell.md + 홍보물 값 묶음(행사 성격 한 줄·사용자 문구 초안·값 길이 — 예산·사실 원문 없음, 2-6)을 쓴다.
# 지침 파일(promo/*.md, <모듈>/writer.md)과 값 묶음은 포스터(P) 갈래가 만든다
PROMO_PROMPT_MODULES = frozenset({"poster", "banner"})
PROMO_SHELL_FILE = "promo/shell.md"

# 출력 골격을 코드가 행사마다 만드는 모듈(대상군 수만큼 구획이 늘어 고정 파일로 둘 수 없다).
# build_values가 'skeleton' 값을 만들고, 조립기는 그 값을 거르개·괄호 바꿈 없이 그대로 넣는다.
# 양식 묶음 골격 덮어쓰기는 받지 않는다.
CODE_SKELETON_MODULES = ("notice",)

ADDENDUM_FILE = "common/addendum.md"

# 조립기가 채우는 자리표시자(호출자 값 묶음에 없어도 된다)
ASSEMBLER_VALUES = ("skeleton", "keep_markers")


def keep_markers_text(module_id: str, draft: str, sections: Collection[str] = ()) -> str:
    """재작성 지침의 '반드시 유지할 표식' 목록 — 기본 골격이 요구하는 표식 + 원고에 있는 표식(나온 순서, 중복 없음).

    골격 표식을 먼저 두어 원고에서 빠진 표식도 되살리게 한다(종단 확인: 협조 공문 재작성에서 〔표:협조〕를
    표로 그려 표식이 사라졌다). 〔쪽나눔〕은 원고에 있을 때만 넣는다.
    """
    want: list[str] = []
    if module_id in SKELETON_MODULES:
        want += required_markers(module_id, frozenset(sections))
    # 원고 속 표식은 표식 정의에 있는 것만(〔확인 필요〕처럼 꼴만 닮은 글은 지키라고 하지 않는다)
    want += [m for m in markers_in(draft) if spec_of(m.strip("〔〕")) is not None]
    if PAGE_BREAK in draft:
        want.append(PAGE_BREAK)
    if APPROVAL_LEAD in draft:
        want.append(APPROVAL_LEAD)
    uniq = list(dict.fromkeys(want))
    return "\n".join(f"- {m}" for m in uniq) if uniq else "- 없음"


def _promo_parts(module_id: str, stage: str) -> tuple[list[str], str, bool]:
    """홍보물(4단계) 지침 파일. facts.md·markdown.md 대신 promo/shell.md, 문체는 common/style.md만(3-1 'AI')."""
    if stage == "draft":
        return [PROMO_SHELL_FILE, "common/style.md", f"{module_id}/writer.md"], "promo/user_draft.md", True
    if stage == "rewrite":
        return [PROMO_SHELL_FILE, "common/style.md", "promo/revise.md"], "promo/user_revise.md", True
    raise PromptError(f"'{module_id}' 홍보물에는 '{stage}' 단계가 없습니다")


def _parts(module_id: str, stage: str) -> tuple[list[str], str, bool]:
    """(시스템 지침 파일들, 사용자 메시지 파일, 사용자 추가 지침을 붙이는가)."""
    if module_id in PROMO_PROMPT_MODULES:
        return _promo_parts(module_id, stage)
    if stage == "draft":
        return (["common/facts.md", "common/markdown.md", "common/style.md", f"{module_id}/writer.md"],
                "common/user_draft.md", True)
    if stage == "review":
        return ["common/review.md", f"{module_id}/review.md"], "common/user_review.md", False
    if stage == "rewrite":
        # 7단계 결과보고: 재작성 사용자 메시지에는 표 숫자가 든 사실 표 전체를 다시 넣지 않는다(질문 10) —
        # 모듈 폴더에 user_revise.md가 있으면 그것을 쓴다(결과보고는 '서술에 쓰는 사실' facts_prose만)
        user = f"{module_id}/user_revise.md" if prompt_exists(f"{module_id}/user_revise.md") else "common/user_revise.md"
        return (["common/facts.md", "common/markdown.md", "common/style.md", "common/revise.md",
                 f"{module_id}/revise.md"], user, True)
    if stage == "suggest":
        return [f"{module_id}/suggest.md"], f"{module_id}/suggest_user.md", True
    raise PromptError(f"모르는 단계입니다: {stage}")


@dataclass(frozen=True)
class AssembledPrompt:
    module_id: str
    stage: str
    system: str
    user: str
    sections: frozenset[str]

    def messages(self) -> list[Message]:
        """GenRequest.messages에 그대로 넣는 사용자 메시지 한 건."""
        return [Message(role="user", content=self.user)]


def _addendum(bundle_guide: str, extra_instruction: str, value_filter: ValueFilter | None) -> str:
    chunks = [c.strip() for c in (bundle_guide, extra_instruction) if c and c.strip()]
    if not chunks:
        return ""
    if value_filter is not None:
        chunks = [value_filter(c) for c in chunks]
    chunks = [sanitize_value(c) for c in chunks]
    return read_prompt(ADDENDUM_FILE).strip() + "\n\n" + "\n\n".join(chunks)


def render_skeleton(module_id: str, values: Mapping[str, object], sections: Collection[str] = (), *,
                    skeleton: str | None = None, value_filter: ValueFilter | None = None) -> str:
    """구획을 고르고 자리표시자를 채운 골격. skeleton(묶음 덮어쓰기)을 주면 먼저 검사한다."""
    raw = default_skeleton(module_id) if skeleton is None else skeleton
    if skeleton is not None:
        check_skeleton(module_id, skeleton)
    chosen = select_sections(raw, set(sections))
    return render(chosen, values, where=f"{module_id} 골격", value_filter=value_filter)


def assemble(module_id: str, stage: Stage, values: Mapping[str, object], *,
             sections: Collection[str] = (), skeleton: str | None = None,
             bundle_guide: str = "", extra_instruction: str = "",
             value_filter: ValueFilter | None = None) -> AssembledPrompt:
    """단계별 지침을 조립한다.

    - `values`: 자리표시자 값(values.build_values 결과 + 검토·재작성이면 'draft'·'feedback').
      지침에 쓰인 자리표시자 값이 하나라도 없으면 MissingPlaceholderError로 멈춘다.
    - `sections`: 조건부 구획 키(values.select_sections 결과). 문서 문체 키는 여기서 더한다.
    - `skeleton`: 양식 묶음의 골격 덮어쓰기(skeleton/<모듈>.md). 검사를 통과하지 못하면 SkeletonError.
    - `bundle_guide`·`extra_instruction`: 사용자 추가 지침. 지침 끝에 덧붙이기만 한다(초안·재작성·제안).
    - `value_filter`: 값 거르개(지금은 쓰는 곳이 없다). 자리표시자 값과 추가 지침에 먼저 적용한다(지침 본문에는 적용하지 않음).
    """
    allowed = STAGES.get(module_id)
    if allowed is None:
        raise PromptError(f"지침이 없는 모듈입니다: {module_id}")
    if stage not in allowed:
        raise PromptError(f"'{module_id}' 문서에는 '{stage}' 단계가 없습니다")
    selected = frozenset(sections) | frozenset(STYLE_KEYS.get(module_id, ()))
    files, user_file, with_addendum = _parts(module_id, stage)

    vals: dict[str, object] = dict(values)
    raw_keys: set[str] = set()
    # 검토·재작성의 원고는 AI가 쓴 글이라 진짜 고정 블록 표식이 들어 있다. 거르개는 적용하되 괄호는 그대로 둔다.
    # (고칠 점 'feedback'은 지적·코드 오류 문장이라 괄호를 바꾼다 — 가짜 표식이 원고로 새지 않게.)
    marker_keys: set[str] = {"draft"} if stage in ("review", "rewrite") else set()
    if stage == "rewrite" and vals.get("keep_markers") is None:
        vals["keep_markers"] = keep_markers_text(module_id, str(vals.get("draft") or ""), selected)
        raw_keys.add("keep_markers")
    if stage == "draft" and module_id in SKELETON_MODULES:
        vals["skeleton"] = render_skeleton(module_id, values, selected, skeleton=skeleton, value_filter=value_filter)
        raw_keys.add("skeleton")
    elif stage == "draft" and module_id in CODE_SKELETON_MODULES:
        if skeleton is not None:
            raise PromptError(f"'{module_id}' 문서는 출력 골격을 덮어쓸 수 없습니다")
        if values.get("skeleton") is None:
            raise PromptError(f"'{module_id}' 문서의 출력 골격 값이 없습니다")
        raw_keys.add("skeleton")
    elif skeleton is not None and stage == "draft":
        raise PromptError(f"'{module_id}' 문서는 출력 골격이 없습니다")

    parts = []
    for rel in files:
        if not prompt_exists(rel):
            raise PromptError(f"지침 파일이 없습니다: prompts/{rel}")
        text = select_sections(read_prompt(rel), selected)
        parts.append(render(text, vals, where=rel, value_filter=value_filter, raw=raw_keys,
                            keep_markers=marker_keys).strip())
    system = "\n\n".join(p for p in parts if p)
    if with_addendum:
        add = _addendum(bundle_guide, extra_instruction, value_filter)
        if add:
            system += "\n\n" + add
    user_text = select_sections(read_prompt(user_file), selected)
    user = render(user_text, vals, where=user_file, value_filter=value_filter, raw=raw_keys,
                  keep_markers=marker_keys).strip()
    return AssembledPrompt(module_id=module_id, stage=stage, system=system, user=user, sections=selected)


def required_values(module_id: str, stage: Stage, sections: Collection[str] = (), *,
                    skeleton: str | None = None) -> list[str]:
    """이 조립에 필요한 자리표시자 이름(호출자가 값 묶음을 점검할 때). 'skeleton'은 조립기가 채운다."""
    selected = frozenset(sections) | frozenset(STYLE_KEYS.get(module_id, ()))
    files, user_file, _ = _parts(module_id, stage)
    texts = [select_sections(read_prompt(f), selected) for f in [*files, user_file]]
    if stage == "draft" and module_id in SKELETON_MODULES:
        texts.append(select_sections(default_skeleton(module_id) if skeleton is None else skeleton, selected))
    names: dict[str, None] = {}
    for t in texts:
        for n in placeholders(t):
            if n not in ASSEMBLER_VALUES:
                names.setdefault(n, None)
    return list(names)
