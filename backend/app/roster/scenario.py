"""명단 → 시나리오 내빈(docs/stage3-design.md 2-7, 질문 12).

- 명단의 구분 내빈·발표자(불참 제외)를 의전 순서대로 골라 시나리오 입력 ScenarioInputs.guests(소속·직위·그룹·순위)와
  private/names.json.guests[no](이름)를 함께 채우고 Attendee.guest_no에 번호를 남긴다.
- 그룹은 구분이 아니라 Attendee.intro_group(외부·본교·발표자). '없음'이면 발표자 → 발표자, 소속이 '울산대학교'로
  시작하면 본교, 아니면 외부(추정 규칙).
- 순위: Guest.rank는 '높을수록 먼저'라 그룹 안 순서를 뒤집어 넣는다(그룹 안 n명이면 첫 사람 n, 마지막 1).
- 다시 보내기: guest_no가 있는 사람은 그 번호를 유지하고 시나리오에서 정한 role(인사말씀·축사)을 덮지 않는다.
  새 사람만 빈 번호를 받는다. '외부 AI에 소속도 보냄'(send_affiliation)도 명단 값을 옮긴다(질문 6).
  명단에서 빠진(또는 불참으로 바뀐) 내빈의 번호·행은 지우지 않는다
  — 번호가 다시 매겨지면 이미 만든 대본의 〔내빈:n〕이 다른 사람을 가리킨다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.contracts import Attendee, Guest, PrivateNames, RosterFile, ScenarioInputs
from app.roster import normalize as nz

GUEST_CATEGORIES = ("내빈", "발표자")


@dataclass
class ScenarioLink:
    inputs: ScenarioInputs
    names: PrivateNames
    roster: RosterFile
    linked: list[str] = field(default_factory=list)       # 연결된 attendee id
    new_numbers: list[int] = field(default_factory=list)   # 이번에 새로 매긴 내빈 번호
    not_in_roster: list[int] = field(default_factory=list)  # 시나리오에는 있는데 명단에서 빠진 내빈 번호


def _order_key(a: Attendee):
    return (a.precedence is None, a.precedence or 0, a.name)


def group_of(a: Attendee) -> str:
    if a.intro_group != "없음":
        return a.intro_group
    return nz.guess_intro_group(a.category, a.affiliation)


def link(roster: RosterFile, inputs: ScenarioInputs, names: PrivateNames) -> ScenarioLink:
    roster = roster.model_copy(deep=True)
    inputs = inputs.model_copy(deep=True)
    names = names.model_copy(deep=True)
    picked = sorted((a for a in roster.attendees if a.category in GUEST_CATEGORIES and a.attendance != "불참"),
                    key=_order_key)
    by_no = {g.no: g for g in inputs.guests}
    used = set(by_no) | {a.guest_no for a in roster.attendees if a.guest_no is not None} | set(names.guests)
    next_no = max(used, default=0) + 1
    out = ScenarioLink(inputs=inputs, names=names, roster=roster)

    groups: dict[str, list[Attendee]] = {}
    for a in picked:
        groups.setdefault(group_of(a), []).append(a)
    for group, members in groups.items():
        n = len(members)
        for pos, a in enumerate(members):
            if a.guest_no is None:
                a.guest_no = next_no
                next_no += 1
                out.new_numbers.append(a.guest_no)
            g = by_no.get(a.guest_no)
            data = {"affiliation": a.affiliation, "position": a.position, "group": group, "rank": n - pos,
                    "send_affiliation": a.send_affiliation}
            if g is None:
                g = Guest(no=a.guest_no, **data)
                inputs.guests.append(g)
                by_no[g.no] = g
            else:
                for k, v in data.items():
                    setattr(g, k, v)     # role은 그대로 둔다
            names.guests[a.guest_no] = a.name
            out.linked.append(a.id)
    linked_nos = {a.guest_no for a in picked}
    out.not_in_roster = sorted(no for no in by_no if no not in linked_nos)
    inputs.guests.sort(key=lambda g: g.no)
    return out
