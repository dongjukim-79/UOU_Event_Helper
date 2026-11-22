"""모듈별 근거 날짜 공급 함수(docs/stage2-design.md 2-4) — registry.FACT_DATES가 이 함수들을 가리킨다.

(행사, 문서별 입력 dict) → 문서에 나와도 되는 날짜. check_document(extra_dates=...)에 넘긴다.
넘기지 않으면 '근거 없는 날짜'로 걸린다.

- 공통: D-day 일정의 날짜(옮기기 전 nominal과 주말·공휴일을 옮긴 due 모두). 사용자가 직접 옮긴 날짜
  (schedule.json의 manual_date)는 여기서 알 수 없으므로 호출자가 extra_dates로 더한다.
- 협조 공문: reply_due, requests[].due, approval_ref 안의 날짜
- 장소 확보: equipment[].due. 장소 규칙 신청 기한(묶음 venue_rules_extra 반영)과 다른 모듈 inputs
  (협조 공문 ← 장소 확보 장비 기한)는 이 시그니처로 알 수 없어 module_check.bundle_fact_dates가 더한다.
- 보도자료: release_date
"""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel

from app.checks.format_rules import find_dates
from app.contracts import DOC_INPUTS, CoopLetterInputs, PressInputs, ScheduleFile, VenueInputs
from app.events.schema import Event


def parse_inputs(module_id: str, inputs: dict | BaseModel | None) -> BaseModel | None:
    """inputs.json dict를 모듈의 *Inputs 모델로. 모델이 없는 모듈은 None."""
    model = DOC_INPUTS.get(module_id)
    if model is None:
        return None
    if isinstance(inputs, model):
        return inputs
    if isinstance(inputs, BaseModel):
        inputs = inputs.model_dump()
    return model.model_validate(inputs or {})


def schedule_dates(event: Event) -> list[date]:
    """D-day 일정의 날짜(기본 업무 기준). 순환 import를 피하려고 안에서 부른다."""
    from app.schedule.holidays import holidays
    from app.schedule.planner import plan

    view = plan(event, ScheduleFile(), event.start_date, holidays())
    out: set[date] = set()
    for t in view.tasks:
        out.add(t.due)
        out.add(t.nominal)
    return sorted(out)


def _text_dates(text: str, event: Event) -> list[date]:
    """자유 문자열('기획-123(2026. 11. 2.)') 안의 날짜. 연도가 없으면 행사 연도."""
    out: list[date] = []
    for d in find_dates(text or ""):
        try:
            out.append(date(d.year or event.start_date.year, d.month, d.day))
        except ValueError:
            continue
    return out


def common(event: Event, inputs: dict) -> list[date]:
    return schedule_dates(event)


def coop_letter(event: Event, inputs: dict) -> list[date]:
    inp = parse_inputs("coop_letter", inputs)
    assert isinstance(inp, CoopLetterInputs)
    out = schedule_dates(event)
    if inp.reply_due:
        out.append(inp.reply_due)
    out += [r.due for r in inp.requests if r.due]
    out += _text_dates(inp.approval_ref, event)
    return out


def venue(event: Event, inputs: dict) -> list[date]:
    inp = parse_inputs("venue", inputs)
    assert isinstance(inp, VenueInputs)
    return schedule_dates(event) + [r.due for r in inp.equipment if r.due]


def press(event: Event, inputs: dict) -> list[date]:
    inp = parse_inputs("press", inputs)
    assert isinstance(inp, PressInputs)
    out = schedule_dates(event)
    if inp.release_date:
        out.append(inp.release_date)
    return out


# registry.FACT_DATES에 그대로 들어가는 표
TABLE = {
    "plan": common,
    "budget_table": common,
    "coop_letter": coop_letter,
    "venue": venue,
    "scenario": common,
    "press": press,
    # 3단계 안내 문안(docs/stage3-design.md 6-6): 일정 날짜만 근거로 둔다(사실 줄의 행사일·도착 시각은 코드가 끼움)
    "notice": common,
    # 7단계 결과보고(P-10): 일정 날짜. 만족도 마감·보고일·사진 촬영일은 폴더에서 읽어
    # docs.store.EXTRA_DATES 훅으로 더한다(pipeline.ext.EXTRA_DATES['report'])
    "report": common,
}


# ---- 지난 기한(오늘 기준 주의) ----------------------------------------------------------
# 오늘에 따라 결과가 바뀌므로 저장·캐시되는 원고 검사(check_document)에 넣지 않고, 화면에 보낼 때
# (docs.api.build_view) 오늘 날짜로 덧붙인다 — 장소 기한 주의와 같은 방식.

def _dot(d: date) -> str:
    return f"{d.year}. {d.month}. {d.day}."


def _line_of(lines: list[str], d: date) -> int | None:
    """원고에서 그 날짜가 처음 나오는 줄 번호(1부터). 없으면 None."""
    for no, line in enumerate(lines, start=1):
        for x in find_dates(line):
            if (x.year is None or x.year == d.year) and x.month == d.month and x.day == d.day:
                return no
    return None


def due_findings(module_id: str, event: Event, inputs: dict | BaseModel | None, markdown: str,
                 today: date) -> list:
    """협조 공문의 회신 기한·협조 요청별 기한이 오늘보다 앞서거나 행사일보다 뒤면 주의."""
    from app.contracts import Finding

    if module_id != "coop_letter":
        return []
    try:
        inp = parse_inputs(module_id, inputs)
    except ValueError:
        return []
    if not isinstance(inp, CoopLetterInputs):
        return []
    lines = (markdown or "").splitlines()
    ev_day = event.start_date
    out: list[Finding] = []

    def add(d: date, what: str) -> None:
        if d < today:
            msg = (f"{what}({_dot(d)})이 이미 지났습니다(오늘 {_dot(today)}). 받는 부서가 회신할 수 없으니 "
                   "문서별 입력에서 기한을 고친 뒤 [입력 저장]과 [다시 만들기]를 누르세요.")
        elif d > ev_day:
            msg = (f"{what}({_dot(d)})이 행사일({_dot(ev_day)})보다 뒤입니다. 행사 전으로 고칠지 확인하세요.")
        else:
            return
        out.append(Finding(level="주의", kind="회신 기한", message=msg, line=_line_of(lines, d)))

    if inp.reply_due:
        add(inp.reply_due, "회신 기한")
    for r in inp.requests:
        if r.due:
            add(r.due, f"협조 요청({r.department or '부서'}) 기한")
    return out
