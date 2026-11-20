"""장소 사용 신청 규칙 — 시설 × 신청자 신분 × 대외 사용자 → 신청 기한·경유·제출처.

근거(docs/stage2-design.md 3-4, decisions.md 5장):
- 대학회관 해송홀: 사용 7일 전. 교내행사 경유 — 전임교원 교무처장 / 직원 총무처장 / 학생 학생복지처장.
  제출처 총무처(시설관리팀). 대외 기관·단체에 대한 별도 기한 규정 없음(7일). (3-1-16 제4조)
- 학생회관 공연장·전시실: 사용 7일 전, 대외 기관·단체가 사용자면 1개월 전. 경유 — 교원 교무처장 /
  직원 총무처장 / 학생 학생지원처장. 제출처 학생지원처(학생복지팀). (3-1-21 제4조)
- 체육관: 1주일 전, 대외 기관·단체가 사용자면 1개월 전. 경유 — 학생 학생복지부(현 명칭은 관리부서
  확인 필요) / 교직원 없음. 제출처 총무처(시설관리팀). (3-1-17 제10조 1호·2호)
- 그 밖의 시설(강의실·세미나실 등): 양식 묶음 options.venue_rules_extra의 부서별 등록값.
  등록이 없으면 D-7 기본값, 제출처는 '관리부서 확인'이고 일정표에 '관리부서 확인' 할 일을 만든다.

기한 날짜가 주말·공휴일이면 앞 평일로 당긴다. 학외 참석자 여부(audience.external)는 기한과 무관하다.
"""
from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from app.contracts import ApplicantRole, CustomTask, Finding, VenueInputs, VenueRule
from app.events.schema import Event, format_date_ko
from app.schedule.holidays import holidays
from app.schedule.planner import shift_to_workday

MANAGER_CHECK = "관리부서 확인"
DEFAULT_LEAD_DAYS = 7
ALERT_WITHIN_DAYS = 3          # 기한이 이 날수 안이면 '주의'(3-4 기한 알림)
MANAGER_CHECK_TASK_KEY = "venue_manager_check"

RuleSource = Literal["규정", "등록", "기본"]


@dataclass(frozen=True)
class BuiltinRule:
    """규정에 있는 시설 하나의 규칙."""
    key: str                                    # 내부 키(VenueKind 값과 같게)
    name: str                                   # 표시 이름
    aliases: tuple[str, ...]                    # 시설명에 이 말이 들어 있으면 이 시설로 본다
    lead_days: int                              # 교직원·학생 신청 기한(일)
    lead_label: str                             # 화면·문서 표기 ('사용 7일 전')
    external_months: int | None                 # 대외 기관·단체가 사용자일 때 n개월 전(None이면 별도 규정 없음)
    via: dict[str, str]                         # 신분 → 교내행사 경유("" = 경유 없음)
    submit_to: str                              # 제출처
    basis: str                                  # 근거 조문
    notes: dict[str, str] = field(default_factory=dict)   # 신분 → 덧붙일 주의 문구
    # 이름으로 찾을 때 별칭과 함께 이 말 중 하나가 있어야 한다(규정이 그 시설의 일부에만 적용될 때)
    requires_any: tuple[str, ...] = ()


BUILTIN_RULES: tuple[BuiltinRule, ...] = (
    BuiltinRule(
        key="해송홀", name="대학회관 해송홀", aliases=("해송홀",),
        lead_days=7, lead_label="사용 7일 전", external_months=None,
        via={"전임교원": "교무처장", "비전임교원": "확인 필요", "직원": "총무처장", "학생": "학생복지처장"},
        submit_to="총무처(시설관리팀)", basis="3-1-16 제4조",
        notes={"비전임교원": "규정은 전임교원의 경유만 정한다 — 비전임교원의 경유처는 확인 필요"},
    ),
    BuiltinRule(
        key="학생회관", name="학생회관 공연장·전시실", aliases=("학생회관",),
        lead_days=7, lead_label="사용 7일 전", external_months=1,
        via={"전임교원": "교무처장", "비전임교원": "교무처장", "직원": "총무처장", "학생": "학생지원처장"},
        submit_to="학생지원처(학생복지팀)", basis="3-1-21 제4조",
        requires_any=("공연장", "전시실"),     # 3-1-21은 공연장·전시실에만 적용(세미나실 등 제외)
    ),
    BuiltinRule(
        key="체육관", name="체육관", aliases=("체육관",),
        lead_days=7, lead_label="사용 1주일 전", external_months=1,
        via={"전임교원": "", "비전임교원": "", "직원": "", "학생": "학생복지부"},
        submit_to="총무처(시설관리팀)", basis="3-1-17 제10조 1호·2호",
        notes={"학생": "규정의 '학생복지부'는 현 명칭이 아닐 수 있다 — 관리부서 확인 필요"},
    ),
)

_BY_KEY = {r.key: r for r in BUILTIN_RULES}
# 규정이 없는 일반 시설 종류. 이 값이면 장소 이름으로 다시 찾아본다.
_GENERIC_KINDS = {"강의실", "회의실", "강당", "외부", "기타", ""}
# 사용자가 고른 일반 종류. 이름에 '학생회관'·'체육관'이 들어 있어도 규정 시설로 보지 않는다
# ('학생회관 3층 세미나실'(회의실), '체육관 앞 잔디광장'(외부)). 등록 시설(venue_rules_extra)은 찾는다.
_EXPLICIT_GENERIC_KINDS = {"강의실", "회의실", "강당", "외부"}


@dataclass(frozen=True)
class VenueRuleResult:
    """한 행사의 장소 신청 규칙 계산 결과."""
    facility: str                   # 문서에 쓸 시설 이름
    source: RuleSource              # 규정 / 부서별 등록값 / 기본값(D-7)
    lead_days: int                  # 행사일에서 거슬러 올라간 날수(1개월이면 실제 날수)
    lead_label: str                 # '사용 7일 전' / '사용 1개월 전' …
    nominal_deadline: date          # 옮기기 전 기한
    deadline: date                  # 주말·공휴일이면 앞 평일로 당긴 기한
    shifted: bool
    via: str                        # 경유("" = 없음)
    submit_to: str                  # 제출처
    method: str = ""                # 신청 방법(등록 시설만)
    basis: str = ""                 # 근거 조문(규정 시설만)
    notes: tuple[str, ...] = ()     # '확인 필요' 문구
    needs_manager_check: bool = False   # 일정표에 '관리부서 확인' 할 일을 만들어야 함

    @property
    def deadline_text(self) -> str:
        return format_date_ko(self.deadline)

    @property
    def via_text(self) -> str:
        return self.via or "없음"


def _months_before(d: date, months: int) -> date:
    y, m = d.year, d.month - months
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _norm(s: str) -> str:
    return "".join(s.split())


def match_builtin(name: str | None) -> BuiltinRule | None:
    """시설 이름(또는 VenueKind 값)에서 규정 시설을 찾는다.

    키와 같으면 그 시설. 아니면 별칭이 이름에 들어 있고, requires_any가 있으면 그 말도 함께 있어야 한다.
    """
    if not name:
        return None
    n = _norm(name)
    if n in _BY_KEY:
        return _BY_KEY[n]
    for r in BUILTIN_RULES:
        if any(a in n for a in r.aliases) and (not r.requires_any or any(w in n for w in r.requires_any)):
            return r
    return None


def _is_exact(name: str | None, rule: BuiltinRule) -> bool:
    """이름이 규정 시설 키·표시 이름과 같은지(추정이 아닌지)."""
    n = _norm(name or "")
    return n in {_norm(rule.key), _norm(rule.name)}


def match_extra(name: str | None, extra: Iterable[VenueRule]) -> VenueRule | None:
    """부서별 등록 시설. 이름이 같으면 먼저, 없으면 등록 이름이 장소 이름에 들어 있는 것."""
    if not name:
        return None
    n = _norm(name)
    rules = [r for r in extra if _norm(r.facility)]
    for r in rules:
        if _norm(r.facility) == n:
            return r
    for r in rules:
        if _norm(r.facility) in n:
            return r
    return None


def resolve_facility(event: Event, inputs: VenueInputs | None = None,
                     extra: Iterable[VenueRule] = ()) -> tuple[str, BuiltinRule | VenueRule | None]:
    """신청할 시설과 그 규칙을 정한다.

    순서: inputs.facility(등록값 → 규정) → venue.kind가 규정 시설이면 그것 → 장소 이름(등록값 → 규정).
    venue.kind가 일반 종류(강의실·회의실·강당·외부)면 장소 이름으로 규정 시설을 찾지 않는다.
    """
    extra = list(extra)
    inputs = inputs or VenueInputs()
    if inputs.facility:
        rule = match_extra(inputs.facility, extra) or match_builtin(inputs.facility)
        return inputs.facility, rule
    kind = event.venue.kind
    if kind not in _GENERIC_KINDS:
        rule = match_builtin(kind)
        if rule is not None:
            return event.venue.name or rule.name, rule
    name = event.venue.name
    rule = match_extra(name, extra)
    if rule is None and kind not in _EXPLICIT_GENERIC_KINDS:
        rule = match_builtin(name)
    return name or kind, rule


def _inferred_by_name(event: Event, inputs: VenueInputs, rule: BuiltinRule) -> str | None:
    """규정 시설을 이름 별칭으로 추정했으면 그 이름. 키·종류로 정했으면 None."""
    if inputs.facility:
        return None if _is_exact(inputs.facility, rule) else inputs.facility
    if event.venue.kind == rule.key:
        return None
    return None if _is_exact(event.venue.name, rule) else event.venue.name


def venue_rule(event: Event, inputs: VenueInputs | None = None, extra: Iterable[VenueRule] = (),
               holiday_set: set[date] | None = None) -> VenueRuleResult:
    """시설 × 신분 × 대외 사용자 → 기한·경유·제출처."""
    inputs = inputs or VenueInputs()
    hs = holidays() if holiday_set is None else holiday_set
    event_day = event.start_date
    facility, rule = resolve_facility(event, inputs, extra)
    role: ApplicantRole = inputs.applicant_role
    notes: list[str] = []

    if isinstance(rule, BuiltinRule):
        guessed = _inferred_by_name(event, inputs, rule)
        if guessed:
            notes.append(f"장소 이름 '{guessed}'에서 '{rule.name}' 규정 시설로 판정했다 — 시설 판정 확인 필요")
        if inputs.external_org_user and rule.external_months:
            nominal = _months_before(event_day, rule.external_months)
            label = f"사용 {rule.external_months}개월 전(대외 기관·단체 사용)"
        else:
            nominal = event_day - timedelta(days=rule.lead_days)
            label = rule.lead_label
        if inputs.external_org_user:
            via = ""
            notes.append("대외 기관·단체가 직접 사용할 때의 경유는 규정에 없다 — 관리부서 확인 필요")
            if not rule.external_months:
                notes.append("대외 기관·단체 사용에 대한 별도 기한 규정이 없어 교내 기한(7일 전)을 적용했다")
        else:
            via = rule.via.get(role, "")
            if role in rule.notes:
                notes.append(rule.notes[role])
        source: RuleSource = "규정"
        submit_to, method, basis, need_check = rule.submit_to, "", rule.basis, False
    elif isinstance(rule, VenueRule):
        lead = rule.lead_days if rule.lead_days is not None else DEFAULT_LEAD_DAYS
        nominal = event_day - timedelta(days=lead)
        label = f"사용 {lead}일 전" + ("" if rule.lead_days is not None else "(기본값)")
        source = "등록"
        via, method, basis = rule.via, rule.method, ""
        submit_to = rule.manager_dept or MANAGER_CHECK
        need_check = not rule.manager_dept
        if need_check:
            notes.append("등록된 관리부서가 없다 — 관리부서 확인 필요")
    else:
        nominal = event_day - timedelta(days=DEFAULT_LEAD_DAYS)
        label = f"사용 {DEFAULT_LEAD_DAYS}일 전(기본값)"
        source = "기본"
        via, method, basis = "", "", ""
        submit_to, need_check = MANAGER_CHECK, True
        notes.append("규정·등록값이 없는 시설이다 — 신청 기한·방법·제출처를 관리부서에 확인")

    deadline = shift_to_workday(nominal, hs)
    return VenueRuleResult(
        facility=facility, source=source, lead_days=(event_day - nominal).days, lead_label=label,
        nominal_deadline=nominal, deadline=deadline, shifted=deadline != nominal,
        via=via, submit_to=submit_to, method=method, basis=basis,
        notes=tuple(notes), needs_manager_check=need_check,
    )


def deadline_finding(result: VenueRuleResult, today: date) -> Finding | None:
    """기한이 지났거나 3일 안이면 '장소 기한' 주의(6-2)."""
    left = (result.deadline - today).days
    if left > ALERT_WITHIN_DAYS:
        return None
    if left < 0:
        msg = f"장소 신청 기한({result.deadline_text}, {result.lead_label})이 {-left}일 지났습니다."
    elif left == 0:
        msg = f"장소 신청 기한({result.deadline_text}, {result.lead_label})이 오늘입니다."
    else:
        msg = f"장소 신청 기한({result.deadline_text}, {result.lead_label})이 {left}일 남았습니다."
    return Finding(level="주의", kind="장소 기한", message=msg)


def manager_check_task(result: VenueRuleResult, event_day: date) -> CustomTask | None:
    """등록값이 없는 시설이면 일정표에 넣을 '관리부서 확인' 할 일. 신청 기한보다 7일 앞에 둔다."""
    if not result.needs_manager_check:
        return None
    offset = -((event_day - result.nominal_deadline).days + 7)
    return CustomTask(
        key=MANAGER_CHECK_TASK_KEY,
        title=f"장소 관리부서 확인({result.facility}: 신청 기한·방법·제출처)",
        offset_days=offset, module="venue", human_only=True,
    )


def fact_dates(result: VenueRuleResult) -> list[date]:
    """사실 대조의 근거 날짜(2-4): 계산한 신청 기한(옮기기 전·후)."""
    return sorted({result.deadline, result.nominal_deadline})


def rules_table() -> list[dict]:
    """화면 표시용 규정 시설 표(조문과 함께)."""
    return [
        {
            "key": r.key, "name": r.name, "lead_label": r.lead_label,
            "external": f"{r.external_months}개월 전" if r.external_months else "별도 규정 없음(7일)",
            "via": {k: (v or "없음") for k, v in r.via.items()},
            "submit_to": r.submit_to, "basis": r.basis, "notes": dict(r.notes),
        }
        for r in BUILTIN_RULES
    ]
