"""안내 문안 고정 블록 — 사실 줄·좌석 배치도·주차·문의처·보내는 사람(docs/stage3-design.md 3-5).

코드가 만들어 AI 원고의 표식 자리에 끼운다(app.blocks.generators.build_blocks가 부른다). AI에게 보내지 않는다.
명단 값은 쓰지 않는다 — 받는 사람별 칸(〔받는분〕·〔좌석〕)은 내보낼 때 app.notice.text가 채운다.
"""
from __future__ import annotations

from pydantic import BaseModel

from app.contracts import NoticeInputs, Profile
from app.events.schema import Event, format_date_ko

SEAT_LINK_WORDS = ("배치", "좌석")
PARKING_LINK_WORDS = ("주차",)


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def datetime_line(event: Event) -> str:
    """'2026. 12. 4.(금) 14:00~16:30'. 끝나는 날이 다르면 양쪽 날짜."""
    start = event.starts_at
    s = f"{format_date_ko(start.date())} {start:%H:%M}"
    end = event.ends_at
    if end is None:
        return s
    if end.date() == start.date():
        return f"{s}~{end:%H:%M}"
    return f"{s} ~ {format_date_ko(end.date())} {end:%H:%M}"


def _links(inp: NoticeInputs, words: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(n, u) for n, u in inp.links if any(w in n for w in words) and u.strip()]


def _other_links(inp: NoticeInputs) -> list[tuple[str, str]]:
    used = SEAT_LINK_WORDS + PARKING_LINK_WORDS
    return [(n, u) for n, u in inp.links if not any(w in n for w in used) and u.strip()]


def fact_lines(event: Event, inp: NoticeInputs) -> str:
    """〔안내:사실〕 — 번호 줄. 일시(요일)·장소(주소)·도착·그 밖의 링크."""
    venue = event.venue.name or "[확인 필요: 장소]"
    if inp.address.strip():
        venue = f"{venue}({_one_line(inp.address)})"
    lines = [f"일시: {datetime_line(event)}", f"장소: {venue}"]
    if inp.arrive_by:
        lines.append(f"도착: {inp.arrive_by}까지")
    lines += [f"{_one_line(n)}: {_one_line(u)}" for n, u in _other_links(inp)]
    return "\n".join(f"{i}. {t}" for i, t in enumerate(lines, 1))


def seat_lines(inp: NoticeInputs) -> str:
    """〔안내:좌석〕 — 배치도 링크(없으면 빈 내용 → 끼울 때 표식 줄이 지워진다)."""
    return "\n".join(f"{_one_line(n)}: {_one_line(u)}" for n, u in _links(inp, SEAT_LINK_WORDS))


def parking_lines(inp: NoticeInputs) -> str:
    """〔안내:주차〕 — 주차 안내 문구와 링크."""
    lines = [_one_line(inp.parking_note)] if inp.parking_note.strip() else []
    lines += [f"{_one_line(n)}: {_one_line(u)}" for n, u in _links(inp, PARKING_LINK_WORDS)]
    return "\n".join(lines)


def contact_line(profile: Profile) -> str:
    """〔안내:문의〕 — '가상팀 가상일(052-000-0000)'. 비면 확인 필요."""
    head = " ".join(p for p in (profile.department, profile.name) if p)
    tail = profile.phone or profile.email
    if tail:
        head = f"{head}({tail})" if head else tail
    return head or "[확인 필요: 문의처]"


def sender_line(profile: Profile) -> str:
    """〔안내:발신〕 — '가상팀 가상일'. 비면 확인 필요."""
    return " ".join(p for p in (profile.department, profile.name) if p) or "[확인 필요: 보내는 사람]"


def _inputs(inputs: BaseModel | dict | None) -> NoticeInputs:
    if isinstance(inputs, NoticeInputs):
        return inputs
    if isinstance(inputs, BaseModel):
        return NoticeInputs.model_validate(inputs.model_dump())
    return NoticeInputs.model_validate(inputs or {})


def notice_blocks(event: Event, inputs: BaseModel | dict | None, profile: Profile) -> dict[str, str]:
    """표식 key → 끼울 내용. 골격이 쓰지 않는 표식도 늘 넣는다(build_blocks 관례)."""
    inp = _inputs(inputs)
    return {
        "안내:사실": fact_lines(event, inp),
        "안내:좌석": seat_lines(inp),
        "안내:주차": parking_lines(inp),
        "안내:문의": contact_line(profile),
        "안내:발신": sender_line(profile),
    }
