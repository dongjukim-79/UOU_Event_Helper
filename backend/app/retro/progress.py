"""일정 화면의 회고 업무 하위 상태·완료 후보(docs/stage7-design.md 3-2-5 — 상태는 바꾸지 않는다).

accounting.progress.annotate와 같은 꼴이다. 통합 갈래가 api/events.get_schedule에서 회계 annotate 뒤에 부른다.
- `retro`(회고 메모, D+3): 항목이 하나라도 있으면 '항목 n개' + 완료 후보.
- `retro_finalize`(회고 정리, D+9): 확정됐으면 '확정' + 완료 후보.
"""
from __future__ import annotations

from pathlib import Path

from app.contracts import ScheduleView
from app.modules import registry
from app.retro import MODULE
from app.retro import store as rs

DONE = {"완료", "건너뜀"}


ORDER_HINT = "회고 정리보다 앞 — 결과보고 화면에서 회고를 함께 확정할 수 있습니다"


def _order_hint(view: ScheduleView) -> ScheduleView:
    """결과보고(result_report) 날짜를 회고 정리(retro_finalize)보다 앞으로 옮겼고 회고 정리가 아직 끝나지 않았으면
    결과보고 업무에 안내를 단다(docs/stage7-design.md 7장 — 상태는 바꾸지 않는다)."""
    by = {t.key: t for t in view.tasks}
    rr, rf = by.get("result_report"), by.get("retro_finalize")
    if rr is None or rf is None or rf.status in DONE or rr.status in DONE or rr.due >= rf.due or rr.progress:
        return view
    tasks = [t.model_copy(update={"progress": ORDER_HINT}) if t.key == "result_report" else t for t in view.tasks]
    return view.model_copy(update={"tasks": tasks})


def annotate(view: ScheduleView, folder: Path) -> ScheduleView:
    if not registry.is_enabled(registry.get(MODULE)):
        return view
    view = _order_hint(view)
    if not rs.exists(folder):
        return view
    try:
        rec = rs.read_record(folder)
    except rs.RetroError:
        return view
    tasks = []
    for t in view.tasks:
        if t.key == "retro" and rec.items:
            t = t.model_copy(update={"progress": f"항목 {len(rec.items)}개", "done_hint": t.status not in DONE})
        elif t.key == "retro_finalize" and rec.state == "확정":
            t = t.model_copy(update={"progress": "확정", "done_hint": t.status not in DONE})
        tasks.append(t)
    return view.model_copy(update={"tasks": tasks})
