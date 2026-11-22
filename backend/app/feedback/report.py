"""분석 보고서 페이지 데이터 — **코드가 표로 짓는다**(docs/stage7-design.md 3-3-5, 결정 15 취지, 질문 40).

AI 서술 보고서는 쓰지 않는다(한 번에 서술은 요청끼리 섞이고 날짜를 지어냈다 — 실측). v1 기본은 요청 표 → 요청마다
상태·답 → 채택한 요청의 이슈 초안. 묶음 표·코드 점수·단계 공개 표는 묶기를 돌렸을 때의 선택 표시다.

코드 점수(묶음): 종류(버그 3·기능 2) + 요청자 수(최대 3) + 난이도(S +1·L −1, 묶음 안 다수) — 5 이상 P1·4 P2·그 아래 P3.

판별 추천(1.8): AI 1건 결과의 verdict(고칠 만함·검토 필요·보류·범위 밖)에 코드가 '중복 추정'을 더한다 — 원문이 같은
앞선 요청이 있거나, 묶기에서 '같은 변경'으로 묶인 두 번째 뒤 요청. 추천일 뿐 상태는 관리자가 고른다.
받은 글이 봉투 판 2(정리본 + 원문, organize.split)이면 has_organized로 알린다.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime

from pydantic import BaseModel, Field

from app.contracts import FR_CLOSED_STATUSES, FRInboxRecord, JobView
from app.feedback import organize as og
from app.feedback.inbox import AnalysisEntry, GroupsFile, InboxStore, ItemExtra

SUMMARY_FAILED = "요약 실패 — 원문 확인"
ANALYSIS_FAILED = "분석 실패"
CLUSTER_HINT_AT = 10
CLUSTER_HINT = "미처리 요청이 10건 이상입니다. [묶기]를 써 보세요(선택 기능 — 합치기는 직접 확인합니다)."
OPEN_STATUSES = ("접수", "검토 중")
VERDICTS = ("fix", "review", "hold", "out_of_scope", "duplicate")


def code_score(kinds: list[str], labels: list[str], difficulties: list[str]) -> int:
    base = 3 if "bug" in kinds else 2 if "feature" in kinds else 0
    base += min(3, len(set(labels)))
    diffs = [d for d in difficulties if d in ("S", "M", "L")]
    if diffs:
        top = Counter(diffs).most_common(1)[0][0]
        base += 1 if top == "S" else -1 if top == "L" else 0
    return base


def priority(score: int) -> str:
    return "P1" if score >= 5 else "P2" if score == 4 else "P3"


class ReportHead(BaseModel):
    first_at: datetime | None = None
    last_at: datetime | None = None
    total: int = 0
    requesters: int = 0
    sources: dict[str, int] = Field(default_factory=dict)
    analyzed: int = 0
    analyzed_at: datetime | None = None
    provider_id: str = ""
    open: int = 0
    cluster_hint: str | None = None


class ItemRow(BaseModel):
    fr_id: str
    at: datetime
    label: str
    source: str
    file_label: str | None = None
    kind_user: str
    ai_kind: str | None = None
    kind_mismatch: bool = False
    module_hint: str | None = None
    ai_module: str | None = None
    summary: str = ""              # AI 요약(관리자 고침이 있으면 그것), 실패면 SUMMARY_FAILED·ANALYSIS_FAILED
    summary_state: str = "none"    # none · ok · summary_failed · failed · edited
    difficulty: str | None = None
    injection: bool = False
    personal_info: bool = False
    needs_clarification: bool = False
    clarification_question: str = ""
    scope_note: str = ""
    verdict: str | None = None     # 판별 추천 fix · review · hold · out_of_scope · duplicate(코드) — 관리자가 확정
    verdict_reason: str = ""
    verdict_by: str = ""           # 'ai' · 'code'(중복 추정)
    has_organized: bool = False    # 보낸 사람 PC에서 AI로 정리한 요청서가 함께 왔다(원문도 함께)
    status: str
    reply: str
    reply_pushed: bool
    issue_no: int | None = None
    blocks_release: bool = False
    text: str                      # 원문(화면은 글자로만 그린다, S18). 1년 만료 뒤에는 빈 글
    text_expired: bool = False
    app_version: str | None = None
    route: str | None = None
    last_error_code: str | None = None


class GroupRow(BaseModel):
    id: str
    title: str
    relation: str
    member_ids: list[str]
    count: int
    requesters: int
    modules: list[str]
    kinds: list[str]
    code_score: int
    code_priority: str
    ai_priority: str = ""
    ai_reason: str = ""
    confirmed: bool = False
    decision: str | None = None
    issue_no: int | None = None


class WarnRow(BaseModel):
    fr_id: str
    kind: str                      # 주입 표시 · 요약 실패 · 분석 실패 · 종류 불일치
    detail: str = ""


class StageRow(BaseModel):
    stage: int
    open_bugs: int
    blocking: int


class ReportView(BaseModel):
    head: ReportHead
    items: list[ItemRow]
    groups: list[GroupRow] = Field(default_factory=list)
    groups_error: str = ""
    warnings: list[WarnRow] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)       # fr_id
    out_of_scope: list[str] = Field(default_factory=list)    # fr_id
    stages: list[StageRow] = Field(default_factory=list)
    ai_available: bool = False
    running_job: JobView | None = None      # 진행 중인 분석 작업(화면을 다시 열면 이어 붙는다)


def _row(r: FRInboxRecord, e: AnalysisEntry | None, ex: ItemExtra | None) -> ItemRow:
    a = e.analysis if e else None
    state = e.state if e else "none"
    summary = ""
    if ex and ex.summary_edit:
        summary, state = ex.summary_edit, "edited"
    elif e and e.state == "ok" and a:
        summary = a.summary
    elif e and e.state == "summary_failed":
        summary = SUMMARY_FAILED
    elif e and e.state == "failed":
        summary = ANALYSIS_FAILED
    ctx = r.context
    return ItemRow(
        fr_id=r.fr_id, at=r.at, label=r.label, source=r.source, file_label=r.file_label, kind_user=r.kind_user,
        ai_kind=a.kind if a else None, kind_mismatch=bool(e and e.kind_mismatch), module_hint=r.module_hint,
        ai_module=a.module if a else None, summary=summary, summary_state=state,
        difficulty=a.difficulty if a else None, injection=bool(a and a.contains_instructions_to_ai),
        personal_info=bool(a and a.contains_personal_info), needs_clarification=bool(a and a.needs_clarification),
        clarification_question=a.clarification_question if a else "", scope_note=a.scope_note if a else "",
        verdict=e.verdict if e and e.verdict in VERDICTS else None,
        verdict_reason=e.verdict_reason if e and e.verdict in VERDICTS else "",
        verdict_by="ai" if e and e.verdict in VERDICTS else "", has_organized=og.split(r.text)[0] is not None,
        status=r.status, reply=r.reply, reply_pushed=r.reply_pushed,
        issue_no=ex.issue_no if ex else None, blocks_release=bool(ex and ex.blocks_release), text=r.text,
        text_expired=(not r.text and r.final_at is not None),
        app_version=ctx.app_version if ctx else None, route=ctx.route if ctx else None,
        last_error_code=ctx.last_error_code if ctx else None)


KIND_TEXT = {"feature": "기능 추가", "bug": "고장·오류", "question": "질문", "out_of_scope": "범위 밖", "unclear": "불분명"}


def _kind_name(k: str | None) -> str:
    return KIND_TEXT.get(k or "", k or "—")


def _norm(text: str) -> str:
    return " ".join(og.split(text)[1].split())


def duplicate_hints(recs: list[FRInboxRecord], gf: GroupsFile) -> dict[str, str]:
    """{fr_id: 이유} — 코드가 짓는 '중복 추정'. 요청끼리 AI에게 섞어 보이지 않는다."""
    out: dict[str, str] = {}
    first: dict[str, FRInboxRecord] = {}
    for r in sorted(recs, key=lambda x: (x.at, x.fr_id)):
        key = _norm(r.text)
        if not key:
            continue
        if key in first:
            out[r.fr_id] = f"원문이 같은 요청이 먼저 왔습니다(번호 {first[key].fr_id[:8]})"
        else:
            first[key] = r
    by_id = {r.fr_id: r for r in recs}
    for g in gf.groups:
        if g.relation != "duplicate":
            continue
        members = sorted((by_id[i] for i in g.member_ids if i in by_id), key=lambda x: (x.at, x.fr_id))
        for r in members[1:]:
            out.setdefault(r.fr_id, f"묶기에서 같은 변경으로 묶였습니다(먼저 온 요청 번호 {members[0].fr_id[:8]})")
    return out


def group_rows(gf: GroupsFile, recs: dict[str, FRInboxRecord], entries: dict[str, AnalysisEntry]) -> list[GroupRow]:
    out = []
    for g in gf.groups:
        members = [recs[i] for i in g.member_ids if i in recs]
        kinds, mods, diffs = [], [], []
        for r in members:
            e = entries.get(r.fr_id)
            a = e.analysis if e else None
            k = a.kind if a and a.kind in ("feature", "bug", "question") else r.kind_user
            kinds.append(k)
            m = a.module if a and a.module != "unknown" else r.module_hint
            if m and m not in mods:
                mods.append(m)
            diffs.append(a.difficulty if a else "unknown")
        score = code_score(kinds, [r.label for r in members], diffs)
        out.append(GroupRow(id=g.id, title=g.title, relation=g.relation, member_ids=list(g.member_ids),
                            count=len(members), requesters=len({r.label for r in members}), modules=mods,
                            kinds=sorted(set(kinds)), code_score=score, code_priority=priority(score),
                            ai_priority=g.ai_priority, ai_reason=g.ai_reason, confirmed=g.confirmed,
                            decision=g.decision, issue_no=g.issue_no))
    return out


def build(store: InboxStore, *, ai_available: bool, module_stage: dict[str, int]) -> ReportView:
    recs = store.records()
    an = store.analysis()
    extras = store.items()
    gf = store.groups()
    entries = an.entries
    items = sorted((_row(r, entries.get(r.fr_id), extras.get(r.fr_id)) for r in recs), key=lambda x: (x.at, x.fr_id))
    dups = duplicate_hints(recs, gf)
    items = [it.model_copy(update={"verdict": "duplicate", "verdict_reason": dups[it.fr_id], "verdict_by": "code"})
             if it.fr_id in dups else it for it in items]
    by_id = {r.fr_id: r for r in recs}
    open_n = sum(1 for r in recs if r.status in OPEN_STATUSES)
    head = ReportHead(
        first_at=min((r.at for r in recs), default=None), last_at=max((r.at for r in recs), default=None),
        total=len(recs), requesters=len({r.label for r in recs}), sources=dict(Counter(r.source for r in recs)),
        analyzed=sum(1 for r in recs if r.fr_id in entries), analyzed_at=an.last_run_at, provider_id=an.provider_id,
        open=open_n, cluster_hint=CLUSTER_HINT if open_n >= CLUSTER_HINT_AT else None)
    warns: list[WarnRow] = []
    questions, oos = [], []
    for it in items:
        if it.injection:
            warns.append(WarnRow(fr_id=it.fr_id, kind="주입 표시", detail="요청 원문에 AI에게 시키는 글이 있습니다"))
        if it.summary_state == "summary_failed":
            warns.append(WarnRow(fr_id=it.fr_id, kind="요약 실패", detail=SUMMARY_FAILED))
        if it.summary_state == "failed":
            e = entries.get(it.fr_id)
            warns.append(WarnRow(fr_id=it.fr_id, kind="분석 실패", detail=(e.error if e else "")[:200]))
        if it.kind_mismatch:
            warns.append(WarnRow(fr_id=it.fr_id, kind="종류 불일치",
                                 detail=f"고른 종류 {_kind_name(it.kind_user)} · AI {_kind_name(it.ai_kind)}"))
        if it.kind_user == "question" or it.ai_kind == "question":
            questions.append(it.fr_id)
        if it.ai_kind == "out_of_scope":
            oos.append(it.fr_id)
    stages: dict[int, StageRow] = {}
    for it in items:
        if it.status in FR_CLOSED_STATUSES:     # 채택·보류는 아직 열린 일(보관 기한 기준인 FR_FINAL_STATUSES와 다름)
            continue
        kind = it.ai_kind if it.ai_kind in ("bug", "feature", "question") else it.kind_user
        mod = it.ai_module if it.ai_module and it.ai_module != "unknown" else it.module_hint
        if kind != "bug" or mod not in module_stage:
            continue
        st = module_stage[mod]
        row = stages.setdefault(st, StageRow(stage=st, open_bugs=0, blocking=0))
        row.open_bugs += 1
        row.blocking += 1 if it.blocks_release else 0
    return ReportView(head=head, items=items, groups=group_rows(gf, by_id, entries), groups_error=gf.error,
                      warnings=warns, questions=questions, out_of_scope=oos,
                      stages=[stages[k] for k in sorted(stages)], ai_available=ai_available)
