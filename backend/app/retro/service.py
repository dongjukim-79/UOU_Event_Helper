"""회고 서비스 묶음 — API와 결과보고 화면([회고 지금 확정하고 쓰기], 3-1-4·6-2 `POST …/report/retro-finalize`)이 같이 쓴다.

결과보고 갈래는 `finalize_now(...)`를 부르면 회고 화면의 [확정]과 같은 검사(S6·S7 다시)·사실 카드 스냅샷·붙여 넣은 의견
지우기(기본)·`retro_finalize` 업무 '진행 중'을 그대로 얻는다. 오류는 store.RetroError(status·code·findings).
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path

from app.contracts import RetroFactLine, RetroRecord, Settings
from app.docs.store import mark_tasks_in_progress
from app.events.schema import Event
from app.events.store import EventStore
from app.retro import MODULE
from app.retro import carry as cy
from app.retro import facts as fx
from app.retro import store as rs
from app.schedule.holidays import holidays


def names(settings: Settings, event: Event, folder: Path) -> list[str]:
    """이름 사전(명단·names.json·program.owner·공동 주관·프로필 이름). 명단이 깨졌으면 RetroError(409)."""
    try:
        return rs.names_for(event, folder, [settings.profile.name])
    except rs.RetroError:
        raise
    except Exception as e:      # noqa: BLE001 — 명단이 깨졌으면 이름 검사 없이 저장하지 않는다
        raise rs.RetroError("명단 파일을 읽지 못해 이름 검사를 할 수 없습니다. 명단 화면에서 확인하세요.",
                            status=409, code="invalid_state") from e


def carry_source(store: EventStore, settings: Settings, event: Event, folder: Path, config_dir: Path | None):
    cf = cy.read_carry(folder)
    if cf.from_event_id is None:
        return None
    return cy.find_source(store, event, cf.from_event_id, config_dir, settings.retro_library_paths)


def build_facts(store: EventStore, settings: Settings, event: Event, folder: Path, *, today: date,
                config_dir: Path | None, extra_holidays: Iterable[date] = ()) -> list[RetroFactLine]:
    try:
        sf = store.read_schedule(event.id)
    except ValueError as e:
        raise rs.RetroError(str(e)) from e
    counts = cy.carry_counts(folder, carry_source(store, settings, event, folder, config_dir))
    hol = holidays([*settings.holidays_extra, *extra_holidays])
    return fx.build(event, folder, sf, today, hol, carry_counts=counts)


def finalize_now(store: EventStore, settings: Settings, event: Event, folder: Path, *, today: date, now: datetime,
                 config_dir: Path | None, base_revision: int | None = None,
                 clear_pasted: bool = True) -> RetroRecord:
    facts = build_facts(store, settings, event, folder, today=today, config_dir=config_dir)
    rec, _ = rs.finalize(event, folder, names(settings, event, folder), now=now, facts=facts,
                         base_revision=base_revision, clear_pasted_opinions=clear_pasted)
    mark_tasks_in_progress(store, event.id, MODULE, keys_only={"retro_finalize"})
    return rec
