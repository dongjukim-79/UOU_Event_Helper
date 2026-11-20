"""다음 행사로 이어받기·일정 오프셋 조정 제안(docs/stage7-design.md 3-2-6·3-2-7, 질문 29·30, 5-2 이어받기 검사).

- 후보: 같은 PC의 다른 행사 가운데 회고가 **확정**된 행사 + 가져온 회고(설정 폴더 retro_library/·공유 폴더).
  정렬: ① 같은 kind ② 제목 낱말 겹침 ③ 같은 장소 ④ 최근. **사람이 고른다**(자동으로 고르지 않는다).
- 고른 회고의 '다음에 바꿀 점'이 이 행사의 체크리스트가 된다. 상태는 이 행사 outputs/retro/carry.json에
  {from_event_id, item_id, state, task_key}로만 남긴다 — **글을 복사하지 않는다**(출처를 고치면 따라가고, 출처가 없으면
  '원본 없음'). 같은 행사를 출처로 고르면 422.
- [일정 업무로 만들기]는 이 행사 schedule.json에 CustomTask(제목 = 항목 글, 오프셋은 사람이 정함)를 더한다.
- 오프셋 조정 제안: 출처 회고(같은 PC 행사 — 사실 카드가 있는 것)의 일정 줄 가운데 늦은 일수 3일 이상이고 '아쉬운 점'·
  '다음에 바꿀 점'의 근거로 달린 업무만, 행사 전 업무만, 늦은 만큼(상한 14일) 앞당긴 값. 자동 적용하지 않는다 —
  [적용]은 기존 PATCH /schedule/{key}의 offset_override. 이미 offset_override가 있으면 has_override로 알려 확인을 받는다.
  같은 업무가 같은 종류 최근 회고 3건 가운데 2건 이상에서 늦었으면 '기본 오프셋 바꾸기' 기능 요청 초안 글만 낸다.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from app.contracts import CarryFile, CarryState, CustomTask, ScheduleFile, SchedulePatch, TaskState
from app.events.schema import Event
from app.events.store import EventStore, atomic_write_text
from app.retro import checks as ck
from app.retro import facts as fx
from app.retro import store as rs
from app.retro import transfer as tf
from app.retro.transfer import SourceRetro

LATE_MIN = 3
MAX_SHIFT = 14
REPEAT_WINDOW = 3
REPEAT_MIN = 2
TASK_PREFIX = "retro_carry_"
_WORD_RE = re.compile(r"[가-힣A-Za-z]{2,}")


class Candidate(BaseModel):
    id: str
    source: str                      # event | library
    title: str
    kind: str
    venue: str = ""
    date: str
    next_count: int = 0
    same_kind: bool = False
    title_overlap: int = 0
    same_venue: bool = False


class CarryItemView(BaseModel):
    item_id: str
    area: str = "기타"
    text: str = ""
    state: str | None = None
    task_key: str | None = None
    missing: bool = False            # 출처 회고에 이 항목이 없어짐


class VenueNoteView(BaseModel):
    venue: str
    text: str
    from_title: str


class CarryView(BaseModel):
    from_event_id: str | None = None
    source: Candidate | None = None
    missing: bool = False            # 출처 회고를 찾지 못함('원본 없음')
    items: list[CarryItemView] = Field(default_factory=list)
    venue_notes: list[VenueNoteView] = Field(default_factory=list)   # 같은 장소 지난 회고 메모(읽기만)


class OffsetSuggestion(BaseModel):
    task_key: str
    title: str
    late_days: int
    default_offset: int
    current_offset: int
    suggested_offset: int
    has_override: bool
    message: str


class OffsetView(BaseModel):
    from_event_id: str | None = None
    suggestions: list[OffsetSuggestion] = Field(default_factory=list)
    feature_request_drafts: list[str] = Field(default_factory=list)


# ---- 출처 찾기 ------------------------------------------------------------------------

def _event_source(ev: Event, folder: Path) -> SourceRetro | None:
    try:
        rec = rs.read_record(folder)
    except rs.RetroError:
        return None
    if rec.state != "확정":
        return None
    return SourceRetro(id=ev.id, source="event", title=ev.title, kind=ev.kind, venue=ev.venue.name,
                       date=ev.start_date, items=list(rec.items), venue_notes=list(rec.venue_notes),
                       vendor_notes=list(rec.vendor_notes), facts=list(rec.facts), path=folder)


def all_sources(store: EventStore, event: Event, config_dir: Path | None,
                shared_paths: Iterable[str] = ()) -> list[SourceRetro]:
    """이 행사를 뺀 확정 회고 전부(같은 PC 행사 + 가져온 회고)."""
    out: list[SourceRetro] = []
    for ev, name in store.list():
        if ev.id == event.id:
            continue
        s = _event_source(ev, store.root / name)
        if s is not None:
            out.append(s)
    out += tf.library_sources(config_dir, shared_paths)
    return out


def find_source(store: EventStore, event: Event, source_id: str, config_dir: Path | None,
                shared_paths: Iterable[str] = ()) -> SourceRetro | None:
    if source_id.startswith(tf.LIB_PREFIX):
        return next((s for s in tf.library_sources(config_dir, shared_paths) if s.id == source_id), None)
    if source_id == event.id:
        return None
    try:
        ev, name = store.get(source_id)
    except Exception:      # noqa: BLE001 — 없는 행사·읽지 못하는 폴더는 '원본 없음'
        return None
    return _event_source(ev, store.root / name)


def _words(title: str) -> set[str]:
    return set(_WORD_RE.findall(title or ""))


def to_candidate(s: SourceRetro, event: Event) -> Candidate:
    return Candidate(id=s.id, source=s.source, title=s.title, kind=s.kind, venue=s.venue, date=s.date.isoformat(),
                     next_count=sum(1 for i in s.items if i.section == "next"),
                     same_kind=(s.kind == event.kind), title_overlap=len(_words(s.title) & _words(event.title)),
                     same_venue=bool(s.venue) and s.venue == event.venue.name)


def candidates(sources: list[SourceRetro], event: Event) -> list[Candidate]:
    cands = [to_candidate(s, event) for s in sources]
    cands.sort(key=lambda c: (c.same_kind, c.title_overlap, c.same_venue, c.date), reverse=True)
    return cands


# ---- 이어받기 상태 --------------------------------------------------------------------

def read_carry(folder: Path) -> CarryFile:
    try:
        raw = rs.carry_path(folder).read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return CarryFile()
    try:
        return CarryFile.model_validate_json(raw)
    except (ValueError, ValidationError):
        return CarryFile()


def write_carry(folder: Path, cf: CarryFile) -> None:
    atomic_write_text(rs.carry_path(folder), cf.model_dump_json(indent=2) + "\n")


def _next_items(s: SourceRetro):
    return [i for i in s.items if i.section == "next"]


def validate_carry(event: Event, body: CarryFile, source: SourceRetro | None) -> CarryFile:
    if body.from_event_id is None:
        return CarryFile()
    if body.from_event_id == event.id:
        raise rs.RetroError("이 행사 자신의 회고는 이어받을 수 없습니다. 지난 행사를 고르세요.")
    if source is None:
        raise rs.RetroError("고른 지난 회고를 찾을 수 없습니다(원본 없음). 목록을 새로고침하세요.",
                            status=404, code="not_found")
    known = {i.id for i in _next_items(source)}
    seen: dict[str, CarryState] = {}
    for it in body.items:
        if it.from_event_id != body.from_event_id:
            raise rs.RetroError("이어받기 항목의 출처가 고른 회고와 다릅니다.")
        if it.item_id not in known:
            raise rs.RetroError("고른 회고의 '다음에 바꿀 점'에 없는 항목입니다. 목록을 새로고침하세요.")
        seen[it.item_id] = it
    return CarryFile(from_event_id=body.from_event_id, items=list(seen.values()))


def save_carry(event: Event, folder: Path, body: CarryFile, source: SourceRetro | None) -> CarryFile:
    from app.docs.store import artifact_lock
    from app.retro import MODULE
    cf = validate_carry(event, body, source)
    with artifact_lock(event.id, MODULE):
        old = read_carry(folder)
        # 이미 일정 업무로 만든 항목의 task_key는 화면이 비워 보내도 지키지 않는다 — 상태만 사람이 정한다
        keep = {i.item_id: i.task_key for i in old.items if old.from_event_id == cf.from_event_id and i.task_key}
        cf = cf.model_copy(update={"items": [i.model_copy(update={"task_key": i.task_key or keep.get(i.item_id)})
                                             for i in cf.items]})
        write_carry(folder, cf)
    return cf


def venue_notes_for(event: Event, sources: list[SourceRetro]) -> list[VenueNoteView]:
    if not event.venue.name:
        return []
    out = []
    for s in sources:
        for n in s.venue_notes:
            if n.get("venue") == event.venue.name and n.get("text"):
                out.append(VenueNoteView(venue=n["venue"], text=n["text"], from_title=s.title))
    return out


def carry_view(event: Event, folder: Path, source: SourceRetro | None,
               sources: list[SourceRetro] | None = None) -> CarryView:
    cf = read_carry(folder)
    view = CarryView(from_event_id=cf.from_event_id,
                     venue_notes=venue_notes_for(event, sources if sources is not None else
                                                 ([source] if source else [])))
    if cf.from_event_id is None:
        return view
    if source is None:
        view.missing = True
        view.items = [CarryItemView(item_id=i.item_id, state=i.state, task_key=i.task_key, missing=True)
                      for i in cf.items]
        return view
    view.source = to_candidate(source, event)
    states = {i.item_id: i for i in cf.items}
    shown = set()
    for it in _next_items(source):
        st = states.get(it.id)
        view.items.append(CarryItemView(item_id=it.id, area=it.area, text=it.text,
                                        state=st.state if st else None, task_key=st.task_key if st else None))
        shown.add(it.id)
    for iid, st in states.items():          # 출처에서 지워진 항목
        if iid not in shown:
            view.items.append(CarryItemView(item_id=iid, state=st.state, task_key=st.task_key, missing=True))
    return view


def carry_counts(folder: Path, source: SourceRetro | None) -> dict[str, int] | None:
    """이 행사 회고 정리의 '지난번에 바꾸기로 한 것' 사실 카드(C1)용 수."""
    cf = read_carry(folder)
    if cf.from_event_id is None or source is None:
        return None
    states = {i.item_id: i.state for i in cf.items}
    items = _next_items(source)
    out = {"total": len(items), "반영함": 0, "일정 업무로": 0, "해당 없음": 0, "안 봄": 0}
    for it in items:
        st = states.get(it.id)
        out[st if st in out else "안 봄"] += 1
    return out


def task_key_for(from_event_id: str, item_id: str) -> str:
    return TASK_PREFIX + hashlib.sha256(f"{from_event_id}\n{item_id}".encode()).hexdigest()[:10]


def make_task(store: EventStore, event: Event, folder: Path, source: SourceRetro | None, item_id: str,
              offset_days: int, title: str | None = None) -> CarryFile:
    """이어받은 항목으로 이 행사 사용자 업무(CustomTask)를 만들고 상태를 '일정 업무로'로 둔다."""
    from app.docs.store import artifact_lock
    from app.retro import MODULE
    cf = read_carry(folder)
    if cf.from_event_id is None:
        raise rs.RetroError("먼저 지난 회고를 고르세요.", status=409, code="invalid_state")
    if source is None:
        raise rs.RetroError("고른 지난 회고를 찾을 수 없습니다(원본 없음).", status=404, code="not_found")
    item = next((i for i in _next_items(source) if i.id == item_id), None)
    if item is None:
        raise rs.RetroError("고른 회고의 '다음에 바꿀 점'에 없는 항목입니다.", status=404, code="not_found")
    if not -365 <= offset_days <= 365:
        raise rs.RetroError("업무 날짜는 행사일 기준 ±365일 안으로 정하세요.")
    name = ck.norm(title or item.text)[:120] or item.text
    key = task_key_for(cf.from_event_id, item_id)
    with store.schedule_lock(event.id):
        sf: ScheduleFile = store.read_schedule(event.id)
        if not any(c.key == key for c in sf.custom):
            sf = sf.model_copy(update={"custom": [*sf.custom, CustomTask(key=key, title=name, offset_days=offset_days,
                                                                        module=None, human_only=True)]})
            store.write_schedule(event.id, sf)
    with artifact_lock(event.id, MODULE):
        cf = read_carry(folder)
        rest = [i for i in cf.items if i.item_id != item_id]
        cf = cf.model_copy(update={"items": [*rest, CarryState(from_event_id=cf.from_event_id or "", item_id=item_id,
                                                               state="일정 업무로", task_key=key)]})
        write_carry(folder, cf)
    return cf


# ---- 오프셋 조정 제안 ------------------------------------------------------------------

def _late_tasks(source: SourceRetro) -> dict[str, tuple[int, int | None]]:
    """출처 회고에서 늦은 일수 3일 이상이고 아쉬운 점·다음에 바꿀 점 근거로 달린 업무 key →
    (늦은 일수, 출처 행사가 **실제로 쓴** 오프셋 — 사실 줄 머리 '(D-54, …)', 모르면 None)."""
    cited = {s for i in source.items if i.section in ("bad", "next") for s in i.sources}
    out: dict[str, tuple[int, int | None]] = {}
    for f in source.facts:
        if f.card == "schedule" and f.task_key and (f.late_days or 0) >= LATE_MIN and f.id in cited:
            late = f.late_days or 0
            if f.task_key not in out or late > out[f.task_key][0]:
                out[f.task_key] = (late, fx.offset_of(f))
    return out


def _all_late(source: SourceRetro) -> set[str]:
    return {f.task_key for f in source.facts
            if f.card == "schedule" and f.task_key and (f.late_days or 0) >= LATE_MIN}


def offset_suggestions(event: Event, sf: ScheduleFile, source: SourceRetro | None,
                       others: list[SourceRetro] = ()) -> OffsetView:
    from app.schedule.template import default_tasks
    view = OffsetView(from_event_id=source.id if source else None)
    if source is None or not source.facts:
        return view
    tasks = {t.key: t for t in default_tasks(event)}
    for key, (late, used_offset) in sorted(_late_tasks(source).items(), key=lambda x: -x[1][0]):
        task = tasks.get(key)
        if task is None or task.offset_days >= 0:      # 이 행사에 없는 업무·행사 당일·뒤 업무는 뺀다
            continue
        state = sf.tasks.get(key, TaskState())
        if state.removed or state.status in ("완료", "건너뜀"):
            continue
        shift = min(late, MAX_SHIFT)
        # 출처 행사가 이미 앞당겨(offset_override) 썼는데도 늦었으면 그 값에서 더 앞당긴다(등록부 기본값이 아니라)
        base = used_offset if used_offset is not None and used_offset < 0 else task.offset_days
        suggested = base - shift
        current = state.offset_override if state.offset_override is not None else task.offset_days
        if suggested >= current:                       # 이미 그만큼(또는 더) 앞당겨 있으면 늦추라고 하지 않는다
            continue
        view.suggestions.append(OffsetSuggestion(
            task_key=key, title=task.title, late_days=late, default_offset=task.offset_days, current_offset=current,
            suggested_offset=suggested, has_override=state.offset_override is not None,
            message=f"{task.title}: 지난번 {late}일 늦음 → 이번에는 {fx.d_label(current)} 대신 "
                    f"{fx.d_label(suggested)}로 시작할까요?"))
    # 같은 종류 최근 회고(같은 PC 행사, 사실 카드 있음) 3건 가운데 2건 이상에서 늦은 업무 → 기능 요청 초안 글만
    pool = [s for s in [source, *others] if s.source == "event" and s.facts and s.kind == event.kind]
    pool = sorted({s.id: s for s in pool}.values(), key=lambda s: s.date, reverse=True)[:REPEAT_WINDOW]
    if len(pool) >= REPEAT_MIN:
        counts: dict[str, int] = {}
        for s in pool:
            for k in _all_late(s):
                counts[k] = counts.get(k, 0) + 1
        for k, n in sorted(counts.items()):
            task = tasks.get(k)
            if n >= REPEAT_MIN and task is not None and task.offset_days < 0:
                view.feature_request_drafts.append(
                    f"'{task.title}' 업무가 같은 종류({event.kind}) 지난 행사 {len(pool)}건 가운데 {n}건에서 3일 이상 "
                    f"늦었습니다. 이 업무의 기본 시작 시점({fx.d_label(task.offset_days)})을 앞당기는 것을 검토해 주세요.")
    return view


def apply_patch_for(s: OffsetSuggestion) -> SchedulePatch:
    """[적용]에 쓰는 PATCH 본문(화면이 PATCH /schedule/{key}로 보낸다)."""
    return SchedulePatch(offset_override=s.suggested_offset)
