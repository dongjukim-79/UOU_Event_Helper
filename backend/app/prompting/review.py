"""검토 응답 형식(JSON 한 줄)·재작성 지시·계획서 기안 전문 분리·예산 제안 스키마(docs/stage2-design.md 2-2, 2-5).

검토 결과를 JSON 한 줄로 받는 방식은 ReportAI(github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab,
MIT License)의 기법을 따랐다. 판정 범위는 논리·문체뿐이다(결정 17).
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.contracts import ReviewNote
from app.prompting.skeleton import APPROVAL_LEAD

MAX_FEEDBACK = 5
COMMENT_MAX = 160      # 스키마 상한. 지침은 80자 이내를 요구하고 화면에서 줄인다(2-5)
TARGET_MAX = 60
SUMMARY_MAX = 200

# 구조화 출력(json_schema, strict)용. OpenAI strict 규칙에 맞게 모든 속성을 required에 두고 추가 속성을 막는다.
REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["approved", "score", "feedback", "summary"],
    "properties": {
        "approved": {"type": "boolean"},
        "score": {"type": "integer"},
        "feedback": {
            "type": "array",
            "maxItems": MAX_FEEDBACK,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "target", "comment"],
                "properties": {
                    "severity": {"type": "string", "enum": ["고칠 것", "제안"]},
                    "target": {"type": "string", "maxLength": TARGET_MAX},
                    "comment": {"type": "string", "maxLength": COMMENT_MAX},
                },
            },
        },
        "summary": {"type": "string", "maxLength": SUMMARY_MAX},
    },
}

# 예산 항목 제안(BudgetSuggestion) 구조화 출력용
_BUDGET_ITEM_PROPS: dict[str, Any] = {
    "name": {"type": "string"},
    "unit_price": {"type": "integer"},
    "quantity": {"type": "integer"},
    "unit": {"type": "string"},
    "note": {"type": "string"},
    "category": {"type": "string"},
    "basis": {"type": "string"},
}
BUDGET_SUGGEST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items", "rationale"],
    "properties": {
        "items": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": list(_BUDGET_ITEM_PROPS),
                "properties": _BUDGET_ITEM_PROPS,
            },
        },
        "rationale": {"type": "string", "maxLength": 300},
    },
}


class ReviewResult(BaseModel):
    """검토 응답 한 건. feedback 항목은 화면 계약 ReviewNote와 같은 모양이다."""
    approved: bool
    score: int = Field(ge=0, le=100)
    feedback: list[ReviewNote] = Field(default_factory=list)
    summary: str = ""

    @field_validator("score", mode="before")
    @classmethod
    def _clamp(cls, v: Any) -> Any:
        if isinstance(v, bool):
            raise ValueError("score는 정수여야 합니다")
        if isinstance(v, int | float):
            return max(0, min(100, int(v)))
        return v

    @field_validator("feedback", mode="before")
    @classmethod
    def _cap(cls, v: Any) -> Any:
        return v[:MAX_FEEDBACK] if isinstance(v, list) else v

    @property
    def must_fix(self) -> list[ReviewNote]:
        return [n for n in self.feedback if n.severity == "고칠 것"]


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def parse_review(raw: str | dict | None) -> ReviewResult | None:
    """검토 응답(구조화 출력 parsed 또는 본문 문자열)을 읽는다. 읽지 못하면 None(= '검토 실패', 재작성 안 함)."""
    if raw is None:
        return None
    data: Any = raw
    if isinstance(raw, str):
        text = _FENCE_RE.sub("", raw.strip()).strip()
        try:
            data = json.loads(text)
        except ValueError:
            i, j = text.find("{"), text.rfind("}")
            if i == -1 or j <= i:
                return None
            try:
                data = json.loads(text[i:j + 1])
            except ValueError:
                return None
    if not isinstance(data, dict):
        return None
    try:
        return ReviewResult.model_validate(data)
    except ValidationError:
        return None


def format_feedback(notes: Iterable[ReviewNote] = (), code_errors: Iterable[str] = ()) -> str:
    """재작성 지시의 '고칠 점' 값. AI 검토 의견과 코드 검사 '오류' 문구를 합친다(2-5 규칙 2).

    코드 검사 문구에는 블록 안 값(이름·전화)을 넣지 말고 "〔표:진행〕 블록 3행" 같은 위치만 넘긴다(2장).
    값의 표식 괄호(〔〕)는 render 단계에서 대괄호로 바뀐다(AI가 가짜 표식을 원고에 옮겨 쓰지 않게).
    그래도 "[표:진행] 블록 3행"처럼 읽히므로 위치는 그대로 알 수 있다.
    """
    lines: list[str] = []
    for n in notes:
        target = f"({n.target}) " if n.target else ""
        lines.append(f"- [{n.severity}] {target}{n.comment}")
    for e in code_errors:
        lines.append(f"- [검사 오류] {e}")
    return "\n".join(lines) if lines else "- 없음"


def split_approval_lead(text: str) -> tuple[str, str | None]:
    """계획서 초안에서 맨 끝 '〔기안 전문〕 …' 줄을 떼어 낸다. (계획서 본문, 기안 전문 또는 None).

    여러 번 나오면 마지막 것을 쓰고 모두 지운다. 남기면 '남은 표식' 검사에 걸리므로 H는 검사 전에 부른다.
    """
    lead: str | None = None
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(APPROVAL_LEAD):
            body = stripped[len(APPROVAL_LEAD):].strip()
            lead = body or lead
            continue
        kept.append(line)
    return "\n".join(kept).rstrip() + ("\n" if text.endswith("\n") else ""), lead
