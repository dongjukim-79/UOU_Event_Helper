"""안내 문자 수신자 어댑터 — 그때 내보낸 수신자 기준(docs/changes-design.md 3장, decisions.md 5장 '바뀜 표시').

내보내기 한 번(batch = 내보낸 CSV 파일 이름)마다 수신자의 받는 사람 필드(registry.NOTICE_RECIPIENT_FIELDS)를
사람별로 적어 둔다(changes._record). 판정은 그 묶음 수신자만 본다: 명단에서 빠짐 '빠짐', 필드 값이 다름 '바뀜'.
새로 대상군에 든 사람('추가')은 보지 않는다 — 그 사람은 [안 보낸 사람만] 거르개가 맡는다.

- batch를 주면 그 묶음 하나(내보내기 기록 줄). 문구에 개수: '받는 사람 바뀜(1명 빠짐, 1명 전화)'.
- batch가 없으면 묶음 갈래(채널·대상군·골라 보냄·거르개)별 마지막 내보내기. 문구에 갈래 이름:
  '받는 사람 바뀜(문자 내빈, 메일 전체)'.
사람별 기록이 없는 옛 내보내기는 '판정 못 함'. 처방 단추는 없다(다시 내보내기는 그 기록 줄에서 한다).
"""
from __future__ import annotations

from pathlib import Path

from app.changes import _record
from app.changes._core import Hit
from app.changes._roster import BROKEN, Reads, compare, describe
from app.contracts import PersonMark, RosterFile

CAN: frozenset[str] = frozenset()
UNKNOWN_TEXT = "받는 사람 판정 못 함 — 한 번 다시 내보내면 사람별로 봅니다"
BROKEN_TEXT = "받는 사람 바뀜(명단을 읽을 수 없음)"
HEAD = "받는 사람 바뀜"


def _group_label(entry, labels: dict[str, str]) -> str:
    if entry.audience:
        who = labels.get(entry.audience, entry.audience)
    else:
        who = "고른 사람" if entry.selected else "전체"
    return f"{entry.channel} {who}"


def _entries(reads: Reads, batch: str | None):
    log = reads.notice_log()
    if batch is not None:
        hit = [e for e in log if e.file == batch]
        return hit[-1:]
    last: dict[tuple, object] = {}
    for e in log:
        last[(e.channel, e.audience, e.selected, e.filter)] = e
    return list(last.values())


def judge(folder: Path, batch: str | None, reads: Reads) -> tuple[list[Hit], dict[str, list[PersonMark]]]:
    folder = Path(folder)
    entries = _entries(reads, batch)
    if not entries:
        return [], {}
    roster = reads.roster()
    if roster is BROKEN:
        return [Hit("받는 사람", BROKEN_TEXT, None)], {}
    roster = roster if isinstance(roster, RosterFile) else RosterFile()
    by_id = {a.id: a for a in roster.attendees}
    salt = reads.salt()
    fields = _record.fields_for(_record.NOTICE)
    labels: dict[str, str] = {}
    if batch is None:
        from app.notice import service as nsvc
        from app.notice.prompt import audience_label
        labels = {a.key: audience_label(a) for a in nsvc.read_inputs(folder).audiences}

    unknown = False
    changed: list[str] = []
    counts_one: dict[str, int] = {}
    people: dict[str, list[PersonMark]] = {}
    for e in entries:
        snap = _record.read_snapshot(folder, _record.NOTICE, e.file)
        if snap is None or salt is None:
            unknown = True
            continue
        now = [by_id[i] for i in snap.fields if i in by_id]
        marks, counts = compare(salt, snap, now, fields, added=False)
        if not counts:
            continue
        changed.append(_group_label(e, labels))
        counts_one = counts
        for i, m in marks.items():
            people.setdefault(i, [])
            people[i] += [x for x in m if x not in people[i]]
    hits: list[Hit] = []
    if changed:
        text = describe(HEAD, counts_one) if batch is not None else f"{HEAD}({', '.join(dict.fromkeys(changed))})"
        hits.append(Hit("받는 사람", text, None))
    if unknown:
        hits.append(Hit("판정 못 함", UNKNOWN_TEXT, None))
    return hits, people
