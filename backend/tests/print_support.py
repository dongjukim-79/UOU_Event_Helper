"""인쇄·자리배치 시험 공용 — 지어낸 값만(이름 '가상NN', 소속 '가상…', docs/stage3-design.md 9장·11-2)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app import privacy
from app.contracts import Attendee, RosterFile
from app.events.schema import EventInput
from app.events.store import EventStore
from app.printing import rosterdata

EVENT = {
    "title": "가상 연구성과 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "가상지원팀"},
}


def make_event(root: Path):
    store = EventStore(root)
    event, name = store.create(EventInput.model_validate(EVENT))
    return store, event, root / name


def person(i: int, **kw) -> Attendee:
    base = dict(id=f"a_test{i:08d}", name=f"가상{i:02d}", affiliation=f"가상기관{i % 5}", position="교수",
                category="참석자", attendance="참석")
    base.update(kw)
    return Attendee(**base)


def sample_people() -> list[Attendee]:
    """내빈 5명(의전 순서 있음, 긴 이름·긴 소속·영문 포함) + 발표자 1 + 참석자 6 + 스태프 1 + 불참 내빈 1."""
    return [
        person(1, category="내빈", position="총장", affiliation="가상대학교", precedence=1),
        person(2, category="내빈", position="처장", affiliation="가상대학교 가상처", precedence=2,
               name="가상이삼사"),
        person(3, category="내빈", position="책임연구원", precedence=3, name="남궁가상오",
               affiliation="외부기관 가나다라마바사 산학협력단"),
        person(4, category="내빈", position="Professor", precedence=4, name="Alexandra Example-Visitorname",
               name_en="Alexandra Example-Visitorname", affiliation="Visiting Scholar, Example University"),
        person(5, category="내빈", position="원장", precedence=5, plate_text="직위", affiliation="가상연구원"),
        person(6, category="발표자", position="부교수"),
        *[person(i) for i in range(7, 13)],
        person(13, category="스태프", position="주무관"),
        person(14, category="내빈", position="이사", attendance="불참", precedence=6),
    ]


def write_roster(folder: Path, people: list[Attendee], revision: int = 1) -> RosterFile:
    rf = RosterFile(revision=revision, attendees=people, updated_at=datetime(2026, 11, 16, tzinfo=timezone.utc))
    rosterdata.write_roster(folder, rf)
    return rf


def roster_path(folder: Path) -> Path:
    return privacy.roster_path(folder)
