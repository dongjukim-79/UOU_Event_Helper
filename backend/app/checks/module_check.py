"""모듈 단위 검사 진입점(docs/stage2-design.md 2-4·6-3) — 파이프라인·저장 API가 부른다.

모듈 선언(check·sub_checks), 양식 묶음 설정(BundleOptions), 근거 날짜(registry.FACT_DATES)를 모아
facts.check_document에 넘긴다.

- 같은 문서 안의 구획(장소 확보의 '협조 공문 초안')은 그 제목부터 끝까지를 sub_checks 프로필로 따로 검사한다.
- 별도 파일인 부속 산출물(계획서의 내부결재 기안 본문 approval_body.md)은 part='approval_body'로 부른다.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from pydantic import BaseModel

from app.checks.fact_dates import parse_inputs
from app.checks.facts import check_document
from app.checks.quality import venue_deadline_findings
from app.contracts import BundleOptions, CheckOptions, Finding, PlanInputs, PressInputs, VenueInputs
from app.events.schema import Event

# sub_checks 키 → 같은 문서 안 구획의 Markdown 제목(이 말이 든 제목부터 문서 끝까지).
# 여기 없는 키(approval_body)는 별도 파일이다.
SUB_SECTIONS: dict[str, str] = {"letter": "협조 공문 초안"}

# 묶음 require_end_mark 덮어쓰기를 받는 문서 꼴. 보도자료·시나리오는 '끝.'을 보지 않는다(6-3).
_END_OVERRIDABLE = {"report", "table", "official"}


def effective_options(module_id: str, bundle: BundleOptions | None = None, part: str | None = None) -> CheckOptions:
    """모듈 선언의 검사 설정에 묶음 설정을 얹는다. part는 sub_checks 키."""
    from app.modules import registry

    m = registry.get(module_id)
    if m is None:
        return CheckOptions()
    if part is not None:
        base = m.sub_checks.get(part) or m.check or CheckOptions()
    else:
        base = m.check or CheckOptions()
    if part is None and bundle is not None and module_id in bundle.require_end_mark \
            and m.doc_kind in _END_OVERRIDABLE:
        on = bool(bundle.require_end_mark[module_id])
        base = base.model_copy(update={
            "require_end_mark": on,
            "profile": base.profile.model_copy(update={"end_mark": on}),
        })
    return base


def fact_dates(module_id: str, event: Event, inputs: dict | BaseModel | None = None) -> list[date]:
    """registry.FACT_DATES의 근거 날짜. 등록이 없으면 빈 목록."""
    from app.modules import registry

    fn = registry.FACT_DATES.get(module_id)
    if fn is None:
        return []
    if isinstance(inputs, BaseModel):
        inputs = inputs.model_dump()
    return list(fn(event, inputs or {}))


def bundle_fact_dates(
    module_id: str,
    event: Event,
    inputs: dict | BaseModel | None = None,
    bundle: BundleOptions | None = None,
    related_inputs: Mapping[str, dict | BaseModel | None] | None = None,
) -> list[date]:
    """FACT_DATES 시그니처(Event, dict)로는 알 수 없는 근거 날짜(2-4).

    - 장소 확보: 장소 규칙(venue_rules)이 묶음 venue_rules_extra까지 보고 계산한 신청 기한(옮기기 전·후)과,
      관리부서 확인 할 일의 날짜.
    - 다른 모듈 inputs를 읽는 문서(reads_inputs, 예: 협조 공문 ← 장소 확보): 그 inputs의 장비 요청 기한.
      협조 공문 〔표:협조〕가 장소 확보 장비 요청 기한을 행 기한으로 넣는다.
    """
    from app.modules import registry

    bundle = bundle if bundle is not None else BundleOptions()
    related = dict(related_inputs or {})
    out: list[date] = []
    if module_id == "venue":
        from app.blocks import venue_rules as vr
        from app.schedule.holidays import holidays
        from app.schedule.planner import shift_to_workday

        inp = parse_inputs("venue", inputs)
        assert isinstance(inp, VenueInputs)
        result = vr.venue_rule(event, inp, bundle.venue_rules_extra)
        out += vr.fact_dates(result)
        task = vr.manager_check_task(result, event.start_date)
        if task is not None:
            d = event.start_date + timedelta(days=task.offset_days)
            out += [d, shift_to_workday(d, holidays())]
    m = registry.get(module_id)
    if m is not None and "venue" in m.reads_inputs and "venue" in related:
        vin = parse_inputs("venue", related["venue"])
        assert isinstance(vin, VenueInputs)
        out += [e.due for e in vin.equipment if e.due]
    return out


def extra_amounts_for(module_id: str, inputs: dict | BaseModel | None,
                      related_inputs: Mapping[str, dict | BaseModel | None] | None = None) -> list[int]:
    """예산 밖에서 문서에 나와도 되는 금액(경진대회 상금·상금×팀 수).

    보도자료는 예산 금액을 쓰지 않는다(quality.check_press_money). 공개하는 시상금만 예외라
    사후형 '주요 결과'에 적힌 금액과, 계획서 inputs의 시상 내역(related_inputs['plan']이 있을 때)을 돌려준다."""
    if module_id == "press":
        return _press_amounts(inputs, related_inputs)
    if module_id != "plan":
        return []
    return _award_amounts(inputs)


def _press_amounts(inputs: dict | BaseModel | None,
                   related_inputs: Mapping[str, dict | BaseModel | None] | None) -> list[int]:
    from app.checks.facts import _MONEY, money_value

    inp = parse_inputs("press", inputs)
    assert isinstance(inp, PressInputs)
    out: list[int] = []
    if inp.mode == "사후":
        for r in inp.results:
            out += [money_value(m.group(1)) for m in _MONEY.finditer(r.text)]
    plan = (related_inputs or {}).get("plan")
    if plan is not None:
        out += _award_amounts(plan)
    return out


def _award_amounts(inputs: dict | BaseModel | None) -> list[int]:
    inp = parse_inputs("plan", inputs)
    assert isinstance(inp, PlanInputs)
    out: list[int] = []
    for a in inp.awards:
        if a.prize:
            out += [a.prize, a.prize * a.teams]
    total = sum(a.prize * a.teams for a in inp.awards)
    if total:
        out.append(total)
    return out


def _letter_options(module_id: str, opts: CheckOptions, event: Event,
                    inputs: dict | BaseModel | None) -> CheckOptions:
    """장소 확보 '협조 공문 초안'은 사용 일시를 준비 시작~정리 끝(설치·철수 포함)으로 쓴다.
    준비 시작이 행사 시작과 다르면 행사 시작 시각이 공문에 없는 게 맞으므로 '시각' 필수 사실을 뺀다
    (종단 확인 2026-11-16: 13:00~18:00으로 바르게 써도 '시작 시각 14:00 없음' 오류가 났다).
    행사 시각은 같은 문서의 정리표가 담는다."""
    if module_id != "venue" or "time" not in opts.required_facts:
        return opts
    inp = parse_inputs("venue", inputs)
    assert isinstance(inp, VenueInputs)
    if not inp.setup_from or inp.setup_from == event.starts_at.strftime("%H:%M"):
        return opts
    return opts.model_copy(update={"required_facts": [f for f in opts.required_facts if f != "time"]})


def find_section(markdown: str, heading: str) -> int | None:
    """제목('#'으로 시작)에 heading이 든 첫 줄(0부터). 없으면 None."""
    for i, line in enumerate(markdown.split("\n")):
        s = line.lstrip()
        if s.startswith("#") and heading in s:
            return i
    return None


def check_split(
    markdown: str,
    event: Event,
    main: CheckOptions,
    sub: CheckOptions,
    start: int,
    *,
    sub_label: str = "",
    extra_dates: Iterable[date] = (),
    bundle: BundleOptions | None = None,
    module_id: str | None = None,
    extra_amounts: Iterable[int] = (),
    extra_people: Iterable[int] = (),
) -> list[Finding]:
    """문서를 start 줄(0부터) 앞뒤로 나눠 앞은 main, 뒤는 sub 설정으로 검사한다.
    뒤 구획의 줄 번호는 원고 기준으로 되돌리고, 줄 없는 항목(필수 사실 누락)에는 구획 이름을 붙인다."""
    lines = markdown.split("\n")
    head, tail = "\n".join(lines[:start]), "\n".join(lines[start:])
    kw = dict(extra_dates=list(extra_dates), bundle=bundle, module_id=module_id,
              extra_amounts=list(extra_amounts), extra_people=list(extra_people))
    out = check_document(head, event, main, **kw)
    for f in check_document(tail, event, sub, **kw):
        if f.line is not None:
            f = f.model_copy(update={"line": f.line + start})
        elif sub_label:
            f = f.model_copy(update={"message": f"[{sub_label}] {f.message}"})
        out.append(f)
    return sorted(out, key=lambda f: (f.line is not None, f.line or 0))


def check_module_document(
    module_id: str,
    markdown: str,
    event: Event,
    inputs: dict | BaseModel | None = None,
    bundle: BundleOptions | None = None,
    *,
    part: str | None = None,
    extra_dates: Iterable[date] = (),
    today: date | None = None,
    venue_deadline: date | None = None,
    related_inputs: Mapping[str, dict | BaseModel | None] | None = None,
    extra_people: Iterable[int] = (),
    extra_amounts: Iterable[int] = (),
) -> list[Finding]:
    """모듈 문서 하나를 검사한다(문서를 고치지 않는다).

    - bundle이 None이면 BundleOptions() 기본값으로 2단계 규칙을 켠다.
    - part='approval_body'처럼 별도 파일 부속 산출물은 sub_checks[part]로 전체를 검사한다.
    - part가 None이고 모듈에 SUB_SECTIONS 구획이 있으면 그 제목부터는 구획 설정으로 검사한다.
    - extra_dates: 근거 날짜 추가(일정에서 사용자가 직접 옮긴 날짜 등). FACT_DATES 날짜에 더한다.
    - related_inputs: 이 모듈이 읽는 다른 모듈의 inputs({'venue': {...}}). 협조 공문은 장소 확보 장비 기한을 쓴다.
      장소 규칙 기한(묶음 venue_rules_extra 반영)은 bundle로 따로 계산해 더한다(bundle_fact_dates).
    - venue_deadline·today를 주면 장소 기한 주의를 덧붙인다(기한 계산은 장소 규칙이 한다).
    - 7단계(P-10): extra_people·extra_amounts는 행사 폴더에서 읽은 허용 인원·금액(docs.store.EXTRA_PEOPLE·
      EXTRA_AMOUNTS 훅 — 결과보고의 출석·응답 수, 확정 영수증 합계). extra_amounts_for 결과에 더한다.
    """
    from app.modules import registry

    bundle = bundle if bundle is not None else BundleOptions()
    dates = (fact_dates(module_id, event, inputs)
             + bundle_fact_dates(module_id, event, inputs, bundle, related_inputs)
             + list(extra_dates))
    amounts = extra_amounts_for(module_id, inputs, related_inputs) + [int(a) for a in extra_amounts]
    opts = effective_options(module_id, bundle, part)
    kw = dict(bundle=bundle, module_id=module_id, extra_amounts=amounts, extra_people=list(extra_people))

    out: list[Finding] | None = None
    m = registry.get(module_id)
    if part is None and m is not None:
        for key, heading in SUB_SECTIONS.items():
            if key not in m.sub_checks:
                continue
            start = find_section(markdown, heading)
            if start is None or start == 0:
                continue
            sub = _letter_options(module_id, effective_options(module_id, bundle, key), event, inputs)
            out = check_split(markdown, event, opts, sub, start,
                              sub_label=heading, extra_dates=dates, **kw)
            break
    if out is None:
        out = check_document(markdown, event, opts, dates, **kw)
    if m is not None and m.doc_kind == "message" and part is None:
        # 3단계 안내 문안 프로필 규칙(문자 길이·끼움 칸, stage3-design 6-6) — app.checks.message
        from app.checks.message import message_findings
        out = sorted(out + message_findings(markdown, inputs),
                     key=lambda f: (f.line is not None, f.line or 0))
    if venue_deadline is not None and today is not None:
        out = venue_deadline_findings(venue_deadline, today) + out
    return out
