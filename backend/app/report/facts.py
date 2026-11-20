"""결과보고 사실 묶음 — 앞 단계 산출물의 **메타만** 읽어 ReportFacts를 만든다(docs/stage7-design.md 2-1·2-2·2-3).

- 출석: 명단(private/roster/roster.json)이 있으면 명단에서, 없으면 비개인 집계 outputs/attendance_counts.json(P-8).
  미반영은 None으로 0명과 구분한다(질문 14). 사람이 고친 값(attendance_override)이 있으면 그 값을 쓰고 원천은 그대로.
- 만족도: artifacts_meta.read_artifact_meta(folder, 'survey')(P-5). 주관식 원문은 오지 않는다.
- 집행: 계획 예산(event.json 예산표 코드 합)·확정 영수증 합계(영수증 메타)·비목별 계획 예산(질문 13 — 영수증에는
  비목 칸이 없어 비목별 실제는 만들지 않는다).
- 회고: 확정본 메타(RetroArtifactSummary). 메모 상태면 retro_state='메모'이고, 사람이 '메모 항목으로 쓰기'를
  켰을 때만 메모 항목으로 같은 꼴의 요약을 만든다(3-1-4).
- 계획 대비 변경: 계획서 meta.plan_facts(P-9) ↔ 지금 event. plan_facts가 없는 옛 계획서는 해시 비교로 '바뀐 칸'만.

출석률·응답률·집행률은 여기서 코드가 계산한다(app.numbers.ratio — 사사오입, 질문 22). AI는 계산하지 않는다.
이름·연락처·주관식 원문·상호·카드 끝자리는 이 묶음에 들어오지 않는다(2-4) — 계약 모델에 칸이 없다.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import PrivateAttr, ValidationError

from app.contracts import (
    PROFILE_REQUIRED, AttendanceCounts, FactAttendance, FactSpend, ReportFacts, ReportInputs,
    RetroArtifactSummary, RetroRecord, SurveyArtifactSummary,
)
from app.events.schema import Event, format_date_ko
from app.numbers import ratio

RETRO_FILE = ("outputs", "retro", "retro.json")


@dataclass
class PlanChange:
    """계획 대비 바뀐 칸(〔표:변경〕 한 행). before가 None이면 옛 계획서라 변경 전 값을 모른다(사람이 씀)."""
    field: str           # date·time·venue·capacity
    label: str
    before: str | None
    after: str


@dataclass
class Extras:
    """사실 묶음에 딸린 코드 전용 값(계약 밖, AI로 보내지 않는다)."""
    folder: Path | None = None
    changes: list[PlanChange] = field(default_factory=list)
    plan_facts_known: bool = False      # 계획서 meta에 plan_facts가 있었는가
    has_plan: bool = False
    survey_close: date | None = None
    roster_names: list[str] = field(default_factory=list)   # 이름 사전(검사 전용 — 지침·블록에 쓰지 않음)
    owner_names: list[str] = field(default_factory=list)    # 진행표 담당 칸 가운데 직위·부서로 확인되지 않은 값
    allowed_owners: list[str] = field(default_factory=list) # 진행표 담당 칸에 그대로 둘 값(직위·부서·역할)
    purged: bool = False                # 개인정보 삭제로 명단이 지워졌다(삭제 기록 있음)


class Facts(ReportFacts):
    """ReportFacts + 코드 전용 값(Extras). 직렬화(API·스냅샷)에는 ReportFacts 칸만 나간다."""
    _x: Extras = PrivateAttr(default_factory=Extras)

    @property
    def x(self) -> Extras:
        return self._x

    def public(self) -> ReportFacts:
        return ReportFacts.model_validate(self.model_dump())


def _inputs(inputs) -> ReportInputs:
    if isinstance(inputs, ReportInputs):
        return inputs
    if inputs is None:
        return ReportInputs()
    if hasattr(inputs, "model_dump"):
        return ReportInputs.model_validate(inputs.model_dump())
    return ReportInputs.model_validate(dict(inputs))


# ---- 출석 ----------------------------------------------------------------------------

def _counts(folder: Path) -> tuple[AttendanceCounts | None, str, list[str]]:
    """(집계, 원천, 이름 사전). 명단이 있으면 명단, 없으면 집계 파일."""
    from app.roster import counts as rc
    from app.roster.store import read_optional
    try:
        roster = read_optional(folder)
    except Exception:      # noqa: BLE001 — 깨진 명단: 집계 파일로(이름 사전은 비움, 생성 쪽 맥락이 따로 막는다)
        roster = None
    if roster is not None and roster.attendees:
        names = [n for a in roster.attendees for n in (a.name, a.name_en) if n and n.strip()]   # 영문 성명도(redact·S2와 같은 사전)
        return rc.compute(roster), "roster", names
    return rc.read(folder), "counts_file", []


def attendance(event: Event, folder: Path, inp: ReportInputs) -> tuple[FactAttendance, list[str]]:
    c, source, names = _counts(folder)
    applied = c.applied if c else None
    checked = c.checked_in if c else None
    used = inp.attendance_override if inp.attendance_override is not None else checked
    src = "override" if inp.attendance_override is not None else source
    # 출석률 = 출석 ÷ 신청(신청이 없으면 정원). 사사오입 소수 셋째 자리(표에는 %로 첫째 자리)
    denom = applied if applied else event.audience.capacity
    fa = FactAttendance(capacity=event.audience.capacity, applied=applied, checked_in=checked,
                        walk_in=c.walk_in if c else 0, used=used, rate=ratio(used, denom, 3),
                        by_role=dict(c.by_role) if c else {}, source=src)   # type: ignore[arg-type]
    return fa, names


def rate_basis(a: FactAttendance) -> str | None:
    """출석률 분모 이름 — '신청'(신청 수가 있을 때) 또는 '정원'(신청이 없거나 0일 때). 표·지침이 분모를 밝혀 적게 한다."""
    if a.rate is None:
        return None
    return "신청" if a.applied else "정원"


def rate_label(a: FactAttendance) -> str:
    basis = rate_basis(a)
    return f"출석률(출석 ÷ {basis})" if basis else "출석률"


# ---- 만족도·집행·회고 ---------------------------------------------------------------

def _meta(folder: Path, module_id: str):
    from app.artifacts_meta import read_artifact_meta
    try:
        return read_artifact_meta(folder, module_id)
    except Exception:      # noqa: BLE001 — 깨진 메타는 '없음'으로(원천 상태 문구에 남긴다)
        return None


def survey(folder: Path) -> SurveyArtifactSummary | None:
    s = _meta(folder, "survey")
    if s is None or getattr(s, "summary_sha256", None) is None:
        return None
    return s


def spend(event: Event, folder: Path) -> FactSpend:
    """계획 예산(예산표)과 확정 영수증 합계(영수증 메타). 집행률은 확정 영수증이 있을 때만 코드가 계산한다."""
    r = _meta(folder, "receipts")
    budget_total = event.budget.total
    by_plan: dict[str, int] = {}
    for it in event.budget.items:
        cat = it.category.strip() or "비목 없음"
        by_plan[cat] = by_plan.get(cat, 0) + it.amount
    confirmed = getattr(r, "confirmed", 0) if r is not None else 0
    total = getattr(r, "confirmed_total", 0) if r is not None else 0
    return FactSpend(
        budget_total=budget_total, receipts_total=total, receipts_confirmed=confirmed,
        rate=ratio(total, budget_total, 3) if budget_total and confirmed else None,
        by_category=by_plan,
    )


def read_retro_record(folder: Path) -> RetroRecord | None:
    path = Path(folder).joinpath(*RETRO_FILE)
    try:
        return RetroRecord.model_validate_json(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError, ValidationError):
        return None


def memo_summary(rec: RetroRecord) -> RetroArtifactSummary:
    """메모 상태 회고를 '메모 항목으로 쓰기'로 고른 경우의 요약 — 확정본 요약과 같은 꼴(3-1-4)."""
    nxt = [{"id": i.id, "area": i.area, "text": i.text} for i in rec.items if i.section == "next" and i.for_report]
    good = [{"id": i.id, "text": i.text} for i in rec.items if i.section == "good" and i.for_report]
    bad = [{"id": i.id, "text": i.text} for i in rec.items if i.section == "bad" and i.for_report]
    return RetroArtifactSummary(next_items=nxt, good_for_report=good, bad_for_report=bad)


def retro(folder: Path, inp: ReportInputs) -> tuple[RetroArtifactSummary | None, str]:
    s = _meta(folder, "retro")
    if s is not None and getattr(s, "finalized_at", None) is not None:
        return s, "확정"
    rec = read_retro_record(folder)
    if rec is not None and rec.state == "확정":
        # 회고 갈래 메타가 아직 없을 때(같은 꼴로 확정본을 읽는다)
        return memo_summary(rec).model_copy(update={"finalized_at": rec.finalized_at}), "확정"
    if rec is not None and rec.items:
        return (memo_summary(rec) if inp.retro_use_memo and not inp.retro_skip else None), "메모"
    return None, "없음"


# ---- 계획 대비 변경 ---------------------------------------------------------------------

def _hhmm(dt) -> str | None:
    return dt.strftime("%H:%M") if dt is not None else None


def plan_changes(event: Event, folder: Path) -> tuple[list[PlanChange], bool, bool]:
    """(바뀐 칸, plan_facts가 있었는가, 계획서가 있었는가)."""
    from app.docs import store as ds
    from app.events.artifacts import hash_fields
    try:
        meta = ds.read_meta(folder, "plan")
    except Exception:      # noqa: BLE001
        meta = None
    if meta is None:
        return [], False, False
    pf = getattr(meta, "plan_facts", None)
    now_time = f"{_hhmm(event.starts_at)}~{_hhmm(event.ends_at)}" if event.ends_at else _hhmm(event.starts_at)
    cap_now = f"{event.audience.capacity:,}명" if event.audience.capacity is not None else "없음"
    out: list[PlanChange] = []
    if pf is not None:
        if pf.date != event.start_date:
            out.append(PlanChange("date", "일자", format_date_ko(pf.date), format_date_ko(event.start_date)))
        then_time = f"{pf.start}~{pf.end}" if pf.end else pf.start
        if (pf.start, pf.end) != (_hhmm(event.starts_at), _hhmm(event.ends_at)):
            out.append(PlanChange("time", "시각", then_time or "없음", now_time or "없음"))
        if pf.venue.strip() != event.venue.name.strip():
            out.append(PlanChange("venue", "장소", pf.venue or "없음", event.venue.name or "없음"))
        if pf.capacity != event.audience.capacity:
            cap_then = f"{pf.capacity:,}명" if pf.capacity is not None else "없음"
            out.append(PlanChange("capacity", "인원(정원)", cap_then, cap_now))
        return out, True, True
    # 옛 계획서: 계획서를 만들 때의 해시와 지금 해시만 견준다(변경 전 값은 사람이 쓴다)
    old = meta.field_hashes or {}
    now = hash_fields(event, ["starts_at", "ends_at", "venue.name", "audience.capacity"])
    if any(k in old and old[k] != now.get(k) for k in ("starts_at",)):
        out.append(PlanChange("date", "일시", None, f"{format_date_ko(event.start_date)} {now_time}"))
    elif "ends_at" in old and old["ends_at"] != now.get("ends_at"):
        out.append(PlanChange("time", "시각", None, now_time or "없음"))
    if "venue.name" in old and old["venue.name"] != now.get("venue.name"):
        out.append(PlanChange("venue", "장소", None, event.venue.name or "없음"))
    if "audience.capacity" in old and old["audience.capacity"] != now.get("audience.capacity"):
        out.append(PlanChange("capacity", "인원(정원)", None, cap_now))
    return out, False, True


# ---- 서명부·진행표 담당 ------------------------------------------------------------------

def signin_files(folder: Path) -> int:
    n = 0
    for mid in ("signin_paper", "esign"):
        s = _meta(folder, mid)
        files = list(getattr(s, "files", []) or []) if s is not None else []
        n += sum(1 for f in files if f.lower().endswith((".pdf", ".jpg", ".jpeg", ".png")))
    return n


# 진행표 담당 칸에 **그대로** 둘 역할 낱말(공백 무시 완전 일치만 — '사회 김가상'처럼 이름이 붙은 값은 '담당'으로)
_ROLE_EXACT = frozenset({
    "사회", "사회자", "진행", "진행자", "전원", "전체", "참석자", "참석자전원", "참석자전체", "참가자", "참가자전원", "발표자",
    "발표자전원", "내빈", "내빈전원", "담당", "담당자", "담당부서", "주관", "주관부서", "주최", "주최측", "스태프", "운영",
    "운영진", "운영요원", "운영팀", "좌장", "패널", "연사", "강사", "학생", "교직원", "사무국", "행사팀",
    # 7단계 E2E에서 찾음: 직위만 쓴 담당 칸('사업단장')이 이름 사전에 들어가, 코드가 짓는 표지 서명 줄
    # '○○사업단장 귀하'가 '이름' 오류로 내보내기를 막았다. 학내 직위 낱말도 완전 일치일 때만 그대로 둔다
    "총장", "부총장", "처장", "부처장", "원장", "부원장", "학장", "부학장", "단장", "부단장", "사업단장", "부사업단장",
    "본부장", "센터장", "소장", "학과장", "학부장", "전공주임", "실장", "팀장", "부장", "과장", "위원장", "부위원장",
    "회장", "부회장", "교수", "교원", "직원", "연구원", "책임연구원", "조교",
})


def _scenario_positions(folder: Path) -> set[str]:
    from app.docs import store as ds
    try:
        sc = ds.read_inputs(folder, "scenario", strict=False)
    except Exception:      # noqa: BLE001
        return set()
    out: set[str] = set()
    if sc is not None:
        for g in getattr(sc, "guests", []) or []:
            if g.position.strip():
                out.add(g.position.strip())
        mc = getattr(sc, "mc", None)
        if mc is not None and mc.position.strip():
            out.add(mc.position.strip())
    return out


def _squash(s: str) -> str:
    return "".join((s or "").split())


def owner_split(event: Event, folder: Path | None, dictionary: set[str]) -> tuple[list[str], list[str]]:
    """진행표 담당 칸(program.owner) → (그대로 둘 값, 이름일 수 있는 값). 그대로 두는 것은 **완전 일치**하는 값만이다:
    시나리오 입력의 내빈·사회자 직위(names.json과 짝인 직위), 주관·공동주관 부서, 정해진 역할 낱말(_ROLE_EXACT).
    낱말 끝·포함 판정은 쓰지 않는다('사회 김가상'·'이가상 강사'·'김지원'이 그대로 남지 않게). 나머지는 '담당'으로 바꾸고
    이름 사전에 넣는다(S2, 2-4). 판정은 명단·이름 사전에 기대지 않는다 — 개인정보 삭제로 사전이 비어도 같은 결과
    (삭제 뒤 표 해시가 바뀌거나 [표 다시 채우기]로 실명이 돌아오지 않게, 8장). dictionary는 옛 호출과의 호환용이다."""
    del dictionary
    positions = {_squash(x) for x in (_scenario_positions(folder) if folder is not None else set())}
    orgs = {_squash(x) for x in (event.organizer.department, *event.organizer.co_hosts)} - {""}
    ok: list[str] = []
    names: list[str] = []
    for p in event.program:
        o = p.owner.strip()
        if not o:
            continue
        key = _squash(o)
        allowed = key in positions or key in orgs or key in _ROLE_EXACT
        (ok if allowed else names).append(o)
    return list(dict.fromkeys(ok)), list(dict.fromkeys(names))


def private_names(folder: Path) -> list[str]:
    from app.docs import store as ds
    try:
        n = ds.read_names(folder)
    except Exception:      # noqa: BLE001
        return []
    return [*n.guests.values(), n.mc, *n.mask]


def _purged(folder: Path) -> bool:
    """개인정보 삭제로 명단이 지워졌는가 — 명단 파일이 없고 비개인 집계가 있으면 그렇게 본다(2-3)."""
    from app.privacy import roster_path
    return not roster_path(folder).exists() and (Path(folder) / "outputs" / "attendance_counts.json").is_file()


# ---- 묶음 -----------------------------------------------------------------------------------

def missing_required(inp: ReportInputs, survey_s: SurveyArtifactSummary | None) -> list[str]:
    want = PROFILE_REQUIRED.get(inp.profile, [])
    have = {"운영결과": bool(set(inp.effective_parts()) & {"main", "summary"}),
            "참가인원 및 명단": inp.roster_attachment is True,
            "사진": any(p.use_in_report for p in inp.photos),
            "참여자 만족도조사": survey_s is not None}
    return [w for w in want if not have.get(w, False)]


def _survey_close(folder: Path) -> date | None:
    from app.contracts import SurveyInputs
    try:
        raw = (Path(folder) / "outputs" / "survey" / "inputs.json").read_text(encoding="utf-8")
        s = SurveyInputs.model_validate_json(raw)
    except (OSError, ValueError, ValidationError):
        return None
    return s.window.closes_at.date() if s.window.closes_at else None


def build_facts(event: Event, folder: Path, inputs=None) -> Facts:
    """2-1 표의 메타만 읽어 사실 묶음을 만든다. 저장하지 않는다(확정 때 스냅샷만 저장, 3-1-9)."""
    folder = Path(folder)
    inp = _inputs(inputs)
    att, roster_names = attendance(event, folder, inp)
    sv = survey(folder)
    sp = spend(event, folder)
    rt, rstate = retro(folder, inp)
    changes, pf_known, has_plan = plan_changes(event, folder)
    dictionary = {n.strip() for n in [*roster_names, *private_names(folder)] if n and len(n.strip()) >= 2}
    ok, owner_names = owner_split(event, folder, dictionary)
    sources: dict[str, str] = {}
    if att.checked_in is None:
        sources["출석"] = "당일 출석 반영(D+1) 전입니다 — 신청 수로 쓰거나 반영한 뒤 쓰세요" \
            if att.applied is not None else "명단이 없습니다"
    else:
        sources["출석"] = f"출석 반영됨({'개인정보 삭제 뒤 비개인 집계' if att.source == 'counts_file' else '명단'})"
    if att.source == "override":
        sources["출석"] += " · 사람이 고친 값을 씁니다"
    sources["만족도"] = (f"집계 있음(응답 {sv.responses}건)" + (f" · 경고: {', '.join(sv.warnings)}" if sv.warnings else "")
                      if sv is not None else "만족도 집계가 없습니다 — 만족도 표와 해석을 뺍니다")
    sources["집행"] = (f"확정 영수증 {sp.receipts_confirmed}건 — 집행액은 확정 영수증 합계입니다" if sp.receipts_confirmed
                     else "확정한 영수증이 없습니다 — 집행액은 직접 확인해 쓰세요")
    sources["회고"] = {"확정": "회고 확정됨", "메모": "회고가 메모 상태입니다(확정 전)",
                     "없음": "회고가 없습니다 — 평가 및 개선 사항은 직접 쓰세요"}[rstate]
    if rstate == "메모" and inp.retro_use_memo and not inp.retro_skip:
        sources["회고"] += " · 메모 항목으로 씁니다(회고 미확정)"
    sources["계획서"] = ("계획서 당시 값과 견줍니다" if pf_known else
                      "옛 계획서 — 바뀐 칸만 알 수 있어 변경 전 값은 직접 쓰세요" if has_plan else "계획서가 없습니다")
    facts = Facts(attendance=att, survey=sv, spend=sp, retro=rt, retro_state=rstate,   # type: ignore[arg-type]
                  changes_found=[f"{c.label}: {c.before or '(변경 전 값 직접 입력)'} → {c.after}" for c in changes],
                  sources=sources, signin_files=signin_files(folder),
                  missing_required=missing_required(inp, sv))
    facts._x = Extras(folder=folder, changes=changes, plan_facts_known=pf_known, has_plan=has_plan,
                      survey_close=_survey_close(folder),
                      roster_names=sorted(dictionary), owner_names=owner_names, allowed_owners=ok,
                      purged=_purged(folder))
    return facts


# ---- 해시('@fact:*' — 지침 값에 쓴 사실 부분) ----------------------------------------------------

def _h(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def prose_parts(facts: ReportFacts) -> dict[str, object]:
    """AI 지침 값으로 나가는 사실 부분(prompt.fact_sections와 같은 값). 표에만 쓰이는 값(역할별 수·비목별·문항 평균
    숫자)은 넣지 않는다 — 그 값만 바뀌면 '표 다시 채우기'로 바뀜이 꺼진다(2-2 4항)."""
    a, s, sp = facts.attendance, facts.survey, facts.spend
    out: dict[str, object] = {
        "@fact:attendance": [a.applied, a.used, a.rate, a.checked_in is None],
        "@fact:spend": [sp.budget_total, sp.receipts_total, sp.rate, sp.receipts_confirmed],
    }
    if facts.retro is not None:
        out["@fact:retro"] = [facts.retro_state, [i.get("text") for i in facts.retro.next_items],
                              [i.get("text") for i in facts.retro.good_for_report],
                              [i.get("text") for i in facts.retro.bad_for_report]]
    else:
        out["@fact:retro"] = [facts.retro_state]
    if s is not None:
        out["@fact:survey"] = [s.responses, s.response_rate, s.mean5, s.score100, s.target_met,
                               [(q.label, q.group) for q in s.questions], s.free_text_summary]
    else:
        out["@fact:survey"] = None
    return out


def fact_prose(facts: ReportFacts, part: str) -> dict[str, str]:
    return {k: _h(v) for k, v in prose_parts(facts).items()}


# ---- 검사 허용 값(EXTRA_PEOPLE·EXTRA_AMOUNTS·EXTRA_DATES) ---------------------------------------

def _read_inputs(folder: Path) -> ReportInputs:
    from app.docs import store as ds
    try:
        got = ds.read_inputs(folder, "report", strict=False)
    except Exception:      # noqa: BLE001
        got = None
    return got if isinstance(got, ReportInputs) else ReportInputs()


def _ints_in(texts) -> list[int]:
    import re
    out: list[int] = []
    for t in texts:
        for m in re.finditer(r"(\d[\d,]*)\s*(?:명|건|개|팀|회|곳|개사|개 기관)", t or ""):
            try:
                out.append(int(m.group(1).replace(",", "")))
            except ValueError:
                pass
    return out


def extra_people(event: Event, folder: Path) -> list[int]:
    inp = _read_inputs(folder)
    f = build_facts(event, folder, inp)
    a = f.attendance
    vals = [a.capacity, a.applied, a.checked_in, a.used, a.walk_in or None, inp.attendance_override,
            inp.population, inp.org_count, inp.press_count, *a.by_role.values()]
    if f.survey is not None:
        vals += [f.survey.responses, f.survey.attendees]
    if f.retro is not None:
        vals += _ints_in(i.get("text", "") for i in
                         [*f.retro.next_items, *f.retro.good_for_report, *f.retro.bad_for_report])
    vals += _ints_in(r.text for r in inp.results)
    vals += _ints_in([*(t.target for t in inp.targets), *(t.actual or "" for t in inp.targets)])
    # 7단계 E2E에서 찾음: 코드가 짓는 〔표:변경〕의 '계획' 칸(계획서 당시 정원)이 '인원' 주의로 걸렸다 — 변경 전 값도 사실이다
    vals += _ints_in([c.before or "" for c in f.x.changes] + [c.before or "" for c in inp.changes])
    return sorted({int(v) for v in vals if v is not None})


def extra_amounts(event: Event, folder: Path) -> list[int]:
    f = build_facts(event, folder, _read_inputs(folder))
    sp = f.spend
    vals = [sp.budget_total, sp.receipts_total, *sp.by_category.values()]
    return sorted({int(v) for v in vals if v})


def extra_dates(event: Event, folder: Path) -> list[date]:
    inp = _read_inputs(folder)
    f = build_facts(event, folder, inp)
    out: list[date] = []
    if f.x.survey_close:
        out.append(f.x.survey_close)
    out += [p.taken_on for p in inp.photos if p.taken_on]
    # 7단계 E2E에서 찾음: 표지 서명 줄의 보고일(사람 입력)이 '근거 없는 날짜'로 걸렸다(5-1 허용 날짜에 보고일이 있다).
    # 비우면 코드가 오늘을 넣으므로 오늘도 허용한다
    from app.checks.fact_dates import _text_dates
    out += _text_dates(inp.sign_block.get("보고일", ""), event)
    out.append(date.today())
    from app.report import snapshot
    snap = snapshot.read(folder)
    if snap is not None:
        out.append(snap.finalized_at.date())
    return out
