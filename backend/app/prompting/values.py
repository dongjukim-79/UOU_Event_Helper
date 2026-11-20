"""지침 자리표시자 값과 조건부 구획 키를 행사·문서별 입력에서 만든다.

- 값은 모두 코드가 계산한 사실(요일·합계·시간대 등)이다. AI에게는 사용자 메시지의 '행사 사실' 표(`facts`)와
  골격의 고정 줄(수신·제목·사실 줄·붙임 줄 등)로 나간다.
- **이름은 넣지 않는다**: 내빈·사회자는 소속·직위·순서만, 연락처는 〔연락처〕 표식 자리로(2-3).
  예외로 시나리오의 진행 순서 '담당'(program.owner)은 넣는다 — 외부 공급자로 갈 때는 router가 가린다
  (H 단위가 program.owner를 router.generate의 names로 넘긴다).
- 날짜는 평문('2026. 3. 19.(목)')으로만 쓴다. 이스케이프는 내보내기 단계가 한다(2-2).
- 다른 단위가 계산하는 값은 인자로 받는다: D-day 마일스톤(`milestones`, 일정 planner), 장소 규칙의
  제출처·기한·경유(`extra`의 venue_* 키, I 단위 venue_rules).
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, datetime

from pydantic import BaseModel

from app.contracts import (
    DOC_INPUTS, BundleOptions, CoopLetterInputs, PlanInputs, PressInputs, ScenarioInputs, VenueInputs,
)
from app.blocks.money import money_hangul_on, money_text
from app.events.schema import Event, derived, format_date_ko
from app.prompting.template import PromptError
from app.pipeline import ext as _ext

# 장소 확보 모듈이 extra로 받아야 하는 값(I 단위 venue_rules 결과)
VENUE_EXTRA_KEYS = ("venue_submit_to", "venue_deadline", "venue_via")

# 문서별 '끝.' 기본값(4-1 require_end_mark): 공문 본문만 True
END_MARK_DEFAULT = {"coop_letter": True, "venue": True}

STYLE_KEYS: dict[str, tuple[str, ...]] = {
    "plan": ("style:report",),
    "budget_table": (),
    "coop_letter": ("style:official",),
    "venue": ("style:report", "style:official"),
    "scenario": ("style:scenario",),
    "press": ("style:press",),
    "notice": (),          # 3단계 안내 문안 — 문체는 notice/writer.md에 둔다
    "poster": ("style:promo",),   # 4단계 홍보물 문구(docs/stage4-design.md 3-1 'AI' — common/style.md만 쓴다)
    "banner": ("style:promo",),
    "report": ("style:report",),          # 7단계 결과보고 상세·1장 요약(지침 열쇠, pipeline.context.prompt_key)
    "report_summary": ("style:report",),
}


# ---- 작은 서식 도우미 ---------------------------------------------------------

def won(n: int) -> str:
    return f"{n:,}원"


def _cell(v: object) -> str:
    s = "" if v is None else str(v)
    return s.replace("\r", " ").replace("\n", " ").replace("|", "/").strip()


def md_table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """GFM 표. 칸의 줄바꿈·세로 막대는 표를 깨므로 바꾼다."""
    lines = ["| " + " | ".join(_cell(h) for h in header) + " |",
             "| " + " | ".join("---" for _ in header) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(_cell(c) for c in r) + " |")
    return "\n".join(lines)


def fact_table(rows: Iterable[tuple[str, object]]) -> str:
    """'항목 | 값' 2열 표. 값이 빈 행은 뺀다."""
    kept = [(k, v) for k, v in rows if v not in (None, "", [])]
    return md_table(("항목", "값"), kept)


def _ampm(hhmm: str) -> str:
    return "오전" if int(hhmm[:2]) < 12 else "오후"


def time_of_day(event: Event) -> str:
    start = event.starts_at.strftime("%H:%M")
    a = _ampm(start)
    if event.ends_at is None:
        return a
    b = _ampm(event.ends_at.strftime("%H:%M"))
    return a if a == b else f"{a}~{b}"


def datetime_text(event: Event) -> str:
    """'2026. 3. 19.(목) 14:00~16:00'. 끝나는 날이 다르면 양쪽 날짜를 쓴다."""
    start = event.starts_at
    s = f"{format_date_ko(start.date())} {start:%H:%M}"
    end = event.ends_at
    if end is None:
        return s
    if end.date() == start.date():
        return f"{s}~{end:%H:%M}"
    return f"{s} ~ {format_date_ko(end.date())} {end:%H:%M}"


def clock_ko(hhmm: str) -> str:
    """'14:10' → '오후 2시 10분', '12:00' → '오후 12시', '09:30' → '오전 9시 30분'(보도자료 시각 표기)."""
    h, m = int(hhmm[:2]), int(hhmm[3:5])
    word = "오전" if h < 12 else "오후"
    h12 = h if h <= 12 else h - 12
    if h12 == 0:
        h12 = 12
    return f"{word} {h12}시" + (f" {m}분" if m else "")


def press_time_text(event: Event) -> str:
    """보도자료용 시각 범위 '오후 2시~오후 4시 30분'. 끝나는 날이 다르면 시작 시각만."""
    s = clock_ko(event.starts_at.strftime("%H:%M"))
    end = event.ends_at
    if end is None or end.date() != event.starts_at.date():
        return s
    return f"{s}~{clock_ko(end.strftime('%H:%M'))}"


def _date_or(v: date | datetime | str | None, missing: str) -> str:
    if v is None or v == "":
        return missing
    if isinstance(v, datetime):
        return format_date_ko(v.date())
    if isinstance(v, date):
        return format_date_ko(v)
    return str(v)


def capacity_text(event: Event) -> str:
    cap = event.audience.capacity
    return f"{cap}명" if cap is not None else "[확인 필요: 인원]"


def audience_text(event: Event) -> str:
    desc = event.audience.description.strip()
    cap = event.audience.capacity
    if desc and cap is not None:
        return f"{desc}({cap}명)"
    if cap is not None:
        return f"{cap}명"
    return desc or "[확인 필요: 대상·인원]"


def attachment_lines(items: Sequence[tuple[str, int]], *, end_mark: bool) -> str:
    """공문식 붙임 줄. 하나면 번호 없이, 여럿이면 1. 2. …. end_mark면 마지막 줄 끝에 두 칸 띄우고 '끝.'."""
    if not items:
        return ""
    tail = "  끝." if end_mark else ""
    if len(items) == 1:
        name, count = items[0]
        return f"붙임  {name} {count}부.{tail}"
    lines = []
    for i, (name, count) in enumerate(items, 1):
        prefix = "붙임  " if i == 1 else "      "
        lines.append(f"{prefix}{i}. {name} {count}부.")
    lines[-1] += tail
    return "\n".join(lines)


def _inputs(module_id: str, inputs: BaseModel | Mapping | None) -> BaseModel | None:
    model = DOC_INPUTS.get(module_id)
    if model is None:
        return None
    if inputs is None:
        return model()
    if isinstance(inputs, model):
        return inputs
    if isinstance(inputs, BaseModel):
        return model.model_validate(inputs.model_dump())
    return model.model_validate(dict(inputs))


def end_mark_enabled(module_id: str, options: BundleOptions | None) -> bool:
    opts = options or BundleOptions()
    return opts.require_end_mark.get(module_id, END_MARK_DEFAULT.get(module_id, False))


# ---- 행사 사실 표 ---------------------------------------------------------------

def event_fact_rows(event: Event) -> list[tuple[str, object]]:
    d = derived(event)
    rows: list[tuple[str, object]] = [
        ("행사명", event.title),
        ("행사 종류", event.kind),
        ("목적", event.purpose),
        ("개요", event.summary),
        ("일시", datetime_text(event)),
        ("요일", d["weekday"]),
        ("시간대", time_of_day(event)),
    ]
    if d.get("duration_minutes"):
        rows.append(("소요 시간", f"{d['duration_minutes']}분"))
    rows += [
        ("장소", event.venue.name),
        ("대상", event.audience.description),
        ("인원(정원)", f"{event.audience.capacity}명" if event.audience.capacity is not None else ""),
        ("학외 참석자", "포함" if event.audience.external else ""),
        ("주관 부서", event.organizer.department),
        ("공동주관", ", ".join(event.organizer.co_hosts)),
    ]
    if event.budget.items:
        rows.append(("예산 합계", won(event.budget.total)))
    if event.budget.source:
        rows.append(("재원", event.budget.source))
    return rows


def program_table(event: Event, *, include_owner: bool, spoken: bool = False,
                  masked_affiliations: Mapping[str, str] | None = None) -> str:
    """지침에 싣는 진행 순서 표. spoken이면 '말로 쓴 시각'(오후 1시 10분~오후 3시 40분) 열을 더한다.

    보도자료·대본 멘트는 시각을 말로 쓰는데, 24시각제 값만 주면 AI가 바꾸다 틀렸다
    (종단 확인 2026-11-16 2차: 13:10~15:40 → '오후 1시 10분부터 2시 40분까지', 6회 중 3회).
    masked_affiliations: 발표 소속 칸에서 가릴 소속 → 대신 쓸 글(시나리오 외부 공급자, 질문 6). 긴 것부터 바꾼다.
    """
    masks = sorted((masked_affiliations or {}).items(), key=lambda kv: -len(kv[0]))
    header = (["시각"] + (["말로 쓴 시각"] if spoken else []) + ["구획", "순서", "발표 소속", "발표 주제"]
              + (["담당"] if include_owner else []))
    rows = []
    for p in event.program:
        t = p.start + (f"~{p.end}" if p.end else "")
        row = [t]
        if spoken:
            row.append(clock_ko(p.start) + (f"~{clock_ko(p.end)}" if p.end else ""))
        aff = p.affiliation
        for raw, label in masks:
            aff = aff.replace(raw, label)
        row += [p.section, p.title, aff, p.topic]
        if include_owner:
            row.append(p.owner)
        rows.append(row)
    return md_table(header, rows)


MilestoneValue = tuple[date, str] | tuple[date, str, str]
DONE_STATUS = "완료"
DONE_SUFFIX = " (완료)"


def plan_milestones(milestones: Sequence[MilestoneValue], today: date | None = None) -> list[tuple[date, str, bool]]:
    """행정사항에 실을 마일스톤 → (날짜, 할 일, 완료 여부).

    - 셋째 값(업무 상태)이 '완료'면 완료로 표시한다(지난 날짜여도 남긴다 — 실제 처리 표기).
    - today를 주면, 오늘보다 이른 날짜인데 완료가 아닌 일정은 뺀다. 지난 날짜를 앞으로 할 일처럼
      적지 않게 하려는 것이다(종단 확인 2026-11-16). 상태를 모르는 (날짜, 할 일) 두 값짜리도 같다.
    - today가 없으면 날짜로는 거르지 않는다(예전 동작).
    """
    out: list[tuple[date, str, bool]] = []
    for m in milestones:
        d, title = m[0], m[1]
        done = len(m) > 2 and m[2] == DONE_STATUS   # type: ignore[misc]
        if not done and today is not None and d < today:
            continue
        out.append((d, title, done))
    return out


# 외부 공급자에 소속을 보내지 않을 때 켜는 지침 구획 키(prompts/scenario/writer.md, 질문 6)
AFFILIATION_SECTION = "affiliation_markers"


def withheld_affiliations(inputs: BaseModel | Mapping | None, *, external: bool) -> list[int]:
    """외부 공급자 지침에서 소속을 빼는 내빈 번호(질문 6, docs/stage3-design.md 2-7).

    외부 공급자면 '소속도 보냄'(Guest.send_affiliation)을 켜지 않은, 소속이 있는 내빈. 내부 공급자면 빈 목록.
    """
    if not external:
        return []
    inp = _inputs("scenario", inputs)
    assert isinstance(inp, ScenarioInputs)
    return [g.no for g in inp.guests if g.affiliation.strip() and not g.send_affiliation]


def guest_role_lines(guests: Sequence, withheld: Collection[int] = ()) -> str:
    """역할(인사말씀·축사)이 있는 내빈 목록 — 대본에 그 순서 행을 빠뜨리지 않게 지침에 따로 적는다.
    이름은 넣지 않는다(번호·소속·직위만). 표식 괄호(〔 〕)는 값에 쓰지 않는다.
    withheld: 소속을 보내지 않는 내빈 번호(외부 공급자, 질문 6) — 직위만 적는다."""
    lines = []
    for g in guests:
        if g.role == "없음":
            continue
        if g.no in withheld:
            who = g.position or "직위 미입력"
        else:
            who = " ".join(x for x in (g.affiliation, g.position) if x) or "소속·직위 미입력"
        lines.append(f"- 내빈:{g.no}({who}) — {g.role}")
    return "\n".join(lines) or "- 없음(역할이 있는 내빈이 없다)"


def guest_intro_order(guests: Sequence) -> dict[int, int]:
    """내빈 번호 → 그룹 안 소개 순서(1 = 먼저). Guest.rank는 '클수록 먼저'인데 표에 숫자 그대로 두면
    모델이 '1위 = 최고'로 읽어 거꾸로 소개한다(3단계 E2E 2026-11-16 실측). 그래서 표에는 이 순서를 쓴다.
    rank가 같으면 입력 순서."""
    order: dict[int, int] = {}
    by_group: dict[str, list] = {}
    for g in guests:
        by_group.setdefault(g.group, []).append(g)
    for members in by_group.values():
        ranked = sorted(enumerate(members), key=lambda x: (-x[1].rank, x[0]))
        for pos, (_, g) in enumerate(ranked, 1):
            order[g.no] = pos
    return order


def _facts_block(sections: Sequence[tuple[str, str]]) -> str:
    return "\n\n".join(f"### {title}\n\n{body}" for title, body in sections if body)


# ---- 조건부 구획 키 ---------------------------------------------------------------

def select_sections(module_id: str, event: Event, inputs: BaseModel | Mapping | None = None, *,
                    options: BundleOptions | None = None,
                    related_inputs: Mapping[str, BaseModel | Mapping] | None = None,
                    part: str = "main", facts: object | None = None) -> set[str]:
    """지침·골격의 조건부 구획 중 이번 생성에 켤 키. 문체 키(style:*)는 조립기가 더한다.
    7단계: pipeline.ext.SECTIONS에 등록한 모듈은 그 함수가 part·사실 묶음으로 키를 더한다."""
    keys = {f"kind:{event.kind}"}
    inp = _inputs(module_id, inputs)
    ext_sections = _ext.lookup(_ext.SECTIONS, module_id)
    if ext_sections is not None:
        return keys | set(ext_sections(event, inp, part=part, facts=facts, options=options))
    if module_id == "plan":
        assert isinstance(inp, PlanInputs)
        keys |= {f"extra:{s}" for s in inp.extra_sections}
        if inp.attachments:
            keys.add("attachments")
        keys.add("end_mark" if end_mark_enabled("plan", options) else "no_end_mark")
    elif module_id == "coop_letter":
        keys.add("coop_table" if _coop_has_table(inp, related_inputs) else "no_coop_table")
    elif module_id == "venue":
        assert isinstance(inp, VenueInputs)
        keys.add("equipment" if inp.equipment else "no_equipment")
    elif module_id == "scenario":
        assert isinstance(inp, ScenarioInputs)
        keys.add(f"ceremony:{inp.national_ceremony}")
        keys.add("guests" if inp.guests else "no_guests")
    elif module_id == "press":
        assert isinstance(inp, PressInputs)
        keys.add(f"mode:{inp.mode}")
    return keys


def _venue_equipment(related_inputs: Mapping[str, BaseModel | Mapping] | None) -> list:
    if not related_inputs or "venue" not in related_inputs:
        return []
    v = _inputs("venue", related_inputs["venue"])
    assert isinstance(v, VenueInputs)
    return list(v.equipment)


def _coop_has_table(inp, related_inputs) -> bool:
    assert isinstance(inp, CoopLetterInputs)
    return bool(inp.requests or _venue_equipment(related_inputs))


# ---- 자리표시자 값 ---------------------------------------------------------------

def build_values(module_id: str, event: Event, inputs: BaseModel | Mapping | None = None, *,
                 options: BundleOptions | None = None,
                 related_inputs: Mapping[str, BaseModel | Mapping] | None = None,
                 milestones: Sequence[MilestoneValue] = (),
                 extra: Mapping[str, object] | None = None,
                 today: date | None = None,
                 external: bool = True,
                 part: str = "main",
                 facts: object | None = None) -> dict[str, str]:
    """모듈의 초안(또는 예산 항목 제안) 지침에 필요한 자리표시자 값.

    7단계(P-10): `part`는 AI가 쓰는 part(결과보고 'main'·'summary'), `facts`는 사실 묶음(DocContext.report_facts).
    모듈 전용 패키지가 pipeline.ext.VALUES에 등록한 모듈은 그 함수가 값과 사실 구획을 만든다.

    - `inputs`: 이 모듈의 문서별 입력(*Inputs 또는 dict). None이면 기본값.
    - `related_inputs`: 읽는 다른 모듈의 inputs(협조 공문 ← 'venue' 장비 요청).
    - `milestones`: 계획서 행정사항에 넣을 D-day 일정 (날짜, 할 일[, 업무 상태]) 3~5개.
      상태가 '완료'인 줄은 끝에 ' (완료)'를 붙인다.
    - `today`: 주면 지난 날짜의 미완료 일정을 행정사항에서 뺀다(plan_milestones).
    - `extra`: 다른 단위가 계산한 값. 장소 확보는 venue_submit_to·venue_deadline·venue_via가 꼭 있어야 한다.
      같은 이름이면 extra가 이긴다.
    - `external`: 이 지침을 외부 공급자(ProviderConfig.locality == 'external')로 보내는가. 시나리오만 쓴다 —
      참이면 내빈 소속은 '소속도 보냄'을 켠 내빈만 싣고 나머지는 〔소속:n〕 표식 자리로 알린다(질문 6).
      사회자 줄도 직위만 싣는다(〔사회자〕 표식이 소속·직위·이름을 채운다). 모르면 참(안전한 쪽) —
      생성 파이프라인(pipeline.generate.prepare)은 공급자로 판정한 값을 늘 넘긴다.
    검토·재작성 단계의 draft·feedback 값은 호출자가 더한다(review.format_feedback).
    """
    inp = _inputs(module_id, inputs)
    extra = dict(extra or {})
    v: dict[str, str] = {
        "title": event.title,
        "venue_name": event.venue.name or "[확인 필요: 장소]",
        "datetime_text": datetime_text(event),
        "capacity_text": capacity_text(event),
        "audience_text": audience_text(event),
    }
    base_rows = event_fact_rows(event)
    blocks: list[tuple[str, str]]

    if module_id == "plan":
        assert isinstance(inp, PlanInputs)
        end = end_mark_enabled("plan", options)
        v["attachment_lines"] = attachment_lines([(a.name, a.count) for a in inp.attachments], end_mark=end)
        # 본문 금액은 묶음 money_hangul(계획서 본문 기본 켬)을 따라 한글을 병기한다(검사 '금액 한글'과 같은 규칙)
        hangul = money_hangul_on((options or BundleOptions()).money_hangul, "plan", in_table=False)
        v["awards_lines"] = (
            "\n".join(f"ㅇ {a.name}: {a.teams}팀, 상금 {money_text(a.prize, hangul)}"
                      + ("(팀당)" if a.teams > 1 else "") for a in inp.awards)
            or "ㅇ [확인 필요: 시상 내역]"
        )
        # 행정사항 날짜는 코드가 만든다(3-1). AI는 각 줄의 <할 일: …> 자리 문구만 다듬는다.
        # 완료된 일정은 줄 끝에 ' (완료)'를 코드가 붙인다(실제 처리 표기). 지난 미완료 일정은 뺀다(today가 있을 때).
        kept = plan_milestones(milestones, today)
        v["schedule_lines"] = (
            "\n".join(f"ㅇ {format_date_ko(d)}: <할 일: {t}>" + (DONE_SUFFIX if done else "")
                      for d, t, done in kept)
            or "ㅇ [확인 필요: 추진 일정]"
        )
        ms = (md_table(("날짜", "할 일", "상태"),
                       [(format_date_ko(d), t, DONE_STATUS if done else "예정") for d, t, done in kept])
              if kept else "")
        blocks = [("행사 기본 사실", fact_table(base_rows)),
                  ("진행 순서", program_table(event, include_owner=False) if event.program else ""),
                  ("추진 일정", ms)]

    elif module_id == "budget_table":
        opts = options or BundleOptions()
        items = md_table(("항목", "비목", "단가", "수량", "단위", "비고"),
                         [(i.name, i.category, won(i.unit_price), i.quantity, i.unit, i.note)
                          for i in event.budget.items]) if event.budget.items else "없음"
        limits = (md_table(("항목 또는 비목", "1인당 상한"), [(k, won(n)) for k, n in opts.unit_limits.items()])
                  if opts.unit_limits else "없음 — 모든 항목의 단가는 0과 [확인 필요]로 둔다")
        blocks = [("행사 기본 사실", fact_table(base_rows)),
                  ("진행 순서", program_table(event, include_owner=False) if event.program else ""),
                  ("기존 항목", items),
                  ("단가 한도", limits)]

    elif module_id == "coop_letter":
        assert isinstance(inp, CoopLetterInputs)
        equipment = _venue_equipment(related_inputs)
        has_table = bool(inp.requests or equipment)
        recipients = list(inp.recipients) or list(dict.fromkeys(
            [r.department for r in inp.requests] + [e.department for e in equipment]))
        if len(recipients) == 1:
            v["recipient"] = recipients[0]
        elif recipients:
            v["recipient"] = "수신자 참조"
        else:
            v["recipient"] = "[확인 필요: 수신 부서]"
        ref = inp.approval_ref.strip() or "[확인 필요: 관련 내부결재 번호(날짜)]"
        v["approval_line"] = f'{ref}, "{event.title} 계획(안)"'
        due = _date_or(inp.reply_due, "")
        method = inp.reply_method.strip()
        if due and method:
            v["reply_text"] = f"{due}까지 {method}"
        elif due:
            v["reply_text"] = f"{due}까지 [확인 필요: 회신 방법]"
        elif method:
            v["reply_text"] = f"[확인 필요: 회신 기한]까지 {method}"
        else:
            v["reply_text"] = "[확인 필요: 회신 기한·방법]"
        items = ([("부서별 업무 협조 요청 내용", 1)] if has_table else []) + [(f"{event.title} 계획(안)", 1)]
        items += [(a.name, a.count) for a in inp.attachments]
        v["attachment_lines"] = attachment_lines(items, end_mark=True)
        req_rows = [(r.department, r.request, _date_or(r.due, ""), r.reply_method) for r in inp.requests]
        req_rows += [(e.department, e.request, _date_or(e.due, ""), "장소 확보에서 입력한 장비·집기 요청")
                     for e in equipment]
        blocks = [("행사 기본 사실", fact_table(base_rows + [("수신", ", ".join(recipients))])),
                  ("협조 요청", md_table(("부서", "요청", "기한", "회신 방법·비고"), req_rows) if req_rows else "없음")]

    elif module_id == "venue":
        assert isinstance(inp, VenueInputs)
        missing = [k for k in VENUE_EXTRA_KEYS if extra.get(k) in (None, "")]
        if missing:
            raise PromptError(f"장소 확보 지침에 장소 규칙 값이 없습니다: {', '.join(missing)}")
        v["venue_recipient"] = str(extra["venue_submit_to"])
        if inp.setup_from or inp.teardown_to:
            start = inp.setup_from or event.starts_at.strftime("%H:%M")
            end_t = inp.teardown_to or (event.ends_at.strftime("%H:%M") if event.ends_at else "[확인 필요]")
            v["use_datetime_text"] = f"{format_date_ko(event.start_date)} {start}~{end_t}(설치·철수 포함)"
        else:
            v["use_datetime_text"] = datetime_text(event)
        rows = base_rows + [
            ("시설 구분", inp.facility or event.venue.kind),
            ("신청자 신분", inp.applicant_role),
            ("대외 기관·단체가 직접 사용", "예" if inp.external_org_user else "아니오"),
            ("사용 시간", v["use_datetime_text"]),
            ("신청 기한", _date_or(extra["venue_deadline"], "")),   # type: ignore[arg-type]
            ("경유", extra["venue_via"]),
            ("제출처", extra["venue_submit_to"]),
        ]
        eq = (md_table(("부서", "요청", "기한"), [(e.department, e.request, _date_or(e.due, ""))
                                                for e in inp.equipment]) if inp.equipment else "없음")
        blocks = [("행사 기본 사실", fact_table(rows)),
                  ("진행 순서", program_table(event, include_owner=False) if event.program else ""),
                  ("장비·집기 요청", eq)]

    elif module_id == "scenario":
        assert isinstance(inp, ScenarioInputs)
        withheld = set(withheld_affiliations(inp, external=external))
        if external and (inp.mc.affiliation or inp.mc.position):
            # 사회자 소속은 AI가 쓸 일이 없다(〔사회자〕 표식이 소속·직위·이름을 채움) — 외부에는 직위만
            mc_row = f"{inp.mc.position or '직위 미입력'} (소속·이름 자리는 표식)"
        else:
            mc = " ".join(x for x in (inp.mc.affiliation, inp.mc.position) if x) or "[확인 필요: 사회자 소속·직위]"
            mc_row = f"{mc} (이름 자리는 표식)"
        intro = guest_intro_order(inp.guests)
        guests = (md_table(("번호(표식)", "소속", "직위", "그룹", "그룹 안 소개 순서", "역할"),
                           [(f"내빈:{g.no}", f"소속:{g.no} 표식" if g.no in withheld else g.affiliation,
                             g.position, g.group, intro[g.no], g.role)
                            for g in inp.guests])
                  if inp.guests else "없음")
        v["guest_roles"] = guest_role_lines(inp.guests, withheld)
        rows = base_rows + [("사회자", mc_row), ("국민의례", inp.national_ceremony)]
        # 진행표 '발표 소속'이 소속을 뺀 내빈의 소속과 같으면 같은 요청의 진행 순서 표에서 원문이 나간다
        # (적대적 검토 2026-11-17). 시나리오 지침에서만 그 칸도 표식 안내로 바꾼다 — 다른 문서는 그대로
        masks: dict[str, str] = {}
        for g in inp.guests:
            if g.no in withheld:
                masks.setdefault(g.affiliation.strip(), f"소속:{g.no} 표식")
        program = (program_table(event, include_owner=True, spoken=True, masked_affiliations=masks)
                   if event.program else "없음")
        blocks = [("행사 기본 사실", fact_table(rows)),
                  ("진행 순서", program),
                  ("내빈", guests)]

    elif module_id == "press":
        assert isinstance(inp, PressInputs)
        if inp.mode == "사후" and (inp.actual_attendance is None or not inp.results):
            raise PromptError("사후 결과형 보도자료는 실제 참석 인원과 주요 결과를 입력해야 만들 수 있습니다")
        dept = event.organizer.department or "[확인 필요: 발신 부서]"
        v["press_head"] = f"보도자료  {dept} / 배포일 {_date_or(inp.release_date, '[확인 필요: 배포일]')}"
        rows = base_rows + [("기사체 시각", press_time_text(event)),
                            ("형태", "사전 예고형" if inp.mode == "사전" else "사후 결과형")]
        if inp.mode == "사후":
            rows.append(("실제 참석 인원", f"{inp.actual_attendance}명"))
        res = "\n".join(f"- {r.text}" for r in inp.results) if inp.mode == "사후" else ""
        blocks = [("행사 기본 사실", fact_table(rows)),
                  ("진행 순서", program_table(event, include_owner=False, spoken=True) if event.program else ""),
                  ("주요 결과", res)]

    elif (ext_values := _ext.lookup(_ext.VALUES, module_id)) is not None:
        # 7단계 결과보고(P-10): 지침 값·사실 표는 모듈 전용 패키지(app.report)가 만든다. 숫자는 고정 블록이 끼운다
        extra_v, blocks = ext_values(event, inp, base_rows, part=part, facts=facts, options=options,
                                     today=today, external=external)
        v.update(extra_v)
    elif module_id == "notice":
        # 3단계 안내 문안(stage3-design 3-5). 골격(대상군별 구획)과 사실 묶음은 안내 갈래가 만든다.
        # 명단 값은 쓰지 않는다 — 행사 사실·대상군 이름·부탁 사항 요점만
        from app.notice.prompt import notice_prompt_values
        extra_v, blocks = notice_prompt_values(event, inp, base_rows)
        v.update(extra_v)
    else:
        raise PromptError(f"지침이 없는 모듈입니다: {module_id}")

    v["facts"] = _facts_block(blocks)
    for k, val in extra.items():
        if k in VENUE_EXTRA_KEYS:
            continue
        v[k] = _date_or(val, "") if isinstance(val, date) else str(val)
    return v
