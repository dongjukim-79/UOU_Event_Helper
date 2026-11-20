"""출력 골격 덮어쓰기 검사 — D 단위(app.prompting.skeleton)를 그대로 부르는 얇은 층(docs/stage2-design.md 4-1·4-3).

기본 골격과 검사 규칙의 원본은 D의 `prompts/<모듈>/skeleton.md`와 `validate_skeleton`이다. 여기서 따로 규칙을
두면 묶음이 저장한 골격이 생성 때(assembler.render_skeleton → check_skeleton) 처음 거부되는 일이 생긴다.
그래서 이 모듈은 다음만 더한다.
- 길이 상한(MAX_SKELETON_CHARS): 화면·zip으로 들어오는 큰 글을 검사 전에 끊는다.
- 문제 목록을 돌려주는 모양(list[str]) — 저장소·API가 422 메시지로 쓴다.
- 골격이 없는 문서(budget_table 등)의 잠금 사유(LOCKED) — 묶음 화면에 보여 준다.
"""
from __future__ import annotations

from app.prompting import skeleton as _d
from app.prompting.template import PromptError

MAX_SKELETON_CHARS = 8000

# 골격을 덮어쓸 수 있는 문서(D의 목록 그대로)
SKELETON_MODULES: tuple[str, ...] = _d.SKELETON_MODULES

# 골격이 없어 덮어쓸 수 없는 문서와 이유(D의 SKELETON_MODULES 밖)
_LOCK_REASONS = {
    "budget_table": "행사 예산표는 코드가 표 전체를 만들어 AI 골격이 없습니다.",
}


def locked_reason(module: str) -> str | None:
    """골격을 덮어쓸 수 없으면 그 이유, 덮어쓸 수 있으면 None."""
    if _d.has_skeleton(module):
        return None
    return _LOCK_REASONS.get(module, f"'{module}' 문서에는 출력 골격이 없습니다.")


def has_skeleton(module: str) -> bool:
    return _d.has_skeleton(module)


def default_skeleton(module: str) -> str | None:
    """기본 골격 원문(D의 skeleton.md, 머리 주석 뺌·구획 줄 포함). 골격이 없는 문서면 None."""
    if not _d.has_skeleton(module):
        return None
    try:
        return _d.default_skeleton(module)
    except PromptError:
        return None


def check_skeleton(module: str, text: str) -> list[str]:
    """덮어쓸 골격의 문제 목록(한국어). 비어 있으면 저장해도 되고, D의 render_skeleton도 통과한다."""
    reason = locked_reason(module)
    if reason:
        return [reason]
    if len(text) > MAX_SKELETON_CHARS:
        return [f"골격이 너무 깁니다({MAX_SKELETON_CHARS}자 이하)."]
    text = text.replace("\r\n", "\n")
    try:
        return _d.validate_skeleton(module, text)
    except PromptError as e:   # 구획 줄이 깨진 경우 등
        return [str(e)]
