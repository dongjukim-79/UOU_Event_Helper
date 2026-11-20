"""결과보고 내부결재 기안 본문 — 코드가 사실 묶음·붙임 목록에서 짓는다(docs/stage7-design.md 3-1-1, 검토·재작성 없음).

계획서 기안 본문(blocks.generators.approval_body)과 같은 꼴: 수신·제목·전문·'- 아 래 -'·번호 줄·붙임·끝.
상세가 꺼져 있어도 만든다. AI를 거치지 않는다(전문은 틀 문장 — 구현 차이: AI 전문을 빌리지 않음).
이름은 넣지 않는다(출석 수·금액·건수만).
"""
from __future__ import annotations

from app.blocks.generators import event_time_text, program_summary
from app.blocks.money import money_hangul_on, money_text
from app.contracts import ReportFacts, ReportInputs
from app.events.schema import Event

CHECK = "[확인 필요]"


def _particle(word: str) -> str:
    """'을'·'를' — 받침이 있으면 '을'."""
    ch = (word or "").strip()[-1:] or "가"
    if "가" <= ch <= "힣":
        return "을" if (ord(ch) - 0xAC00) % 28 else "를"
    return "을(를)"


def attachments(facts: ReportFacts, inp: ReportInputs, folder=None) -> list[str]:
    from app.report.blocks import used_photos
    from app.report.photos import photo_file
    on = set(inp.effective_parts())
    items: list[str] = []
    if "main" in on:
        items.append("결과보고서 1부")
    if "summary" in on:
        items.append("결과보고서(요약) 1부")
    n = len([p for p in used_photos(inp) if folder is None or photo_file(folder, p.id)])
    if n:
        items.append(f"현장 사진 {n}매")
    if facts.survey is not None:
        items.append("만족도 조사 결과 1부")
    if inp.roster_attachment:
        items.append("참석자 명단(서명부) 1부" if facts.signin_files else "참석자 명단 1부")
    return items


def approval_text(event: Event, inp: ReportInputs, facts: ReportFacts, options=None, folder=None) -> str:
    from app.contracts import BundleOptions
    from app.report.blocks import attendance_text, spend_text
    options = options or BundleOptions()
    hangul = money_hangul_on(options.money_hangul, "report", in_table=False)
    title = event.title.replace("〔", "[").replace("〕", "]")
    a, sp = facts.attendance, facts.spend
    att = attendance_text(facts)
    if a.used is not None and a.applied is not None:
        att += f"(신청 {a.applied:,}명)"
    spend = (f"{money_text(sp.receipts_total, hangul)}(확정 영수증 {sp.receipts_confirmed}건)" if sp.receipts_confirmed
             else f"확정 영수증 없음(계획 예산 {money_text(sp.budget_total, hangul)})" if sp.budget_total else CHECK)
    items = attachments(facts, inp, folder)
    lines = [
        "수신  내부결재",
        f"제목  {title} 결과보고",
        "",
        f"{title}{_particle(title)} 아래와 같이 실시하였기에 그 결과를 보고합니다.  - 아 래 -",
        "",
        f"1. 일시: {event_time_text(event)}",
        f"2. 장소: {event.venue.name or CHECK}",
        f"3. 주요내용: {program_summary(event)}",
        f"4. 참석: {att}",
        f"5. 집행: {spend}",
        "",
    ]
    if items:
        for i, it in enumerate(items, 1):
            lines.append(("붙임  " if i == 1 else "      ") + f"{i}. {it}.")
        lines[-1] += "  끝."
    else:
        lines[-2 if lines[-1] == "" else -1] += "  끝."
    return "\n".join(lines) + "\n"


def code_part(ctx) -> str:
    """pipeline.ext.CODE_PARTS[('report', 'approval_body')] — DocContext → 평문."""
    from app.report.facts import _inputs, build_facts
    inp = _inputs(ctx.inputs)
    facts = ctx.report_facts if isinstance(ctx.report_facts, ReportFacts) else build_facts(ctx.event, ctx.folder, inp)
    return approval_text(ctx.event, inp, facts, ctx.options, ctx.folder)
