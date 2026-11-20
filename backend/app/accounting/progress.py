"""일정표 업무의 영수증 하위 상태(docs/stage6-design.md 8장). 상태를 바꾸지 않고 표시만 단다.

| 업무 | 하위 상태 | 완료 후보 |
|---|---|---|
| receipts_collect | '확정 n/N' | — |

모듈이 열리지 않았으면 그 업무는 그대로 둔다. 파일이 깨져도 일정표는 뜬다(표시만 뺀다). 이름·금액은 싣지 않는다.
"""
from __future__ import annotations

from pathlib import Path

from app.contracts import ScheduleView
from app.modules import registry


def annotate(view: ScheduleView, folder: Path) -> ScheduleView:
    keys = {t.key: t for t in view.tasks}
    if "receipts_collect" not in keys or not registry.is_enabled(registry.get("receipts")):
        return view
    from app.accounting import meta
    try:
        r = meta.read_artifact_meta(Path(folder), "receipts")
    except Exception:   # noqa: BLE001
        r = None
    if r is not None and r.count:
        keys["receipts_collect"].progress = f"확정 {r.confirmed}/{r.count}"
    return view


__all__ = ["annotate"]
