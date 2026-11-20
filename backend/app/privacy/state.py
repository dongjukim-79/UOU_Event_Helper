"""삭제 기한과 log/privacy.json(docs/stage3-design.md 2-9, 8장).

- 기한 ① 차량번호·연락처: 행사 종료일 + 5일(교내 3-1-42 제12조① "5일 이내"). 행사 다음 날부터 지울 수 있다.
- 기한 ② 나머지 명단: '정산 완료' 표시일 + 5일. 표시가 없으면 일정의 '개인정보 파기 확인'(D+14) + 5일 = D+19를
  화면에 보인다(표시용 기본값, PrivacyView.default_deadline).
- 보존(회계): 결의(기록물 처리) 완결일의 다음 학년도 3월 1일 + 5년(교내 3-1-26 제29조②). 완결일이 없으면 None.

이 모듈은 이름·연락처 같은 값을 읽지도 쓰지도 않는다. privacy.json에는 날짜만 있다.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from pydantic import ValidationError

from app.contracts import PrivacyState, ScheduleFile
from app.events.schema import Event
from app.events.store import atomic_write_text
from app.privacy import privacy_state_path

PURGE_DAYS = 5                 # 불필요하게 된 날부터 5일 이내(3-1-42 제12조①)
PURGE_TASK = "privacy_purge"   # D+14 '개인정보 파기 확인'
CONTACT_TASK = "privacy_contact_purge"   # D+5 '차량번호·연락처 파기'
RETAIN_YEARS = 5               # 3-1-26 제29조①5호 나목 — 일반 예산·회계 기록물 5년


def event_end_date(event: Event) -> date:
    """행사 종료일. 끝나는 시각이 없으면 시작일(행사 시각은 +09:00으로 저장돼 있다)."""
    return (event.ends_at or event.starts_at).date()


def contact_deadline(event: Event) -> date:
    """차량번호·연락처 파기 기한 = 행사 종료일 + 5일(2-9 기한 ①)."""
    return event_end_date(event) + timedelta(days=PURGE_DAYS)


def contact_purge_opens(event: Event) -> date:
    """차량번호·연락처를 지울 수 있게 되는 날(행사 다음 날). 화면 안내용 — 그 전에도 막지는 않는다."""
    return event_end_date(event) + timedelta(days=1)


def _purge_task_offset() -> int:
    from app.modules import registry
    for m in registry.all_modules():
        for t in m.schedule:
            if t.key == PURGE_TASK:
                return t.offset_days
    return 14


def default_deadline(event: Event, schedule: ScheduleFile | None = None) -> date:
    """정산 표시가 없을 때 보이는 명단 기한 = '개인정보 파기 확인' 업무 날짜 + 5일(기본 D+19).

    사용자가 그 업무 날짜를 직접 옮겼으면(manual_date) 그 날짜 + 5일. 오프셋을 바꿨으면(7단계 offset_override —
    일정 화면이 그 값으로 날짜를 옮긴다) 그 오프셋으로(일정 날짜와 파기 기한이 어긋나지 않게).
    """
    st = schedule.tasks.get(PURGE_TASK) if schedule is not None else None
    if st is not None and st.manual_date is not None:
        base = st.manual_date
    else:
        offset = st.offset_override if st is not None and st.offset_override is not None else _purge_task_offset()
        base = event.start_date + timedelta(days=offset)
    return base + timedelta(days=PURGE_DAYS)


def settled_deadline(settled_on: date) -> date:
    return settled_on + timedelta(days=PURGE_DAYS)


def retain_until(completed_on: date | None) -> date | None:
    """보존 만료일 = 완결일의 다음 학년도 3월 1일부터 5년(그날 만료). 학년도는 3월 1일에 시작한다.

    2026-11-20 완결 → 다음 학년도 시작 2027-03-01 → 2032-03-01.
    2027-02-10 완결(2026학년도) → 2027-03-01 → 2032-03-01. 2027-03-01 완결 → 2028-03-01 → 2033-03-01.
    """
    if completed_on is None:
        return None
    next_year_start = completed_on.year + 1 if completed_on.month >= 3 else completed_on.year
    return date(next_year_start + RETAIN_YEARS, 3, 1)


# ---- log/privacy.json ---------------------------------------------------------------

def read_state(folder: Path) -> PrivacyState:
    """없으면 기본값. 깨졌으면 ValueError(화면에 고칠 방법을 알린다)."""
    path = privacy_state_path(folder)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return PrivacyState()
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError("log/privacy.json을 읽을 수 없습니다") from e
    try:
        return PrivacyState.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise ValueError("log/privacy.json이 손상됐습니다. 파일을 지우면 정산 표시만 사라집니다") from e


def write_state(folder: Path, state: PrivacyState) -> None:
    atomic_write_text(privacy_state_path(folder), state.model_dump_json(indent=2) + "\n")


def refresh(event: Event, state: PrivacyState) -> PrivacyState:
    """행사 날짜·정산 표시에서 기한을 다시 계산한다(행사일을 옮기면 기한도 따라간다)."""
    return state.model_copy(update={
        "contact_deadline": contact_deadline(event),
        "deadline": settled_deadline(state.settled_at) if state.settled_at else None,
    })


def effective_deadline(event: Event, state: PrivacyState, schedule: ScheduleFile | None = None) -> date:
    """명단 기한: 정산 표시가 있으면 그날 + 5일, 없으면 D+19."""
    return settled_deadline(state.settled_at) if state.settled_at else default_deadline(event, schedule)
