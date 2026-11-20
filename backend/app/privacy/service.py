"""개인정보 화면 조립·정산 표시·삭제 실행과 일정표 연결(docs/stage3-design.md 2-9, 7-3 8번, 8장).

일정 연결(8장):
- '차량번호·연락처 파기'(privacy_contact_purge, D+5)는 차량번호·연락처 두 범위를 다 지우면 '완료'.
- '개인정보 파기 확인'(privacy_purge, D+14)은 명단(private/roster)을 지우면 '완료'.
- '정산 완료'를 표시하면 privacy_purge 업무 날짜를 기한(표시일 + 5일)으로 옮긴다 — 사용자가 직접 옮긴 날짜는
  건드리지 않는다(앞서 이 기능이 옮긴 날짜일 때만 바꾼다). 표시를 지우면 옮긴 날짜를 되돌린다.
- 정산 표시가 없으면 기한은 D+19(업무 날짜 + 5일)로 보인다(PrivacyView.default_deadline).

잠금: 삭제는 행사 단위 PRIVACY_LOCK 안에서 명단·좌석·주차·names.json 잠금과 글 문서 모듈 잠금을 모두 쥐고 한다.
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import date, datetime
from pathlib import Path

from app.contracts import PrivacyState, PrivacyView, ScheduleFile, SchedulePatch, TaskState
from app.docs.store import artifact_lock
from app.events.schema import Event
from app.events.store import EventStore, now_kst
from app.privacy import PARKING_LOCK, PRIVACY_LOCK, ROSTER_LOCK, SEATING_LOCK, roster_path
from app.privacy import purge as pg
from app.privacy import redact, retention
from app.privacy import state as st

NAMES_LOCK = "@private"     # docs.store.save_names가 쓰는 잠금 키

SHARED_HINTS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud", "synologydrive",
                "synology drive", "nextcloud", "box sync", "mobilebackups", "naver mybox", "mybox")

NOTE_SHARED = ("행사 폴더가 OneDrive·NAS 같은 공유·동기화 폴더에 있으면 지워도 원격 버전 기록·휴지통에 남을 수 있습니다. "
               "그 서비스에서 따로 지우세요.")
NOTE_LIMITS = [
    "명단·names.json에 없는 이름(사람이 직접 쳐 넣은 이름)은 글 문서에서 찾지 못합니다. 직접 확인하세요.",
    "이름이 든 내보낸 파일(HWPX·PDF)은 지웁니다. 필요하면 표식으로 바뀐 원고에서 다시 내보내야 하며, "
    "그때는 이름이 들어가지 않습니다.",
    "휴지통이 아니라 바로 지웁니다. 디스크 덮어쓰기까지는 하지 않습니다.",
    "지출 증빙으로 올린 서명 스캔본만 private/retained/에 남깁니다(교내 3-1-26 제29조, 상위 법령 미확인).",
]


def shared_folder(root: Path | str | None) -> bool:
    """행사 루트가 공유·동기화 폴더로 보이는지 (추정 규칙: 경로 이름·네트워크 경로)."""
    if not root:
        return False
    s = str(root)
    low = s.lower()
    if s.startswith("\\\\") or s.startswith("//") or low.startswith("/volumes/") or "/mnt/" in low:
        return True
    return any(h in low for h in SHARED_HINTS)


def _read_schedule(store: EventStore | None, event: Event, folder: Path) -> ScheduleFile | None:
    if store is None:
        return None
    try:
        return store.read_schedule(event.id, folder.name)
    except (ValueError, OSError):
        return None


def _has_roster(folder: Path) -> bool:
    return roster_path(folder).exists()


def alerts(event: Event, folder: Path, today: date, *, state: PrivacyState | None = None,
           schedule: ScheduleFile | None = None) -> list[str]:
    """행사 화면·개인정보 화면에 띄울 기한 알림(값 없음). 행사 화면 통합이 이 함수를 그대로 부른다."""
    folder = Path(folder)
    try:
        state = state or st.read_state(folder)
    except ValueError:
        state = PrivacyState()
    out: list[str] = []
    try:
        its = {i.scope: i for i in pg.items(folder, rp=redact.RedactPlan())}
    except ValueError:
        its = {}
    contact_left = sum(its[s].records + its[s].files for s in pg.CONTACT_SCOPES if s in its)
    c_deadline = st.contact_deadline(event)
    if contact_left and today > c_deadline:
        out.append(f"차량번호·연락처 파기 기한({_fmt(c_deadline)})이 지났습니다. 개인정보 화면에서 지우세요.")
    elif contact_left and today >= st.contact_purge_opens(event):
        out.append(f"차량번호·연락처는 {_fmt(c_deadline)}까지 지워야 합니다.")
    deadline = st.effective_deadline(event, state, schedule)
    if _has_roster(folder) and today > deadline:
        basis = "정산 완료 표시일 + 5일" if state.settled_at else "정산 표시 없음 — D+19"
        out.append(f"명단 파기 기한({_fmt(deadline)}, {basis})이 지났습니다.")
    expired = retention.expired(retention.list_retained(folder), today)
    if expired:
        out.append(f"보존 기간이 끝난 증빙 서명 스캔본이 {len(expired)}개 있습니다.")
    return out


def _fmt(d: date) -> str:
    return f"{d.year}. {d.month}. {d.day}."


REPORT_SUBMIT_TASK = "result_report_submit"


def _suggest_photos(items: list, schedule: ScheduleFile | None) -> list:
    """사진 줄 기본값(2-7): 결과보고 결재 완료 확인(result_report_submit 완료)이 있으면 지움 권장, 없으면 남김."""
    st_ = schedule.tasks.get(REPORT_SUBMIT_TASK) if schedule is not None else None
    approved = st_ is not None and st_.status == "완료" and not st_.removed
    return [i.model_copy(update={"suggest_delete": approved}) if i.scope == pg.SCOPE_PHOTOS else i for i in items]


def build_view(event: Event, folder: Path, today: date, *, store: EventStore | None = None,
               events_root: Path | str | None = None) -> PrivacyView:
    folder = Path(folder)
    schedule = _read_schedule(store, event, folder)
    state = st.refresh(event, st.read_state(folder))
    rp = redact.plan(folder)
    items = _suggest_photos(pg.items(folder, rp=rp, today=today), schedule)
    shared = shared_folder(events_root if events_root is not None else folder.parent)
    notes = ([NOTE_SHARED] if shared else []) + NOTE_LIMITS
    book = redact.load_names(folder)
    if not book.roster_read and not book.names_read:
        notes.append("명단과 names.json이 없어 글 문서의 이름을 찾을 수 없습니다(이미 지웠으면 정상입니다).")
    if rp.unscanned:
        notes.append(f"열어 보지 못한 내보낸 파일(PDF 등) {rp.unscanned}개는 원천 원고에 이름이 있었는지로 판단합니다.")
    return PrivacyView(
        state=state,
        items=items,
        retained=retention.list_retained(folder),
        shared_folder_warning=shared,
        confirm_phrase=pg.CONFIRM_PHRASE,
        # 정산 표시 뒤에는 업무 날짜를 이 기능이 옮겼으므로 D+19 계산에 쓰지 않는다
        default_deadline=st.default_deadline(event, None if state.settled_at else schedule),
        alerts=alerts(event, folder, today, state=state, schedule=schedule),
        notes=notes,
        deletions=pg.read_records(folder),
        remote_counts=_remote_counts(folder),
    )


def _remote_counts(folder: Path) -> dict[str, int | None]:
    """'구글 쪽 남은 응답'(5단계 참석자 페이지, 마지막으로 [새로 보기]한 값, 2-9·7-3 5). 네트워크 호출 없음."""
    try:
        from app.attendee.pages import remote_summary
        return remote_summary(folder)
    except Exception:   # noqa: BLE001 — 표시 한 줄 때문에 삭제 화면이 막히지 않게
        return {}


# ---- 정산 표시 -------------------------------------------------------------------------

def mark_settled(event: Event, folder: Path, settled_on: date | None, *, store: EventStore | None = None) -> PrivacyState:
    """'정산 완료 — 명단이 더 필요 없음' 표시(None이면 지움). 기한 = 표시일 + 5일."""
    folder = Path(folder)
    with artifact_lock(event.id, PRIVACY_LOCK):
        prev = st.read_state(folder)
        state = st.refresh(event, prev.model_copy(update={"settled_at": settled_on}))
        st.write_state(folder, state)
    if store is not None:
        _move_purge_task(store, event.id, prev.deadline, state.deadline)
    return state


def _move_purge_task(store: EventStore, event_id: str, old: date | None, new: date | None) -> None:
    """privacy_purge 업무 날짜를 기한으로 옮긴다. 사용자가 직접 옮긴 날짜(이 기능이 옮긴 old가 아닌 값)는 둔다.
    일정 PATCH API와 같은 경로(schedule_lock 안 apply_patch → write_schedule)."""
    from app.schedule.planner import apply_patch

    with store.schedule_lock(event_id):
        sf = store.read_schedule(event_id)
        cur = sf.tasks.get(st.PURGE_TASK, TaskState())
        if cur.removed:
            return
        if cur.manual_date is not None and cur.manual_date != old:
            return
        if cur.manual_date == new:
            return
        patch = SchedulePatch(manual_date=new) if new is not None else SchedulePatch(clear_manual_date=True)
        store.write_schedule(event_id, apply_patch(sf, st.PURGE_TASK, patch))


def _complete_tasks(store: EventStore, event_id: str, keys: list[str], today: date | None = None) -> list[str]:
    """삭제로 끝난 업무를 '완료'로. today를 주면 끝낸 날(done_on)도 적는다(7단계, docs/stage7-design.md 1-3)."""
    from app.schedule.planner import apply_patch

    changed: list[str] = []
    with store.schedule_lock(event_id):
        sf = store.read_schedule(event_id)
        for key in keys:
            cur = sf.tasks.get(key, TaskState())
            if cur.removed or cur.status in ("완료", "건너뜀"):
                continue
            sf = apply_patch(sf, key, SchedulePatch(status="완료"), today=today)
            changed.append(key)
        if changed:
            store.write_schedule(event_id, sf)
    return changed


# ---- 삭제 -------------------------------------------------------------------------------

def _doc_modules(folder: Path) -> list[str]:
    outputs = Path(folder) / redact.OUTPUTS_DIR
    if not outputs.is_dir():
        return []
    return sorted(p.name for p in outputs.iterdir() if p.is_dir())


def run_purge(event: Event, folder: Path, scopes: list[str], confirm: str, *, store: EventStore | None = None,
              department: str = "", now: datetime | None = None, today: date | None = None) -> pg.PurgeOutcome:
    """확인 문구를 보고 지운 뒤 기록·상태·일정을 맞춘다. 문구가 다르면 PurgeConfirmError."""
    pg.check_confirm(confirm)
    scopes = pg.normalize_scopes(scopes)
    folder = Path(folder)
    now = now or now_kst()
    with ExitStack() as stack:
        stack.enter_context(artifact_lock(event.id, PRIVACY_LOCK))
        for key in (ROSTER_LOCK, SEATING_LOCK, PARKING_LOCK, NAMES_LOCK):
            stack.enter_context(artifact_lock(event.id, key))
        if pg.SCOPE_DOCS in scopes:
            for mod in _doc_modules(folder):
                stack.enter_context(artifact_lock(event.id, mod))
        outcome = pg.purge(folder, scopes, department=department, now=now)
        prev = st.read_state(folder) if _state_readable(folder) else PrivacyState()
        update: dict = {"last_purge_at": now}
        if pg.contact_done(scopes):
            update["contact_purged_at"] = now
        st.write_state(folder, st.refresh(event, prev.model_copy(update=update)))
    if store is not None:
        keys = []
        if pg.contact_done(scopes):
            keys.append(st.CONTACT_TASK)
        if pg.SCOPE_ROSTER in scopes:
            keys.append(st.PURGE_TASK)
        if keys:
            _complete_tasks(store, event.id, keys, today=today or now.date())
    return outcome


def _state_readable(folder: Path) -> bool:
    try:
        st.read_state(folder)
        return True
    except ValueError:
        return False


def set_retained_completed(event: Event, folder: Path, rel: str, completed_on: date | None):
    with artifact_lock(event.id, PRIVACY_LOCK):
        return retention.set_completed_on(folder, rel, completed_on)
