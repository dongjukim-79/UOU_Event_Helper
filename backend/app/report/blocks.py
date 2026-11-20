"""결과보고 고정 블록 — 표·사실 줄·붙임·사진은 코드가 〔…〕 자리에 끼운다(docs/stage7-design.md 3-1-3, 결정 15).

blocks.generators.build_blocks가 pipeline.ext.BLOCKS['report']로 부른다. 상세(main)·1장 요약(summary)의 블록을
한꺼번에 돌려주고, 원고에 있는 표식만 끼워진다. AI에게 보내지 않는다.

- 숫자는 모두 사실 묶음(ReportFacts)에서 온다. 비율은 사사오입(app.numbers, 질문 22)으로 이미 계산돼 있다.
- 진행표 담당 칸은 직위·부서·역할로 확인된 값만 그대로 두고 나머지는 '담당'(S2, 2-4).
- 사람이 쓰는 칸(질의응답 요지·표지 서명 칸·변경 사유·사진 캡션)은 AI를 거치지 않고 여기서 그대로 끼운다(S1).
"""
from __future__ import annotations

import re

from datetime import date

from app.blocks.generators import md_table, program_rows
from app.contracts import (
    Finding, ReportFacts, ReportInputs, ReportPhoto, ReportSnapshot, SurveyArtifactSummary,
)
from app.events.schema import Event, format_date_ko

CHECK = "[확인 필요]"
SLOTS_DEFAULT = ("행사장", "운영", "단체", "기타")
SLOTS_INNOVATION = ("모집 안내", "행사장", "운영", "운영", "단체", "단체")   # 대학혁신 6칸(3-1-6)


def _won(n: int | None) -> str:
    return f"{n:,}원" if n is not None else "—"


def _pct(r: float | None) -> str:
    from app.numbers import round_half_up
    if r is None:
        return "—"
    v = round_half_up(r * 100, 1)
    return f"{v:.1f}%"


def _people(n: int | None) -> str:
    return f"{n:,}명" if n is not None else "—"


def _one(text: str) -> str:
    return " ".join((text or "").replace("〔", "[").replace("〕", "]").split())


def _time_text(event: Event) -> str:
    from app.blocks.generators import event_time_text
    return event_time_text(event)


def _inp(inputs) -> ReportInputs:
    from app.report.facts import _inputs
    return _inputs(inputs)


# ---- 출석 문구 ------------------------------------------------------------------------------

def attendance_text(facts: ReportFacts) -> str:
    a = facts.attendance
    if a.used is None:
        return f"출석 반영 전(신청 {a.applied:,}명)" if a.applied is not None else CHECK
    return f"{a.used:,}명"


def attendance_note(facts: ReportFacts, inp: ReportInputs) -> str:
    a = facts.attendance
    if a.source == "override" and a.checked_in is not None and a.used != a.checked_in:
        note = f"명단 출석 {a.checked_in:,}명과 다름 — 사람이 고침"
        return note + (f"({_one(inp.attendance_note)})" if inp.attendance_note.strip() else "")
    if a.source == "override":
        return "사람이 고친 값" + (f"({_one(inp.attendance_note)})" if inp.attendance_note.strip() else "")
    return ""


NO_SPEND = "확정 영수증 없음"


def spend_text(facts: ReportFacts) -> str:
    """집행액 = 확정 영수증 합계(영수증 인식에서 사람이 확정한 값). 확정분이 없으면 '확정 영수증 없음'."""
    sp = facts.spend
    if not sp.receipts_confirmed:
        return NO_SPEND
    return f"{sp.receipts_total:,}원(확정 영수증 {sp.receipts_confirmed}건)"


# ---- 상세 ------------------------------------------------------------------------------------

def overview(event: Event, facts: ReportFacts, inp: ReportInputs) -> str:
    rows: list[list[object]] = [["행사명", event.title], ["일시", _time_text(event)],
                                ["장소", event.venue.name or CHECK]]
    if inp.profile == "대학혁신":
        rows.append(["프로그램 유형", event.kind])
    if event.audience.description:
        rows.append(["대상", event.audience.description])
    if event.organizer.department:
        rows.append(["주관", event.organizer.department])
    label = "참석자 수" if inp.profile == "사업단" else "실제 참석"
    att = attendance_text(facts)
    rows.append([label, f"총 {att}" if inp.profile == "사업단" and facts.attendance.used is not None else att])
    rows.append(["총 집행액", spend_text(facts)])
    if inp.profile == "대학혁신":
        for k in ("책임자", "작성자"):
            v = _one(inp.sign_block.get(k, ""))
            rows.append([k, v or CHECK])
    return md_table(["구분", "내용"], rows)


def program(event: Event, facts) -> str:
    """event.program 원본 행 그대로(휴식 포함). 담당 칸은 직위·부서·역할로 확인된 값만, 나머지는 '담당'."""
    rows = program_rows(event)
    if not rows:
        return "[확인 필요: 진행 순서]"
    allowed = set(getattr(getattr(facts, "x", None), "allowed_owners", []) or [])
    with_section = any(r.section for r in rows)
    header = (["구분"] if with_section else []) + ["시각", "순서", "담당", "비고"]
    body: list[list[object]] = []
    prev = None
    for r in rows:
        line: list[object] = []
        if with_section:
            line.append(r.section if r.section != prev else "")
            prev = r.section
        owner = r.owner.strip()
        line += [r.time_text, r.title, owner if (not owner or owner in allowed) else "담당", r.note]
        body.append(line)
    return md_table(header, body)


def changes_table(facts, inp: ReportInputs) -> str:
    changes = list(getattr(getattr(facts, "x", None), "changes", []) or [])
    if not changes:
        return ""
    reasons = {c.field: c for c in inp.changes}
    rows = []
    for c in changes:
        human = reasons.get(c.field) or reasons.get("date" if c.field == "time" else c.field)
        before = c.before if c.before is not None else (_one(human.before) if human and human.before else "[변경 전 값 입력]")
        rows.append([c.label, before, c.after, _one(human.reason) if human and human.reason else "[사유 입력]"])
    return md_table(["구분", "계획", "변경", "사유"], rows)


def attendance_table(facts: ReportFacts, inp: ReportInputs) -> str:
    a = facts.attendance
    rows: list[list[object]] = []
    if a.capacity is not None:
        rows.append(["정원", _people(a.capacity)])
    rows.append(["신청", _people(a.applied)])
    note = attendance_note(facts, inp)
    rows.append(["출석", attendance_text(facts) + (f" — {note}" if note else "")])
    if a.walk_in:
        rows.append(["현장 추가", _people(a.walk_in)])
    from app.report.facts import rate_label
    rows.append([rate_label(a) if a.rate is not None else "출석률(출석 ÷ 신청)", _pct(a.rate)])   # 분모를 밝힌다(신청 없으면 정원)
    if inp.population:
        from app.numbers import ratio
        rows.append(["참여율", f"{a.used if a.used is not None else '—'}/{inp.population:,} "
                             f"({_pct(ratio(a.used, inp.population, 3))})"])
    for role, n in a.by_role.items():
        rows.append([f"역할 구분 — {role}", _people(n)])
    return md_table(["구분", "인원"], rows)


# 정량 목표가 '사람 수'인지: 이름이 참여자·참석 인원 꼴이거나, 목표 값이 'N명'이고 이름에 참여·참석이 있을 때만.
# '참여기관 수'·'참여 학과 수'처럼 다른 대상·단위(기관·학과·개·건·곳·%…)의 목표는 출석 수로 채우지 않는다([확인 필요])
_PEOPLE_LABEL = re.compile(r"(?:참여|참석|참가|출석)\s?(?:자|인원|인)(?![가-힣])|인원|출석")
_PEOPLE_TARGET = re.compile(r"[0-9]\s*명")
_OTHER_LABEL = re.compile(r"기관|학과|기업|단체|팀|부서|업체|학교|국가|과정|프로그램|건수|횟수|회차")
_OTHER_UNIT = re.compile(r"[0-9]\s*(?:개|건|곳|기관|회|%|점|팀|학과|편|종|시간|일|원)")


def _target_actual(t, facts: ReportFacts) -> str:
    if t.actual:
        return _one(t.actual)
    label, target = t.label or "", t.target or ""
    people = bool(_PEOPLE_LABEL.search(label)) or (
        bool(_PEOPLE_TARGET.search(target)) and any(w in label for w in ("참여", "참석", "참가")))
    if people and not _OTHER_LABEL.search(label) and not _OTHER_UNIT.search(target) \
            and facts.attendance.used is not None:
        return f"{facts.attendance.used:,}명"
    return CHECK


def results_table(facts: ReportFacts, inp: ReportInputs, previous: ReportSnapshot | None) -> str:
    rows: list[list[object]] = []
    if previous is not None and inp.profile == "대학혁신":
        header = ["항목", "목표", "실적", "전년"]
        prev_t = {t.label: (t.actual or "") for t in previous.targets}
        for t in inp.targets:
            rows.append([_one(t.label), _one(t.target), _target_actual(t, facts), prev_t.get(t.label, "—")])
        rows.append(["출석", "—", attendance_text(facts), _people(previous.checked_in)])
    else:
        header = ["항목", "목표", "실적"]
        for t in inp.targets:
            rows.append([_one(t.label), _one(t.target), _target_actual(t, facts)])
    out = md_table(header, rows) if rows else ""
    if inp.results:
        lines = "\n".join(f"ㅇ 결과물: {_one(r.text)}" for r in inp.results if r.text.strip())
        out = f"{out}\n\n{lines}".strip() if out else lines
    return out


def survey_table(summary: SurveyArtifactSummary | None, inputs=None) -> str:
    """〔표:만족도〕 — 문항 이름·문항 평균(5점) 표 + 아래 한 줄(5점 평균·100점 환산·응답률·목표 달성).
    제목·주관식 없음(3-1-3 — 5단계 markdown_table은 쓰지 않는다). 분포·표준편차 없음."""
    if summary is None:
        return ""
    rows = [[_one(q.label), "—" if q.mean is None else f"{q.mean:.2f}"] for q in summary.questions]
    table = md_table(["문항", "평균(5점)"], rows) if rows else ""
    bits = [f"응답 {summary.responses:,}명(응답률 {_pct(summary.response_rate)})"]
    if summary.mean5 is not None:
        bits.append(f"5점 평균 {summary.mean5:.2f}점")
    if summary.score100 is not None:
        bits.append(f"100점 환산 {summary.score100:.1f}점")
    if summary.target_score is not None:
        met = {True: "달성", False: "미달", None: "판정 없음"}[summary.target_met]
        bits.append(f"목표 {summary.target_score:.1f}점 {met}")
    line = "※ " + " · ".join(bits)
    return f"{table}\n\n{line}".strip()


def free_text_lines(summary: SurveyArtifactSummary | None) -> str:
    if summary is None or not summary.free_text_summary.strip():
        return ""
    lines = [ln.strip(" -ㅇ\t") for ln in summary.free_text_summary.splitlines() if ln.strip()]
    return "\n".join(f"ㅇ 주관식 요약: {_one(ln)}" for ln in lines)


def spend_table(facts: ReportFacts, inp: ReportInputs, event: Event) -> str:
    sp = facts.spend
    rows: list[list[object]] = [["계획 예산", _won(sp.budget_total) if sp.budget_total else CHECK],
                                ["집행액(확정 영수증 합계)", _won(sp.receipts_total) if sp.receipts_confirmed else NO_SPEND],
                                ["집행률(집행액 ÷ 계획 예산)", _pct(sp.rate)],
                                ["확정 영수증", f"{sp.receipts_confirmed}건"]]
    out = md_table(["구분", "금액·내용"], rows)
    if inp.profile == "국가R&D" and event.budget.items:
        from app.blocks.money import times_text
        detail = [[it.category or "—", it.name, times_text(it.unit_price, it.quantity, it.unit),
                   _won(it.amount)] for it in event.budget.items]
        out += "\n\n" + md_table(["비목", "항목", "산출내역", "금액"], detail)
    elif len(sp.by_category) > 1 or (sp.by_category and next(iter(sp.by_category)) != "비목 없음"):
        cat_rows = [[c, _won(plan) if plan else "—"] for c, plan in sp.by_category.items()]
        out += "\n\n" + md_table(["비목", "계획"], cat_rows)
    return out


def qna_lines(inp: ReportInputs) -> str:
    return "\n".join(f"ㅇ {_one(q)}" for q in inp.qna if q.strip())


def used_photos(inp: ReportInputs) -> list[ReportPhoto]:
    return [p for p in inp.photos if p.use_in_report]


def photo_lines(inp: ReportInputs, folder=None) -> str:
    """현장 사진 붙임 — 그림 한 문단에 하나씩(kordoc 표 칸 안 그림은 칸 폭으로 줄지 않는다, P-1 ⑤)
    + 아래 문단에 칸·캡션·촬영일(대체 글은 캡션으로 찍히지 않는다, P-1 ④). 파일은 photos/<id>.<ext>."""
    from app.report.photos import photo_file
    out: list[str] = []
    n = 0
    for p in used_photos(inp):
        f = photo_file(folder, p.id) if folder is not None else None
        if folder is not None and f is None:
            continue                     # 없는 파일은 경고 없이 자리표시 그림이 되므로 넣지 않는다(P-1 ②)
        n += 1
        name = f.name if f is not None else f"{p.id}.jpg"
        cap = f"사진 {n}. {p.slot}" + (f" — {_one(p.caption)}" if p.caption.strip() else "")
        if p.taken_on:
            cap += f" (촬영일 {format_date_ko(p.taken_on)})"
        out += [f"![사진 {n}]({name})", "", cap, ""]
    return "\n".join(out).strip()


def attachment_list(facts: ReportFacts, inp: ReportInputs, folder=None) -> str:
    """〔붙임〕 — 현장 사진 n매, 만족도 조사 결과 1부, (켰을 때) 참석자 명단 1부. 끝."""
    from app.report.photos import photo_file
    items: list[str] = []
    n_photos = len([p for p in used_photos(inp) if folder is None or photo_file(folder, p.id)])
    if n_photos:
        items.append(f"현장 사진 {n_photos}매")
    if facts.survey is not None:
        items.append("만족도 조사 결과 1부")
    if inp.roster_attachment:
        items.append("참석자 명단(서명부) 1부" if facts.signin_files else "참석자 명단 1부(서명 없음 — 증빙 아님)")
    if not items:
        return ""
    lines = []
    for i, it in enumerate(items, 1):
        head = "붙임  " if i == 1 else "      "
        lines.append(f"{head}{i}. {it}" + ("." if not it.endswith(".") else ""))
    lines[-1] += "  끝."
    return "\n".join(lines)


# ---- 요약 ------------------------------------------------------------------------------------

def overview_summary(event: Event, facts: ReportFacts) -> str:
    return md_table(["구분", "내용"], [["행사명", event.title], ["일시", _time_text(event)],
                                      ["장소", event.venue.name or CHECK], ["실제 참석", attendance_text(facts)]])


def results_summary(facts: ReportFacts) -> str:
    a, s = facts.attendance, facts.survey
    from app.report.facts import rate_basis
    basis = rate_basis(a)
    rate_s = f"출석률 {_pct(a.rate)}" if basis != "정원" else f"정원 대비 {_pct(a.rate)}"
    rows: list[list[object]] = [["출석", f"{attendance_text(facts)}(신청 {_people(a.applied)}, {rate_s})"]]
    if s is not None:
        bits = f"응답 {s.responses:,}명"
        if s.mean5 is not None:
            bits += f", 5점 평균 {s.mean5:.2f}점"
        if s.score100 is not None:
            bits += f"(100점 환산 {s.score100:.1f}점)"
        rows.append(["만족도", bits])
    rows.append(["집행", f"{spend_text(facts)}, 집행률 {_pct(facts.spend.rate)}"])
    return md_table(["구분", "내용"], rows)


def budget_vs_actual(facts: ReportFacts) -> str:
    """사업단 표지 계획/실제 2열 표. 비목별 실제 원천이 없으므로(질문 13) 비목 행은 계획만, 합계 행에 확정 영수증 합계."""
    sp = facts.spend
    rows = [[c, _won(plan) if plan else "—", "—"] for c, plan in sp.by_category.items()]
    rows.append(["합계", _won(sp.budget_total), _won(sp.receipts_total) if sp.receipts_confirmed else NO_SPEND])
    return md_table(["비목", "계획", "실제"], rows)


def sign_lines(inp: ReportInputs, today: date | None = None) -> str:
    sb = inp.sign_block
    when = _one(sb.get("보고일", "")) or (format_date_ko(today) if today else "[확인 필요: 보고일]")
    return "\n".join(["상기와 같이 결과보고 합니다.", "", when, "",
                      f"신청인: {_one(sb.get('신청인', '')) or '[확인 필요: 신청인]'}", "",
                      f"{_one(sb.get('사업단명', '')) or '○○'}사업단장 귀하"])


# ---- 묶음 ------------------------------------------------------------------------------------

def report_blocks(ctx) -> tuple[dict[str, str], list[Finding]]:
    """BlockContext → (표식 key → 내용, 주의). 결과보고가 쓸 수 있는 표식은 늘 넣는다(build_blocks 관례)."""
    from app.report.snapshot import previous_snapshot
    ev = ctx.event
    inp = _inp(ctx.inputs)
    facts = ctx.report_facts
    if not isinstance(facts, ReportFacts):
        facts = ReportFacts()            # 사실 묶음이 없으면 빈 값(시험·견본)
    folder = getattr(getattr(facts, "x", None), "folder", None)
    notes: list[Finding] = []
    prev = previous_snapshot(inp, folder) if inp.previous_event_id else None
    b = {
        "표:개요": overview(ev, facts, inp),
        "표:진행": program(ev, facts),
        "표:변경": changes_table(facts, inp),
        "표:참석": attendance_table(facts, inp),
        "표:성과": results_table(facts, inp, prev),
        "표:만족도": survey_table(facts.survey),
        "주관식요약": free_text_lines(facts.survey),
        "표:집행": spend_table(facts, inp, ev),
        "질의응답": qna_lines(inp),
        "붙임": attachment_list(facts, inp, folder),
        "사진": photo_lines(inp, folder),
        "표:개요요약": overview_summary(ev, facts),
        "표:성과요약": results_summary(facts),
        "표:예산대비": budget_vs_actual(facts),
        "표지서명": sign_lines(inp, getattr(ctx, "today", None)),
    }
    if facts.attendance.used is None:
        notes.append(Finding(level="주의", kind="고정 블록",
                             message="출석이 반영되지 않아 참석 표에 신청 수만 적었습니다 — 당일 출석을 반영한 뒤 표를 다시 채우세요."))
    return b, notes


def report_block_dates(ctx) -> list[date]:
    inp = _inp(ctx.inputs)
    return [p.taken_on for p in inp.photos if p.taken_on]
