"""기본 D-day 업무 목록 — 모든 모듈 선언의 schedule을 모은다.

default_tasks는 켜진 모듈과 무관하게 종류(kind)로만 거른다(문서 사실 대조·회고·'진행 중' 올리기가 쓴다).
행사 화면 일정표는 shown_on_event로 한 번 더 거른다(docs/stage1-design.md 196행 '행사 종류와 켜진 모듈에 따라 고른다'):
열린(공개·미리 써 보기) 모듈이면서 이 행사에서 고른 모듈의 업무, 그리고 그런 모듈과 이어진 사람 업무만 보인다.
숨긴 업무의 저장된 상태(메모·완료 표시)는 schedule.json에 그대로 남아, 모듈을 고르면 다시 보인다.

장소 신청 기한은 학외 참석자 여부와 상관없다. 규정의 '1개월 전'은 대외 기관·단체가 사용자로
신청할 때(학생회관·체육관)의 기한이고, 교직원이 신청하는 교내 주최 행사는 7일 전(체육관 1주일 전)이다.
해송홀은 대외 1개월 규정이 없다. 근거: 3-1-16 제4조, 3-1-21 제4조, 3-1-17 제10조.
"""
from __future__ import annotations

from app.contracts import TaskState
from app.events.schema import Event
from app.modules import registry
from app.modules.manifest import ScheduleTask


def all_tasks() -> list[ScheduleTask]:
    """종류 필터 없이 모든 모듈의 업무 (key 존재 확인용)."""
    return [t for m in registry.all_modules() for t in m.schedule]


def default_tasks(event: Event) -> list[ScheduleTask]:
    out: list[ScheduleTask] = []
    for task in all_tasks():
        if task.kinds is not None and event.kind not in task.kinds:
            continue
        out.append(task.model_copy(deep=True))
    return out


def linked_modules(task: ScheduleTask, by_key: dict[str, ScheduleTask]) -> set[str]:
    """사람 업무가 이어진 모듈: for_modules가 있으면 그것, 없으면 related_modules + 선행 업무의 모듈
    (선행이 사람 업무면 그 업무가 이어진 모듈). 비면 어느 행사에나 있는 업무다(기본정보 확정·리허설 등)."""
    if task.module is not None:
        return {task.module}
    if task.for_modules:
        return set(task.for_modules)
    out: set[str] = set(task.related_modules)
    seen: set[str] = {task.key}
    stack = list(task.depends_on)
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        dep = by_key.get(key)
        if dep is None:
            continue
        if dep.module is not None:
            out.add(dep.module)
        elif dep.for_modules:
            out.update(dep.for_modules)
        else:
            out.update(dep.related_modules)
            stack.extend(dep.depends_on)
    return out


def touched(state: TaskState | None) -> bool:
    """사람이(또는 앱이) 이 행사에서 손댄 업무 — 상태·메모·날짜가 기본값이 아니다."""
    if state is None:
        return False
    return (state.status != "예정" or bool(state.memo) or state.manual_date is not None
            or state.done_on is not None or state.offset_override is not None)


def shown_on_event(event: Event, task: ScheduleTask, state: TaskState | None,
                   by_key: dict[str, ScheduleTask]) -> bool:
    """행사 화면 일정표에 보일 업무인가.

    - 모듈 업무: 그 모듈이 열려 있고(공개·미리 써 보기, registry.is_enabled) 이 행사에서 골랐을 때.
      고르지 않았어도 이미 손댄 업무(상태·메모)는 보인다 — 행사 화면 모듈 카드의 '이미 만든 문서는 보인다'와 같은 기준.
    - 사람 업무: 이어진 모듈이 없으면 늘. 있으면 그중 하나라도 열려 있고, 공개 단계 모듈이거나
      (미리 써 보기 모듈이면) 이 행사에서 골랐거나 이미 손댔을 때. 공개 전 단계 모듈에만 이어진 업무는 숨긴다.
    """
    links = linked_modules(task, by_key)
    if not links:
        return True
    hand = touched(state)
    for mid in links:
        m = registry.get(mid)
        if m is None or not registry.is_enabled(m):
            continue
        picked = mid in event.modules or hand
        if task.module is not None:
            if picked:
                return True
        elif picked or not registry.is_preview(m):
            return True
    return False
