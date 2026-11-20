"""기본 D-day 업무 목록 — 모든 모듈 선언의 schedule을 모은다.

켜진 모듈과 무관하게 전부 넣는다. 필요 없는 업무는 행사별로 removed 처리한다.

장소 신청 기한은 학외 참석자 여부와 상관없다. 규정의 '1개월 전'은 대외 기관·단체가 사용자로
신청할 때(학생회관·체육관)의 기한이고, 교직원이 신청하는 교내 주최 행사는 7일 전(체육관 1주일 전)이다.
해송홀은 대외 1개월 규정이 없다. 근거: 3-1-16 제4조, 3-1-21 제4조, 3-1-17 제10조.
"""
from __future__ import annotations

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
