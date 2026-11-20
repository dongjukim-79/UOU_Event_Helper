"""결과보고 지침 값·조건부 구획 키(docs/stage7-design.md 2-5·3-1-2·3-1-3·3-1-5).

prompting.values.build_values·select_sections가 pipeline.ext.VALUES·SECTIONS['report']로 부른다.

AI에게 가는 것(2-5 '보내는 것')만 싣는다: 행사명·일시·장소·대상·주관·목적, 진행 행의 시각·제목(담당 칸 없음),
사실 표의 수(신청·출석·출석률·응답 수·응답률·5점 평균·100점·집행액(확정 영수증 합계)·집행률), 만족도 문항 **상대 구분**
(숫자 없음, 질문 9 (a)), 사람 확정 주관식 요약, 확정(또는 고른 메모) 회고 항목 글, 결과물·목표 문구.
**보내지 않는 것**: 명단 이름·연락처, 문항별 평균 숫자, 계획서 본문, 사진·캡션, 질의응답 요지(qna)·표지 서명 칸
(sign_block)·책임자·작성자·변경 사유·출석 고침 사유 — 이 칸들은 코드가 블록으로 그대로 끼운다(S1).
"""
from __future__ import annotations

from app.contracts import ReportFacts, ReportInputs
from app.events.schema import Event
from app.report.facts import rate_label

MAIN = "main"
SUMMARY = "summary"


def _plain(text: str) -> str:
    return " ".join((text or "").replace("〔", "[").replace("〕", "]").split())


def _pct(r: float | None) -> str:
    from app.numbers import round_half_up
    return "—" if r is None else f"{round_half_up(r * 100, 1):.1f}%"


def _inp(inputs) -> ReportInputs:
    from app.report.facts import _inputs
    return _inputs(inputs)


def _facts(facts) -> ReportFacts:
    return facts if isinstance(facts, ReportFacts) else ReportFacts()


def _retro_lists(f: ReportFacts) -> tuple[list[str], list[str], list[str]]:
    r = f.retro
    if r is None:
        return [], [], []
    return ([_plain(i.get("text", "")) for i in r.good_for_report if i.get("text")],
            [_plain(i.get("text", "")) for i in r.bad_for_report if i.get("text")],
            [_plain(i.get("text", "")) for i in r.next_items if i.get("text")])


def has_retro(f: ReportFacts) -> bool:
    return any(_retro_lists(f))


# ---- 조건부 구획 ------------------------------------------------------------------------------

def report_sections(event: Event, inputs, *, part: str = MAIN, facts=None, options=None) -> set[str]:
    inp = _inp(inputs)
    f = _facts(facts)
    keys = {f"profile:{inp.profile}"}
    keys.add("survey" if f.survey is not None else "no_survey")
    keys.add("retro" if has_retro(f) else "no_retro")
    if f.retro is not None and f.retro_state == "메모":
        keys.add("memo_retro")
    if getattr(getattr(f, "x", None), "changes", None) or f.changes_found:
        keys.add("changes")
    if inp.targets or inp.results:
        keys.add("targets")
    if any(p.use_in_report for p in inp.photos):
        keys.add("photos")
    if inp.profile == "국가R&D" and any(q.strip() for q in inp.qna):
        keys.add("qna")
    if f.attendance.used is None:
        keys.add("no_attendance")
    # 1장 요약: 사업단은 표지형(cover), 나머지는 평가 칸이 있는 기본형 — 평가 칸의 회고 있음·없음을 함께 고른다
    cover = inp.profile == "사업단"
    keys.add("cover" if cover else "no_cover")
    if not cover:
        keys.add("plain_retro" if has_retro(f) else "plain_no_retro")
    return keys


# 프로필별 절 제목·□ 소제목(3-1-2 표). 골격 자리표시자로 넣는다(구획 키로 나누면 골격이 네 벌이 된다)
HEADINGS: dict[str, dict[str, str]] = {
    "기본": {"results_heading": "성과", "spend_heading": "예산 집행", "eval_heading": "평가 및 개선 사항",
             "good_label": "잘된 점", "bad_label": "아쉬운 점", "next_label": "개선 사항"},
    "대학혁신": {"results_heading": "성과", "spend_heading": "예산 집행", "eval_heading": "종합평가 및 발전방향",
               "good_label": "긍정적인 점", "bad_label": "어려웠던 점 및 개선 필요점", "next_label": "향후 발전방향"},
    "사업단": {"results_heading": "성과 및 향후 효과", "spend_heading": "예산 집행", "eval_heading": "평가 및 개선 사항",
             "good_label": "잘된 점", "bad_label": "아쉬운 점", "next_label": "개선 사항"},
    "국가R&D": {"results_heading": "성과", "spend_heading": "예산 집행(소요비용)", "eval_heading": "평가 및 개선 사항",
               "good_label": "잘된 점", "bad_label": "아쉬운 점", "next_label": "개선 사항"},
}
# 앞으로의 표현을 쓰는 칸(검사 '시제'·'근거 없는 개선'이 고른다)
NEXT_LABELS = frozenset(h["next_label"] for h in HEADINGS.values())


# ---- 지침 값 ---------------------------------------------------------------------------------

def _numbers_table(f: ReportFacts) -> str:
    from app.prompting.values import fact_table
    a, s, sp = f.attendance, f.survey, f.spend
    rows: list[tuple[str, object]] = [
        ("신청", f"{a.applied}명" if a.applied is not None else ""),
        ("출석", f"{a.used}명" if a.used is not None else "출석 반영 전"),
        (rate_label(a), _pct(a.rate) if a.rate is not None else ""),   # 분모(신청·정원)를 밝힌다
    ]
    if s is not None:
        rows += [("만족도 응답 수", f"{s.responses}명"), ("응답률", _pct(s.response_rate)),
                 ("5점 평균", f"{s.mean5:.2f}점" if s.mean5 is not None else ""),
                 ("100점 환산", f"{s.score100:.1f}점" if s.score100 is not None else "")]
        if s.target_score is not None:
            rows.append(("만족도 목표", {True: "달성", False: "미달", None: ""}[s.target_met]))
    if sp.receipts_confirmed:
        rows += [("집행액(확정 영수증 합계)", f"{sp.receipts_total:,}원"), ("집행률", _pct(sp.rate)),
                 ("확정 영수증", f"{sp.receipts_confirmed}건")]
    return fact_table(rows)


def _survey_rank(f: ReportFacts) -> str:
    s = f.survey
    if s is None:
        return ""
    lines = [f"- {_plain(q.label)}: 상대적으로 {q.group}" for q in s.questions if q.group != "중간"]
    if not lines:
        lines = ["- 문항 사이 뚜렷한 차이 없음"]
    return "\n".join(lines)


def _bullets(items: list[str], empty: str = "") -> str:
    return "\n".join(f"- {t}" for t in items if t) or empty


def fact_sections(event: Event, inp: ReportInputs, f: ReportFacts, base_rows, *, numbers: bool,
                  part: str = MAIN, external: bool = True) -> list[tuple[str, str]]:
    """사실 구획 [(제목, 본문)]. numbers=False면 표 숫자 구획을 뺀다(재작성 사용자 메시지, 질문 10).
    진행 순서는 외부 공급자면 **시각·구획·순서 제목만**(2-5 — 발표 소속·주제·담당은 싣지 않는다, 3단계 질문 6과 같은
    범위). 온프레미스면 발표 소속·주제까지(담당은 늘 뺀다)."""
    from app.blocks.generators import md_table
    from app.prompting.values import fact_table, program_table
    rows = [(k, v) for k, v in base_rows if k not in ("인원(정원)", "예산 합계", "재원")]
    good, bad, nxt = _retro_lists(f)
    out: list[tuple[str, str]] = [("행사 기본 사실", fact_table(rows))]
    if event.program:
        table = (md_table(["시각", "구획", "순서"],
                          [[p.start + (f"~{p.end}" if p.end else ""), p.section, p.title] for p in event.program])
                 if external else program_table(event, include_owner=False))
        out.append(("진행 순서(주요 내용의 근거 — 순서 제목만 쓴다)", table))
    if numbers:
        out.append(("표에 코드가 넣는 수(본문 문장에 다시 쓰지 않는다)", _numbers_table(f)))
    if f.survey is not None:
        out.append(("만족도 문항 상대 구분(숫자 없음 — 문항 사이 비교만)", _survey_rank(f)))
        if f.survey.free_text_summary.strip():
            out.append(("주관식 요약(사람이 확정한 것 — '요청'은 개선 사항의 재료)",
                        _plain(f.survey.free_text_summary)))
    if inp.results:
        out.append(("결과물(사람 입력)", _bullets([_plain(r.text) for r in inp.results])))
    if inp.targets:
        out.append(("정량 목표(표에 코드가 넣음)", _bullets([_plain(t.label) for t in inp.targets])))
    state = {"확정": "확정된 회고", "메모": "확정 전 회고 메모(사람이 쓰기로 고름)", "없음": "회고 없음"}[f.retro_state]
    if has_retro(f):
        out.append((f"회고 — 잘된 점({state})", _bullets(good, "- 없음")))
        out.append((f"회고 — 아쉬운 점({state})", _bullets(bad, "- 없음")))
        out.append((f"회고 — 다음에 바꿀 점({state})", _bullets(nxt, "- 없음")))
    return out


def report_values(event: Event, inputs, base_rows, *, part: str = MAIN, facts=None, options=None,
                  today=None, external: bool = True) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """(추가 자리표시자 값, 사실 구획). 'facts_prose'는 재작성 사용자 메시지용(표 숫자 없음)."""
    inp = _inp(inputs)
    f = _facts(facts)
    blocks = fact_sections(event, inp, f, base_rows, numbers=True, part=part, external=external)
    prose = fact_sections(event, inp, f, base_rows, numbers=False, part=part, external=external)
    from app.prompting.values import _facts_block
    return {"facts_prose": _facts_block(prose), **HEADINGS[inp.profile]}, blocks
