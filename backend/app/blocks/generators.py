"""고정 블록 내용 생성기 — 숫자·날짜·개인정보가 들어가는 표와 줄을 코드가 만든다(2-3, 10장 범위 표).

여기서 만든 내용은 AI에게 보내지 않는다. AI 원고의 표식 자리에 fill.insert_blocks가 끼운다.
이름(내빈·사회자)은 event.json·inputs.json에 없고 행사 폴더의 private/names.json에서 온 값을
호출자가 넘긴다.

표기 규칙:
- 날짜 '2026. 12. 4.(금)', 시각 24시각제 '14:00'(학교 서식, 3-1-26 제7조③).
- 곱셈은 문서용 '×'. 금액 칸은 쉼표 숫자.
- 금액 한글 병기는 양식 묶음 money_hangul을 따른다(기본: 공문·계획서 본문 켬, 표 안 끔).
- 예산표 합계 행 위치는 묶음 total_row(기본 아래).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel

from app.blocks.markers import affiliation_key, guest_key
from app.blocks.money import money_hangul_on, money_text, times_text
from app.blocks.venue_rules import VenueRuleResult, venue_rule
from app.contracts import (
    Attachment,
    Award,
    BudgetInputs,
    BundleOptions,
    CoopLetterInputs,
    CoopRequest,
    Finding,
    Guest,
    McInfo,
    PlanInputs,
    PlannedTask,
    PressInputs,
    Profile,
    ScenarioInputs,
    VenueInputs,
)
from app.events.schema import BudgetItem, Event, ProgramItem, format_date_ko
from app.pipeline import ext as _ext

CHECK = "[확인 필요]"
TALK_KINDS = {"세미나", "워크숍", "공유회"}
AWARD_KINDS = {"경진대회"}
DEFAULT_FACILITY_DEPT = "시설관리팀"
VENUE_LETTER_INCLUDED = "장소 사용 공문에 포함"


def _check(what: str) -> str:
    return f"[확인 필요: {what}]"


# ---- Markdown 표 ---------------------------------------------------------------

def cell(value: object) -> str:
    """표 칸 값. '|'와 줄바꿈이 표를 깨지 않게 바꾼다."""
    s = "" if value is None else str(value)
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def md_table(header: list[str], rows: Iterable[list[object]]) -> str:
    lines = ["| " + " | ".join(cell(h) for h in header) + " |",
             "| " + " | ".join("---" for _ in header) + " |"]
    for r in rows:
        cells = [cell(c) for c in r] + [""] * (len(header) - len(r))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _num(n: int) -> str:
    return f"{n:,}"


# ---- 시각 ------------------------------------------------------------------------

def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def event_time_text(event: Event) -> str:
    """'2026. 12. 4.(금) 14:00~17:00'. 종료일이 다르면 양쪽 날짜를 쓴다."""
    start = event.starts_at
    s = f"{format_date_ko(start.date())} {start:%H:%M}"
    if event.ends_at is None:
        return s
    end = event.ends_at
    if end.date() == start.date():
        return f"{s}~{end:%H:%M}"
    return f"{s} ~ {format_date_ko(end.date())} {end:%H:%M}"


@dataclass(frozen=True)
class ProgramRow:
    section: str
    start: str
    end: str | None
    minutes: int | None
    title: str
    owner: str
    note: str
    affiliation: str
    topic: str

    @property
    def time_text(self) -> str:
        return f"{self.start}~{self.end}" if self.end else self.start


def program_rows(event: Event) -> list[ProgramRow]:
    """진행 순서와 계산한 분. 끝 시각이 없으면 다음 순서의 시작, 마지막이면 행사 종료 시각까지."""
    items: list[ProgramItem] = list(event.program)
    end_of_event = None
    if event.ends_at is not None and event.ends_at.date() == event.starts_at.date():
        end_of_event = event.ends_at.strftime("%H:%M")
    out: list[ProgramRow] = []
    for i, it in enumerate(items):
        end = it.end
        if end is None:
            end_for_minutes = items[i + 1].start if i + 1 < len(items) else end_of_event
        else:
            end_for_minutes = end
        minutes = None
        if end_for_minutes is not None and _minutes(end_for_minutes) >= _minutes(it.start):
            minutes = _minutes(end_for_minutes) - _minutes(it.start)
        out.append(ProgramRow(
            section=it.section, start=it.start, end=end, minutes=minutes, title=it.title,
            owner=it.owner, note=it.note, affiliation=it.affiliation, topic=it.topic,
        ))
    return out


# ---- 〔표:개요〕 ------------------------------------------------------------------

def overview_rows(event: Event, *, money_hangul: bool = False) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = [
        ("행사명", event.title),
        ("일시", event_time_text(event)),
        ("장소", event.venue.name or CHECK),
    ]
    if event.audience.description:
        rows.append(("대상", event.audience.description))
    if event.audience.capacity is not None:
        rows.append(("인원", f"{event.audience.capacity:,}명"))
    if event.organizer.department:
        rows.append(("주최", event.organizer.department))
    if event.organizer.co_hosts:
        rows.append(("공동 주최", ", ".join(event.organizer.co_hosts)))
    total = event.budget.total
    if total:
        money = money_text(total, money_hangul)
        if event.budget.source:
            money += f"(재원: {event.budget.source})"
        rows.append(("소요 예산", money))
    return rows


def overview_block(event: Event, options: BundleOptions | None = None, module_id: str = "plan") -> str:
    """개요. 묶음 overview_style이 table이면 2열 표, lines면 'ㅇ 항목: 내용' 줄."""
    options = options or BundleOptions()
    if options.overview_style == "lines":
        hangul = money_hangul_on(options.money_hangul, module_id, in_table=False)
        return "\n".join(f"ㅇ {k}: {v}" for k, v in overview_rows(event, money_hangul=hangul))
    hangul = money_hangul_on(options.money_hangul, module_id, in_table=True)
    return md_table(["구분", "내용"], [[k, v] for k, v in overview_rows(event, money_hangul=hangul)])


# ---- 〔표:진행〕·〔표:발표〕 ----------------------------------------------------------

def program_table(event: Event) -> str:
    """시각 | 분 | 순서 | 담당 | 비고. 구획(section)이 하나라도 있으면 맨 앞에 구분 열을 두고 구획 첫 행에만 쓴다."""
    rows = program_rows(event)
    if not rows:
        return _check("진행 순서")
    with_section = any(r.section for r in rows)
    header = (["구분"] if with_section else []) + ["시각", "분", "순서", "담당", "비고"]
    body: list[list[object]] = []
    prev = None
    for r in rows:
        line: list[object] = []
        if with_section:
            line.append(r.section if r.section != prev else "")
            prev = r.section
        line += [r.time_text, "" if r.minutes is None else r.minutes, r.title, r.owner, r.note]
        body.append(line)
    return md_table(header, body)


def talk_rows(event: Event) -> list[ProgramRow]:
    """발표 행: 소속이나 주제가 있는 진행 항목."""
    return [r for r in program_rows(event) if r.affiliation or r.topic]


def talks_table(event: Event) -> str:
    """연번 | 순서 | 소속 | 주제 | 분. 발표 행이 없으면 빈 문자열."""
    rows = talk_rows(event)
    if not rows:
        return ""
    return md_table(["연번", "순서", "소속", "주제", "분"],
                    [[i, r.title, r.affiliation, r.topic, "" if r.minutes is None else r.minutes]
                     for i, r in enumerate(rows, start=1)])


# ---- 〔표:예산〕 ------------------------------------------------------------------

def basis_text(item: BudgetItem) -> str:
    """산출근거: '5,000원 × 40명' + 보충."""
    s = times_text(item.unit_price, item.quantity, item.unit)
    return f"{s}, {item.basis}" if item.basis else s


def budget_table(items: list[BudgetItem], *, total_row: str = "bottom",
                 money_hangul_in_table: bool = False, source: str = "") -> str:
    """연번 | 항목 | 산출근거 | 금액(원) | 비고 + (비목 소계) + 합계 행. 재원이 있으면 표 아래 한 줄."""
    if not items:
        return _check("예산 항목")
    header = ["연번", "항목", "산출근거", "금액(원)", "비고"]
    body: list[list[object]] = []
    if any(i.category for i in items):
        groups: dict[str, list[BudgetItem]] = {}
        for it in items:
            groups.setdefault(it.category or "기타", []).append(it)
        n = 0
        for cat, group in groups.items():
            for it in group:
                n += 1
                body.append([n, it.name, basis_text(it), _num(it.amount), it.note])
            body.append(["소계", cat, "", _num(sum(i.amount for i in group)), ""])
    else:
        for n, it in enumerate(items, start=1):
            body.append([n, it.name, basis_text(it), _num(it.amount), it.note])
    total = sum(i.amount for i in items)
    total_cell = _num(total)
    if money_hangul_in_table:
        total_cell = money_text(total, True)
    total_line: list[object] = ["합계", "", "", total_cell, ""]
    if total_row == "top":
        rows = [total_line] + body
    else:
        # bottom: 마지막 행. keep: Markdown에서는 계산 순서(아래)로 두고, 내보내기에서 kordoc에
        # --total-row keep으로 넘겨 견본·kordoc이 위치를 정한다(5-1). Markdown 순서는 bottom과 같다.
        rows = body + [total_line]
    out = md_table(header, rows)
    if source:
        out += f"\n\n재원: {source}"
    return out


def budget_block(event: Event, options: BundleOptions | None = None) -> str:
    options = options or BundleOptions()
    return budget_table(event.budget.items, total_row=options.total_row,
                        money_hangul_in_table=bool(options.money_hangul.get("in_tables", False)),
                        source=event.budget.source)


def budget_document(event: Event, options: BundleOptions | None = None) -> str:
    """행사 예산표 문서 전체(3-2). AI 호출 없이 코드가 만든다."""
    return f"# {event.title} 예산표\n\n{budget_block(event, options)}\n"


# ---- 〔표:시상〕 ------------------------------------------------------------------

def awards_table(awards: list[Award]) -> str:
    """연번 | 상명 | 팀 수 | 상금(원) | 계(원) + 합계 행. 시상 내역이 없으면 빈 문자열."""
    if not awards:
        return ""
    body: list[list[object]] = [[i, a.name, a.teams, _num(a.prize), _num(a.prize * a.teams)]
                                for i, a in enumerate(awards, start=1)]
    body.append(["합계", "", sum(a.teams for a in awards), "",
                 _num(sum(a.prize * a.teams for a in awards))])
    return md_table(["연번", "상명", "팀 수", "상금(원)", "계(원)"], body)


# ---- 〔표:협조〕 ------------------------------------------------------------------

def coop_rows(requests: Iterable[CoopRequest], equipment: Iterable[CoopRequest] = (),
              venue_letter_done: bool = False) -> list[CoopRequest]:
    """협조 요청 행. 장소 확보의 장비·집기 요청은 부서(빈칸이면 시설관리팀)별로 한 행에 합친다.

    장소 공문을 이미 만들었으면 장비 요청을 다시 넣지 않고 '장소 사용 공문에 포함'만 표시한다(3-3).
    """
    rows = [r.model_copy() for r in requests]
    merged: dict[str, list[CoopRequest]] = {}
    for e in equipment:
        merged.setdefault(e.department or DEFAULT_FACILITY_DEPT, []).append(e)
    for dept, eqs in merged.items():
        text = VENUE_LETTER_INCLUDED if venue_letter_done else "장비·집기: " + ", ".join(e.request for e in eqs)
        dues = [e.due for e in eqs if e.due is not None]
        methods = [e.reply_method for e in eqs if e.reply_method]
        same = next((r for r in rows if r.department == dept), None)
        if same is not None:
            same.request = f"{same.request}; {text}" if same.request else text
            if same.due is None and dues and not venue_letter_done:
                same.due = min(dues)
        else:
            rows.append(CoopRequest(
                department=dept, request=text,
                due=None if venue_letter_done or not dues else min(dues),
                reply_method="" if venue_letter_done else (methods[0] if methods else ""),
            ))
    return rows


def coop_table(rows: list[CoopRequest]) -> str:
    """연번 | 부서 | 요청 내용 | 기한 | 회신 방법."""
    if not rows:
        return _check("협조 요청 사항")
    return md_table(["연번", "부서", "요청 내용", "기한", "회신 방법"],
                    [[i, r.department, r.request, format_date_ko(r.due) if r.due else "", r.reply_method]
                     for i, r in enumerate(rows, start=1)])


# ---- 〔표:장소〕 ------------------------------------------------------------------

def use_time_text(event: Event, inputs: VenueInputs) -> str:
    """사용 일자·시간. 설치·철수 시간이 있으면 사용 시간에 넣고 행사 시간을 괄호로 덧붙인다."""
    start = event.starts_at.strftime("%H:%M")
    end = event.ends_at.strftime("%H:%M") if event.ends_at and event.ends_at.date() == event.start_date else None
    use_from = inputs.setup_from or start
    use_to = inputs.teardown_to or end
    s = f"{format_date_ko(event.start_date)} {use_from}" + (f"~{use_to}" if use_to else "")
    if (use_from, use_to) != (start, end):
        s += f"(행사 {start}" + (f"~{end}" if end else "") + ")"
    return s


def deadline_text(rule: VenueRuleResult) -> str:
    s = f"{rule.deadline_text}까지({rule.lead_label}"
    if rule.shifted:
        s += ", 주말·공휴일이라 앞 평일로 당김"
    if rule.basis:
        s += f", {rule.basis}"
    return s + ")"


def venue_rows(event: Event, inputs: VenueInputs, rule: VenueRuleResult,
               purpose: str = "", content: str = "") -> list[tuple[str, str]]:
    """신청 6항목(해송홀 규정 제4조 기재사항 순서) + 신청 기한·경유·제출처·지원 요청.

    사용 목적·사용 내용은 AI가 쓰는 1문장이다. 비어 있으면 행사 목적·개요로 채운다.
    """
    route = f"경유 {rule.via_text} / 제출 {rule.submit_to}"
    if rule.method:
        route += f" / 방법 {rule.method}"
    if rule.notes:
        route += " ※ " + "; ".join(rule.notes)
    cap = event.audience.capacity
    return [
        ("행사명", event.title),           # 정리표만 따로 봐도 어느 행사인지 알게(사실 대조의 필수 사실)
        ("시설", rule.facility),
        ("사용 목적", purpose or event.purpose or CHECK),
        ("사용 내용", content or event.summary or CHECK),
        ("사용 일자·시간", use_time_text(event, inputs)),
        ("참석 대상", event.audience.description or CHECK),
        ("인원", f"{cap:,}명" if cap is not None else CHECK),
        ("신청 기한", deadline_text(rule)),
        ("경유·제출처", route),
        ("지원 요청(장비·집기)", ", ".join(e.request for e in inputs.equipment) or "없음"),
    ]


def venue_table(event: Event, inputs: VenueInputs, rule: VenueRuleResult,
                purpose: str = "", content: str = "") -> str:
    return md_table(["항목", "내용"], [[k, v] for k, v in venue_rows(event, inputs, rule, purpose, content)])


# ---- 줄 단위 칸: 〔연락처〕·〔사회자〕·〔내빈:n〕 ------------------------------------------

def contact_text(profile: Profile) -> str:
    """'기획팀 김가상(052-000-0000)'. 프로필이 비었으면 확인 필요."""
    head = " ".join(p for p in [profile.department, profile.name] if p)
    if profile.phone:
        head = f"{head}({profile.phone})" if head else profile.phone
    return head or _check("연락처")


def person_text(affiliation: str, position: str, name: str, what: str) -> str:
    """'소속 직위 이름'. 이름이 없으면 그 자리를 확인 필요로."""
    parts = [p for p in [affiliation, position] if p]
    parts.append(name or _check(f"{what} 이름"))
    return " ".join(parts)


def mc_text(mc: McInfo, name: str = "") -> str:
    return person_text(mc.affiliation, mc.position, name, "사회자")


def guest_text(guest: Guest, name: str = "") -> str:
    return person_text(guest.affiliation, guest.position, name, f"내빈 {guest.no}")


def affiliation_text(guest: Guest) -> str:
    """〔소속:n〕 칸. 소속이 비었으면 확인 필요로."""
    return guest.affiliation.strip() or _check(f"내빈 {guest.no} 소속")


# ---- 줄 묶음: 〔일정〕·〔붙임〕·〔머리〕·〔사실〕, 칸: 〔관련〕·〔회신〕 --------------------------

MILESTONE_KEYS = ("internal_approval", "coop_letter", "venue_request", "venue_deadline",
                  "promo", "recruit_open", "recruit_close", "rehearsal")


def pick_milestones(tasks: Iterable[PlannedTask], event_day: date, limit: int = 5) -> list[PlannedTask]:
    """행정사항(추진 일정)에 넣을 마일스톤 3~5개. 행사 전·건너뛰지 않은 업무 중 주요 업무를 먼저 고른다."""
    cands = [t for t in tasks if t.due < event_day and t.status != "건너뜀"]
    main = [t for t in cands if t.key in MILESTONE_KEYS]
    rest = sorted((t for t in cands if t.key not in MILESTONE_KEYS), key=lambda t: t.due)
    chosen = (main + rest[: max(0, 3 - len(main))])[:limit]
    return sorted(chosen, key=lambda t: (t.due, t.key))


# 일정표 이름에 붙은 화면용 안내(괄호)를 뺀 문서용 이름. 계획서 행정사항에 '(일찍 예약 권장)'이 그대로
# 실려 AI 검토가 매번 지적했다(종단 확인 2026-11-16). 사용자가 만든 업무(custom)는 이름을 그대로 쓴다.
DOC_TASK_TITLES = {
    "venue_request": "장소 확보 신청",
    "venue_deadline": "장소 사용 신청 마감",
}


def doc_task_title(t: PlannedTask) -> str:
    """문서(계획서 행정사항)에 쓸 업무 이름."""
    if not t.custom and t.key in DOC_TASK_TITLES:
        return DOC_TASK_TITLES[t.key]
    return t.title


def schedule_lines(tasks: Iterable[PlannedTask]) -> str:
    """'ㅇ 2026. 10. 30.(금): 내부결재 상신' 줄."""
    return "\n".join(f"ㅇ {format_date_ko(t.due)}: {doc_task_title(t)}" for t in tasks)


def attachment_lines(items: Iterable[Attachment], end_mark: bool = False) -> str:
    """붙임 목록. 공문 본문이면 마지막에 한 자(두 칸) 띄우고 '끝.'(3-1-26 제13조①)."""
    items = list(items)
    if not items:
        return ""
    lines = []
    for i, a in enumerate(items, start=1):
        head = "붙임  " if i == 1 else "      "
        lines.append(f"{head}{i}. {a.name} {a.count}부.")
    if end_mark:
        lines[-1] += "  끝."
    return "\n".join(lines)


def letter_head(recipients: Iterable[str], subject: str, default_to: str = "수신자 참조") -> str:
    """공문 두문의 수신·제목 줄. 수신 부서가 여럿이면 '수신자 참조(…)'."""
    rs = [r for r in recipients if r]
    if len(rs) == 1:
        to = rs[0]
    elif rs:
        to = f"수신자 참조({', '.join(rs)})"
    else:
        to = default_to
    return f"수신  {to}\n제목  {subject}"


def related_text(approval_ref: str, title: str) -> str:
    """'관련' 줄 내용. 내부결재 번호가 비면 빈 문자열(호출자가 '주의'를 단다)."""
    if not approval_ref:
        return ""
    return f"{approval_ref}, \"{title} 계획(안)\""


def letter_fact_lines(event: Event, indent: str = "  ") -> str:
    """공문 2.의 가~라 사실 줄."""
    cap = event.audience.capacity
    return "\n".join([
        f"{indent}가. 행사명: {event.title}",
        f"{indent}나. 일시: {event_time_text(event)}",
        f"{indent}다. 장소: {event.venue.name or CHECK}",
        f"{indent}라. 참석 인원: {f'{cap:,}명' if cap is not None else CHECK}",
    ])


def reply_text(reply_due: date | None, reply_method: str) -> str:
    """'2026. 11. 20.(금)까지 전자우편'."""
    due = format_date_ko(reply_due) if reply_due else _check("회신 기한")
    return f"{due}까지 {reply_method}".rstrip() if reply_method else f"{due}까지"


def press_head(profile: Profile, release_date: date | None) -> str:
    dept = profile.department or _check("발신 부서")
    when = format_date_ko(release_date) if release_date else _check("배포일")
    return f"보도자료  {dept} / 배포일 {when}"


# ---- 내부결재 기안 본문(계획서 부속, 3-1) -----------------------------------------------

def program_summary(event: Event, limit: int = 6) -> str:
    titles = [p.title for p in event.program if p.title]
    if not titles:
        return event.summary or CHECK
    s = ", ".join(titles[:limit])
    return s + (" 등" if len(titles) > limit else "")


def _end_sentence(text: str) -> str:
    """기안 전문이 '…바랍니다'처럼 마침표 없이 끝나면 '.'을 붙인다(AI가 가끔 뺀다 — 종단 확인 2026-11-16)."""
    t = (text or "").strip()
    return t + "." if t and t[-1] in "다요" else t


def approval_body(event: Event, plan: PlanInputs | None = None, budget: BudgetInputs | None = None,
                  intro: str = "", options: BundleOptions | None = None, end_mark: bool = True) -> str:
    """전자결재 '내부결재' 기안 본문. 코드가 사실·재원 줄을 채우고 AI는 전문 1문장(intro)만 쓴다."""
    plan = plan or PlanInputs()
    budget = budget or BudgetInputs()
    options = options or BundleOptions()
    hangul = money_hangul_on(options.money_hangul, "plan", in_table=False)
    aud = event.audience
    target = aud.description or CHECK
    if aud.capacity is not None:
        target += f"({aud.capacity:,}명)"
    attach = attachment_lines([Attachment(name=f"{event.title} 계획(안)")], end_mark=end_mark)
    lines = [
        "수신  내부결재",
        f"제목  {event.title} 계획",
        "",
        f"{_end_sentence(intro) or CHECK}  - 아 래 -",
        "",
        f"1. 운영기간: {plan.operation_period or event_time_text(event)}",
        f"2. 대상: {target}",
        f"3. 주요내용: {plan.main_content or program_summary(event)}",
        f"4. 소요예산: {money_text(event.budget.total, hangul) if event.budget.items else _check('소요예산')}",
        f"5. 재원 상세 내용: {budget.funding_detail or CHECK}",
        "",
        attach,
    ]
    return "\n".join(lines) + "\n"


# ---- 모듈별 블록 묶음 -----------------------------------------------------------------

@dataclass
class BlockContext:
    """블록을 만드는 데 필요한 값. 이름(guest_names·mc_name)은 private/names.json에서 온다."""
    event: Event
    module_id: str
    inputs: BaseModel | dict | None = None          # 이 모듈의 *Inputs(또는 그 dict)
    options: BundleOptions = field(default_factory=BundleOptions)
    profile: Profile = field(default_factory=Profile)
    guest_names: Mapping[int, str] = field(default_factory=dict)
    mc_name: str = ""
    venue_inputs: VenueInputs | None = None          # 협조 공문이 읽는 장소 확보 inputs.json
    venue_letter_done: bool = False                  # 장소 공문을 이미 만들었는지(협조 표 중복 방지)
    tasks: list[PlannedTask] = field(default_factory=list)   # 계획서 행정사항용 일정
    holiday_set: set[date] | None = None
    venue_purpose: str = ""                          # 장소 정리표의 사용 목적(AI 1문장)
    venue_content: str = ""                          # 장소 정리표의 사용 내용(AI 1문장)
    official_to_default: str = "수신자 참조"          # official.json to_default
    # 7단계(P-10, 질문 16): 결과보고 사실 묶음(contracts.ReportFacts). 결과보고일 때만 채운다(메타만 읽은 값)
    report_facts: object | None = None


@dataclass
class BuiltBlocks:
    blocks: dict[str, str]                           # 표식 key → 끼울 내용
    findings: list[Finding] = field(default_factory=list)   # 입력 부족 등 '주의'
    venue_rule: VenueRuleResult | None = None


def _inputs(ctx: BlockContext, model: type[BaseModel]):
    if ctx.inputs is None:
        return model()
    if isinstance(ctx.inputs, model):
        return ctx.inputs
    if isinstance(ctx.inputs, BaseModel):
        return model.model_validate(ctx.inputs.model_dump())
    return model.model_validate(ctx.inputs)


def _end_mark(ctx: BlockContext, default: bool) -> bool:
    return ctx.options.require_end_mark.get(ctx.module_id, default)


def build_blocks(ctx: BlockContext) -> BuiltBlocks:
    """모듈의 고정 블록을 모두 만든다.

    골격·원고에 표식이 있어도 남지 않도록 그 모듈이 쓸 수 있는 표식은 늘 key를 넣는다.
    - 행사에 필요한데 입력이 빈 것: '[확인 필요: …]'(발표 정보·시상 내역·추진 일정).
    - 없으면 그만인 것(붙임 없음·장비 요청 없음·행사 종류와 맞지 않는 발표·시상): 빈 내용. 끼우면
      표식이 지워진다(경계 주석은 남아 나중에 다시 채울 수 있다).
    """
    ev, mid, opt = ctx.event, ctx.module_id, ctx.options
    b: dict[str, str] = {}
    notes: list[Finding] = []
    rule = None

    if mid == "plan":
        pin = _inputs(ctx, PlanInputs)
        b["표:개요"] = overview_block(ev, opt, mid)
        b["표:진행"] = program_table(ev)
        talks = talks_table(ev)
        b["표:발표"] = talks or (_check("발표 정보(소속·주제)") if ev.kind in TALK_KINDS else "")
        b["표:예산"] = budget_block(ev, opt)
        awards = awards_table(pin.awards)
        b["표:시상"] = awards or (_check("시상 내역") if ev.kind in AWARD_KINDS else "")
        milestones = pick_milestones(ctx.tasks, ev.start_date)
        b["일정"] = schedule_lines(milestones) if milestones else _check("추진 일정")
        b["붙임"] = attachment_lines(pin.attachments, _end_mark(ctx, False))
    elif mid == "budget_table":
        b["표:예산"] = budget_block(ev, opt)
    elif mid == "coop_letter":
        cin = _inputs(ctx, CoopLetterInputs)
        equipment = ctx.venue_inputs.equipment if ctx.venue_inputs else []
        b["머리"] = letter_head(cin.recipients, f"{ev.title} 개최에 따른 업무 협조 요청", ctx.official_to_default)
        b["관련"] = related_text(cin.approval_ref, ev.title)
        if not cin.approval_ref:
            notes.append(Finding(level="주의", kind="고정 블록",
                                 message="관련 내부결재 번호가 비어 있어 '관련' 줄을 비워 두었습니다."))
        b["사실"] = letter_fact_lines(ev)
        b["회신"] = reply_text(cin.reply_due, cin.reply_method)
        b["표:협조"] = coop_table(coop_rows(cin.requests, equipment, ctx.venue_letter_done))
        b["연락처"] = contact_text(ctx.profile)
        attach = [Attachment(name="부서별 업무 협조 요청 내용"), Attachment(name=f"{ev.title} 계획(안)")]
        b["붙임"] = attachment_lines(attach + list(cin.attachments), _end_mark(ctx, True))
    elif mid == "venue":
        vin = _inputs(ctx, VenueInputs)
        rule = venue_rule(ev, vin, opt.venue_rules_extra, ctx.holiday_set)
        b["표:장소"] = venue_table(ev, vin, rule, ctx.venue_purpose, ctx.venue_content)
        to = _check("관리부서") if rule.needs_manager_check else rule.submit_to
        b["머리"] = letter_head([to], f"{ev.title} 관련 {rule.facility} 사용 협조 요청", ctx.official_to_default)
        if rule.needs_manager_check:
            notes.append(Finding(level="주의", kind="고정 블록",
                                 message=f"'{rule.facility}'의 관리부서(제출처)가 등록되어 있지 않아 공문 수신을 "
                                         "[확인 필요]로 두었습니다. 양식 묶음의 장소 규칙에 관리부서를 등록하세요."))
        b["사실"] = letter_fact_lines(ev)
        b["연락처"] = contact_text(ctx.profile)
        # 장비 요청이 없으면 붙임 표·붙임 목록은 빈 내용(표식만 지운다). 이때 '끝.'은 본문 끝에 AI가 쓴다.
        attach: list[Attachment] = []
        b["표:협조"] = coop_table(coop_rows([], vin.equipment)) if vin.equipment else ""
        if vin.equipment:
            attach.append(Attachment(name="장비·집기 지원 요청 내용"))
        b["붙임"] = attachment_lines(attach, _end_mark(ctx, True))
    elif mid == "scenario":
        sin = _inputs(ctx, ScenarioInputs)
        b["표:진행"] = program_table(ev)
        b["사회자"] = mc_text(sin.mc, ctx.mc_name)
        for g in sin.guests:
            b[guest_key(g.no)] = guest_text(g, ctx.guest_names.get(g.no, ""))
            # 〔소속:n〕(질문 6): 외부 공급자에 소속을 보내지 않았을 때 AI가 쓴 소속 자리. 공급자와 상관없이 늘 만든다
            b[affiliation_key(g.no)] = affiliation_text(g)
    elif mid == "press":
        pin2 = _inputs(ctx, PressInputs)
        b["머리"] = press_head(ctx.profile, pin2.release_date)
        b["연락처"] = contact_text(ctx.profile)
    elif mid == "notice":   # 3단계 안내 문안 — 블록 내용은 안내 갈래(app.notice.blocks)가 만든다
        from app.notice.blocks import notice_blocks
        b.update(notice_blocks(ev, ctx.inputs, ctx.profile))
    elif (ext_blocks := _ext.lookup(_ext.BLOCKS, mid)) is not None:
        # 7단계 결과보고(P-10): 모든 part(상세·요약)의 블록을 모듈 전용 패키지가 함께 만든다(ctx.report_facts)
        got, more = ext_blocks(ctx)
        b.update(got)
        notes.extend(more)
    return BuiltBlocks(blocks=b, findings=notes, venue_rule=rule)


def block_dates(ctx: BlockContext) -> list[date]:
    """블록이 문서에 쓰는 날짜 중 행사일이 아닌 것(사실 대조 근거 날짜 extra_dates용, 2-4).

    장소 신청 기한, 계획서 행정사항 날짜, 협조 요청 기한·회신 기한, 보도자료 배포일.
    """
    built = build_blocks(ctx)
    dates: set[date] = set()
    if built.venue_rule is not None:
        dates |= {built.venue_rule.deadline, built.venue_rule.nominal_deadline}
    mid = ctx.module_id
    if mid == "plan":
        dates |= {t.due for t in pick_milestones(ctx.tasks, ctx.event.start_date)}
    elif mid == "coop_letter":
        cin = _inputs(ctx, CoopLetterInputs)
        dates |= {r.due for r in cin.requests if r.due}
        if ctx.venue_inputs:
            dates |= {r.due for r in ctx.venue_inputs.equipment if r.due}
        if cin.reply_due:
            dates.add(cin.reply_due)
    elif mid == "venue":
        dates |= {r.due for r in _inputs(ctx, VenueInputs).equipment if r.due}
    elif mid == "press":
        rd = _inputs(ctx, PressInputs).release_date
        if rd:
            dates.add(rd)
    elif (ext_dates := _ext.lookup(_ext.BLOCK_DATES, mid)) is not None:
        dates |= set(ext_dates(ctx))
    return sorted(dates)


__all__ = [
    "BlockContext", "BuiltBlocks", "build_blocks", "approval_body", "budget_document",
    "overview_block", "program_table", "talks_table", "budget_table", "budget_block", "awards_table",
    "coop_rows", "coop_table", "venue_table", "contact_text", "mc_text", "guest_text", "affiliation_text",
    "pick_milestones", "doc_task_title", "schedule_lines", "attachment_lines", "letter_head", "related_text",
    "letter_fact_lines", "reply_text", "press_head", "md_table", "event_time_text", "block_dates",
]
