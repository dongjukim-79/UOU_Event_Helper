"""바깥 Claude(MCP 커넥터) 초안 — 지침 받기·저장 없는 검사·초안 저장의 공용 함수(docs/mcp-design.md 3장·7-1·12장).

규칙은 앱 [만들기](app.pipeline.generate)와 한곳에서 나온다:
- 지침(brief)은 gen.prepare(ctx, GenerateRequest()) → PartPrep.draft_prompt와 같은 함수 출력이다.
- 검사(check)와 저장(submit)은 gen.tidy_draft(정리) → gen.part_blocks(블록) → gen.finalize(끼우기·검사) 순서다.
- 저장은 gen.run(external=ExternalSource)로 JobManager 작업 안에서 돈다 — 초안 AI 호출만 건너뛰고 앱 공급자로
  검토·재작성(review_rewrite)을 거친 뒤(12장 4) commit_generation(adopt='never')로 생성본을 남긴다. 계획서는
  approval_doc으로 기안 본문 part를 짓는다. 현재본은 문서가 없을 때만 새로 생긴다(12장 1).

이름 사전 거름(6-3)은 "이름은 코드가 끼운다"(decisions.md:103)는 **품질 원칙** 장치다. 가림 기능(2026-11-20 D4로 없앰)이
아니며 개인정보 보호 장치라고 주장하지 않는다. 사전에 없는 이름(사람이 산문에 직접 친 이름)은 그대로 나갈 수 있다.
두 글자 한글 이름은 흔한 낱말과 겹치기 쉬워(예: '이상') 앞뒤가 한글이 아닐 때만(뒤에 '님'은 허용) 바꾼다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.blocks.fill import BoundariesBroken, find_markers, unfill_blocks
from app.blocks.markers import MARKER_RE, PAGE_BREAK, PAGE_BREAK_KEY, marker, spec_of
from app.contracts import Finding, GenerateRequest, JobView
from app.docs import store as ds
from app.events.schema import Event
from app.events.store import now_kst
from app.mcp_access import EXTERNAL_MODULES
from app.modules import registry
from app.pipeline import generate as gen
from app.pipeline.context import DocContext
from app.pipeline.names import secret_values
from app.prompting.skeleton import APPROVAL_LEAD

log = logging.getLogger(__name__)

AUTHOR = "external:claude-mcp"
MAX_BYTES = 200 * 1024                  # 본문 상한(5-6)
RATE_LIMIT = 3                          # 같은 행사·모듈 분당 저장 상한(5-6)
RATE_WINDOW_S = 60.0
NOTE_MAX = 200
LOG_FILE = "mcp.jsonl"                  # 행사 폴더 log/ 아래(본문 없이 한 줄씩, 5-8)
NAME_MARK = "〔이름〕"                   # 블록 밖 본문에서 이름 사전의 이름을 바꿔 넣는 자리
JOB_KIND = "external_draft"             # JobManager 안 종류(JobView.kind는 'doc')
# 화면 단추 이름은 DocPage.tsx의 '새 생성본이 있습니다' 알림과 같다(tests/test_external_drafts.py가 확인)
ADOPT_PATH = ("행사도우미 앱 [행사 목록]에서 이 행사를 열고, 이 문서 카드의 [열기]를 누른 뒤, "
              "문서 화면 위 '새 생성본이 있습니다' 알림에서 [새 생성본 보기]로 확인하고 [현재본으로 바꾸기]를 누르면 확정됩니다")
APP_HINT = ADOPT_PATH + ". 내보내기·결재·발송은 사람이 합니다."
APP_HINT_CURRENT = "문서가 처음 생겨 이 초안이 현재본이 되었습니다. 앱에서 확인한 뒤 내보내기·결재는 사람이 합니다."


class ExternalError(Exception):
    """MCP 경로 오류(ErrorBody + 덧붙일 칸). main.py의 ApiError 처리기가 extra를 같이 싣는다."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra


# ---- 열림·범위 ------------------------------------------------------------------------

def open_doc_module(module_id: str, *, write: bool = False):
    """열린 글 문서 모듈만 받는다(3장 module_not_open — doc_module이 열림 여부를 보지 않는 빈틈을 막는다).
    write=True면 바깥 초안을 받는 모듈(1차: 계획서·협조 공문)만."""
    m = registry.get(module_id)
    if m is None or m.doc_kind is None:
        raise ExternalError(404, "not_found", f"글 문서 모듈이 아닙니다: {module_id}")
    if not registry.is_enabled(m):
        raise ExternalError(404, "module_not_open", f"'{m.name}' 기능이 아직 열리지 않았습니다.")
    if write and module_id not in EXTERNAL_MODULES:
        names = "·".join(registry.get(x).name for x in sorted(EXTERNAL_MODULES) if registry.get(x))
        raise ExternalError(404, "module_not_open", f"바깥 초안은 아직 {names}만 받습니다('{m.name}'는 앱에서 만드세요).")
    return m


def main_part(part: str | None) -> str:
    if part not in (None, "", ds.MAIN):
        raise ExternalError(422, "invalid", "바깥 초안은 본문(main)만 씁니다. 기안 본문 등 부속은 코드가 짓습니다.")
    return ds.MAIN


def check_size(markdown: str) -> int:
    n = len(markdown.encode("utf-8"))
    if n > MAX_BYTES:
        raise ExternalError(413, "too_large", f"원고가 너무 큽니다({n:,}바이트 — 상한 {MAX_BYTES:,}바이트).")
    return n


class RateLimiter:
    """같은 행사·모듈 분당 상한(프로세스 안, app.state.mcp_rate)."""

    def __init__(self, limit: int = RATE_LIMIT, window_s: float = RATE_WINDOW_S, clock=time.monotonic) -> None:
        self.limit = limit
        self.window_s = window_s
        self.clock = clock
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, event_id: str, module_id: str) -> None:
        now = self.clock()
        with self._lock:
            q = self._hits.setdefault((event_id, module_id), deque())
            while q and now - q[0] >= self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                wait = int(self.window_s - (now - q[0])) + 1
                raise ExternalError(429, "rate_limited",
                                    f"같은 문서에는 1분에 {self.limit}번까지만 저장합니다. {wait}초 뒤에 다시 하세요.",
                                    retry_after_s=wait)
            q.append(now)


# ---- 준비 -----------------------------------------------------------------------------

def missing_message(fields: Iterable[str]) -> str:
    """빈 필수 칸을 앱 화면의 칸 이름(장소·일시 등)으로 알린다. fields[]의 기계값은 그대로 따로 싣는다."""
    from app.events.artifacts import FIELD_LABELS
    labels = list(dict.fromkeys(FIELD_LABELS.get(f, FIELD_LABELS.get(f.split(".")[0], "기타 기본정보")) for f in fields))
    return ("필수 기본정보가 비어 있습니다: " + ", ".join(labels)
            + " — 행사도우미 앱에서 이 행사를 열고 오른쪽 위 [기본정보 수정]을 눌러 "
            + ("그 칸을" if len(labels) == 1 else "그 칸들을") + " 채워 주세요.")


def prepare(ctx: DocContext) -> gen.Prepared:
    """앱 [만들기]와 같은 준비. 필수 기본정보가 비면 422 missing_inputs(fields[])."""
    try:
        prep = gen.prepare(ctx, GenerateRequest())
    except gen.PipelineError as e:
        if isinstance(e.detail, list) and e.detail:
            raise ExternalError(422, "missing_inputs", missing_message(e.detail), fields=list(e.detail)) from e
        raise ExternalError(e.status, e.code, e.message) from e
    if not prep.uses_ai or not prep.parts:
        raise ExternalError(404, "module_not_open", "이 문서는 바깥 초안을 받지 않습니다(코드가 전부 만듭니다).")
    return prep


def main_prep(prep: gen.Prepared) -> gen.PartPrep:
    return next(p for p in prep.parts if p.part == ds.MAIN)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def brief_token(prep: gen.Prepared) -> str:
    """지침 지문: 스냅숏의 필드·산출물·서술 해시 + 양식 묶음 + 지침 본문 해시.

    take_snapshot이 이미 모듈의 requires·uses 칸과 reads_artifacts·문서별 입력으로 좁혀 두었으므로 그대로 쓴다
    (무관한 칸 수정으로 거부되지 않는다). 지침 본문 해시가 들어가므로 지침에 쓰이는 날짜 기준(오늘)이 바뀌어
    지침 글이 달라지면 다시 받아야 한다. 검사 지문(check_fingerprint)은 넣지 않는다.
    """
    pp = main_prep(prep)
    snap = prep.snapshot
    payload = {
        "module": prep.module_id,
        "fields": snap.field_hashes, "artifacts": snap.artifact_hashes, "prose": snap.prose_hashes,
        "bundle": [prep.ctx.bundle.id, prep.ctx.bundle.sha256],
        "system": _sha(pp.draft_prompt.system), "user": _sha(pp.draft_prompt.user),
    }
    return "bt_" + _sha(json.dumps(payload, ensure_ascii=False, sort_keys=True))[:40]


# ---- 이름 사전 거름(6-3, 품질 주의) ------------------------------------------------------

def _name_regex(values: Iterable[str]) -> re.Pattern[str] | None:
    parts: list[str] = []
    seen: set[str] = set()
    for raw in sorted({(v or "").strip() for v in values}, key=len, reverse=True):
        if len(raw) < 2 or raw in seen:
            continue
        seen.add(raw)
        core = re.sub(r"\s+", "", raw)
        if re.fullmatch(r"[가-힣]{2,}", core):
            body = r"\s?".join(re.escape(ch) for ch in core)
            if len(core) == 2:
                parts.append(rf"(?<![가-힣]){body}(?=님|[^가-힣]|$)")
            else:
                parts.append(rf"(?<![가-힣]){body}")
        else:
            parts.append(re.escape(raw))
    return re.compile("|".join(parts)) if parts else None


@dataclass
class NameFilter:
    pattern: re.Pattern[str] | None

    @classmethod
    def for_event(cls, event: Event, folder: Path, settings) -> "NameFilter":
        from app.roster.store import read_optional as read_roster
        names = ds.read_names(folder)
        try:
            roster = read_roster(folder)
        except Exception:   # noqa: BLE001 — 명단이 깨졌어도 읽기는 막지 않는다(사전에서 명단 이름만 빠짐)
            roster = None
        return cls(_name_regex(secret_values(event, names, settings, roster)))

    def apply(self, text: str) -> tuple[str, int]:
        """블록 밖 글의 사전 이름 → 〔이름〕. 표식(〔…〕) 안은 건드리지 않는다."""
        if self.pattern is None or not text:
            return text, 0
        count = 0
        out: list[str] = []
        pos = 0
        for m in MARKER_RE.finditer(text):
            seg, n = self.pattern.subn(NAME_MARK, text[pos:m.start()])
            out += [seg, m.group(0)]
            count += n
            pos = m.end()
        seg, n = self.pattern.subn(NAME_MARK, text[pos:])
        out.append(seg)
        return "".join(out), count + n

    def text(self, text: str) -> str:
        return self.apply(text)[0]

    def findings(self, found: Iterable[Finding]) -> list[Finding]:
        return [f.model_copy(update={"message": self.text(f.message), "excerpt": self.text(f.excerpt)})
                for f in found]


# ---- 표식 원고 보기(read_doc, view=markers) ----------------------------------------------

class GenerationBrief(BaseModel):
    id: str
    kind: str
    created_at: Any
    author: str | None = None
    note: str = ""
    review_failed: bool = False
    rewrite_rounds: int = 0
    discarded_rewrite: bool = False


class MarkersView(BaseModel):
    """표식 원고 형태의 문서(MCP read_doc). 블록은 표식으로 접고, 블록 밖 사전 이름은 〔이름〕으로 바꿨다."""
    module_id: str
    part: str
    generation_id: str | None = None    # 생성본 보기면 그 id
    exists: bool
    markdown: str                       # 표식 원고(자유 글 — 다리가 데이터 봉투에 넣는다)
    sha256: str                         # 디스크(또는 생성본) 원문의 해시 — 접기 전 값
    user_edited: bool = False
    has_newer_generation: bool = False
    latest_generation: str | None = None
    findings: list[Finding] = Field(default_factory=list)
    finding_counts: dict[str, int] = Field(default_factory=dict)
    names_replaced: int = 0
    generations: list[GenerationBrief] = Field(default_factory=list)
    missing_requires: list[str] = Field(default_factory=list)
    running_job: JobView | None = None


def counts(found: Iterable[Finding]) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in found:
        out[f.level] = out.get(f.level, 0) + 1
    return out


def fold(text: str, names: NameFilter) -> tuple[str, int]:
    """원문 → 표식 원고. 경계가 깨졌으면 422 boundaries_broken(본문을 내보내지 않는다)."""
    try:
        folded = unfill_blocks(text)
    except BoundariesBroken as e:
        raise ExternalError(422, "boundaries_broken",
                            "문서의 고정 블록 경계 주석이 깨져 표식 원고로 바꿀 수 없습니다. 앱에서 문서를 확인해 주세요.",
                            problems=e.problems) from e
    return names.apply(folded)


def _gen_briefs(meta: ds.DocMeta | None) -> list[GenerationBrief]:
    if meta is None:
        return []
    return [GenerationBrief(id=g.id, kind=g.kind, created_at=g.created_at, author=g.author, note=g.note,
                            review_failed=g.review_failed, rewrite_rounds=g.rewrite_rounds,
                            discarded_rewrite=g.discarded_rewrite) for g in meta.generations[-20:]]


def doc_markers_view(event: Event, folder: Path, module_id: str, part: str, names: NameFilter,
                     findings: list[Finding], running_job: JobView | None = None) -> MarkersView:
    disk = ds.read_part(folder, module_id, part)
    meta = ds.read_meta(folder, module_id)
    md, n = fold(disk.text, names)
    found = names.findings(findings)
    return MarkersView(
        module_id=module_id, part=part, exists=disk.sha256 is not None, markdown=md, sha256=disk.sha256 or "",
        user_edited=ds.user_edited(meta, disk.sha256, part),
        has_newer_generation=ds.has_newer_generation(meta, disk.sha256, part),
        latest_generation=meta.latest_generation if meta else None,
        findings=found, finding_counts=counts(found), names_replaced=n, generations=_gen_briefs(meta),
        missing_requires=ds.missing_requires(event, module_id), running_job=running_job)


def generation_markers_view(folder: Path, module_id: str, gen_id: str, part: str, names: NameFilter) -> MarkersView:
    text = ds.read_generation(folder, module_id, gen_id, part)
    snap = ds._read_gen_snapshot(folder, module_id, gen_id)
    raw = snap.findings if part == ds.MAIN else (snap.parts[part].findings if part in snap.parts else [])
    md, n = fold(text, names)
    found = names.findings(raw)
    return MarkersView(module_id=module_id, part=part, generation_id=gen_id, exists=True, markdown=md,
                       sha256=ds.sha256_text(text), findings=found, finding_counts=counts(found), names_replaced=n)


# ---- 지침(get_writing_brief) ----------------------------------------------------------

class BriefText(BaseModel):
    system: str
    user: str


class CurrentState(BaseModel):
    exists: bool
    user_edited: bool
    has_newer_generation: bool


class BriefView(BaseModel):
    module_id: str
    module_name: str
    part: str
    brief: BriefText                    # 앱이 클로드 CLI에 보내는 초안 지침 그대로(자유 글 — 봉투에 넣는다)
    brief_token: str                    # submit_draft에 그대로 돌려준다(사실 CAS)
    required_markers: list[str]         # 빠지면 코드가 보충하는 필수 표식(〔표:개요〕 등)
    allowed_markers: list[str]          # 이 문서에서 코드가 채우는 표식(+ 〔쪽나눔〕, 계획서 〔기안 전문〕 줄)
    current: CurrentState
    on_submit: Literal["became_current", "kept_as_new_draft"]   # 지금 저장하면 어떻게 되는지
    review_after_submit: bool           # 저장 뒤 앱 공급자로 검토·재작성을 돌리는지(12장 4)
    notes: list[str] = Field(default_factory=list)


def brief(prep: gen.Prepared) -> BriefView:
    ctx = prep.ctx
    mid = ctx.module_id
    pp = main_prep(prep)
    built = ctx.blocks()
    # 같은 표식의 예비 자리(default_required)는 보충용이라 지침에는 한 번만 보인다
    required = list(dict.fromkeys(marker(r.key) for r in gen.required_blocks(ctx, ds.MAIN)))
    allowed = sorted({marker(k) for k in built.blocks}) + [PAGE_BREAK]
    notes = ["표는 그리지 말고 표식을 쓰세요. 이름·연락처는 〔내빈:n〕·〔사회자〕·〔연락처〕 표식으로 둡니다.",
             "표식은 지우거나 값으로 채우지 마세요. 표·이름은 저장할 때 앱 코드가 끼웁니다."]
    if mid == "plan":
        allowed.append(APPROVAL_LEAD)
        notes.append(f"맨 끝에 '{APPROVAL_LEAD} …' 한 줄로 내부결재 기안 전문 한 문장을 쓰면 기안 본문은 코드가 짓습니다.")
    disk_sha = ds.current_sha(ctx.folder, mid)
    meta = ds.read_meta(ctx.folder, mid)
    exists = disk_sha is not None
    return BriefView(
        module_id=mid, module_name=ctx.module.name, part=ds.MAIN,
        brief=BriefText(system=pp.draft_prompt.system, user=pp.draft_prompt.user),
        brief_token=brief_token(prep), required_markers=required, allowed_markers=allowed,
        current=CurrentState(exists=exists, user_edited=ds.user_edited(meta, disk_sha),
                             has_newer_generation=ds.has_newer_generation(meta, disk_sha)),
        on_submit="kept_as_new_draft" if exists else "became_current",
        review_after_submit=bool(ctx.module.review_rewrite), notes=notes)


# ---- 검사(check_draft) ---------------------------------------------------------------

_FENCE_HINT = re.compile(r"^\s*```")
_BOUNDARY_LEFT = re.compile(r"<!--\s*/?\s*block")


@dataclass
class ExternalPrepared:
    """바깥 원고를 앱 규칙으로 정리·끼운 결과(메모리 안, 저장 없음)."""
    body: str                           # 정리한 표식 원고
    lead: str | None
    final: gen.Final                    # 경계 주석과 함께 끼운 최종 원고·검사
    cleanup: list[str] = field(default_factory=list)
    invalid_markers: list[str] = field(default_factory=list)
    remaining_markers: list[str] = field(default_factory=list)


def cleanup_notes(module_id: str, values: dict[str, str], text: str) -> list[str]:
    """정리 단계(tidy_draft)가 바꾼 것 요약 — 단계마다 앞뒤를 비교한다."""
    notes: list[str] = []
    t0 = (text or "").strip()
    cleaned = gen.clean_reply(text)
    if _FENCE_HINT.match(t0) and "```" not in cleaned:
        notes.append("코드 울타리(```)를 뗐습니다.")
    if re.search(r"<!--\s*/?\s*block", t0):
        notes.append("원고에 쓴 경계 주석 꼴(<!-- block:… -->)을 지웠습니다 — 블록은 표식으로만 두세요.")
    if gen._BRACKET_CHECK_RE.search(t0):
        notes.append("〔확인 필요: …〕를 [확인 필요: …]로 바꿨습니다.")
    pinned = gen.pin_recipient(module_id, values, cleaned)
    if pinned != cleaned:
        notes.append("수신(머리) 줄을 앱 값으로 고정했습니다." if module_id != "press" else "보도자료 머리 줄을 앱 값으로 고정했습니다.")
    folded = gen.fold_affiliation_markers(module_id, pinned)
    if folded != pinned:
        notes.append("〔소속:n〕 표식을 손질했습니다.")
    if module_id == "plan":
        _, lead = gen.split_approval_lead(folded)
        notes.append("〔기안 전문〕 줄을 떼어 기안 본문에 씁니다." if lead else
                     "〔기안 전문〕 줄이 없어 기안 본문의 전문이 빈칸으로 남습니다.")
    return notes


def invalid_markers(body: str) -> list[str]:
    """이 앱이 모르는 표식(〔이름〕 등)과 정리 뒤에도 남은 가짜 경계 주석."""
    bad: list[str] = []
    for m in MARKER_RE.finditer(body):
        key = m.group(1)
        if key == PAGE_BREAK_KEY or spec_of(key) is not None:
            continue
        if m.group(0) not in bad:
            bad.append(m.group(0))
    if _BOUNDARY_LEFT.search(body):
        bad.append("<!-- block -->")
    return bad


def prepare_external(prep: gen.Prepared, markdown: str) -> ExternalPrepared:
    """정리 → 블록 → finalize(끼우기·경계 주석·빠진 필수 표식 보충·run_check·경계 짝 주의). 디스크에 쓰지 않는다."""
    ctx = prep.ctx
    pp = main_prep(prep)
    body, lead = gen.tidy_draft(ctx.module_id, pp.values, markdown)
    built = gen.part_blocks(ctx, body)
    final = gen.finalize(prep, body, built)
    remaining = list(dict.fromkeys(m.group(0) for m in find_markers(final.markdown)))
    return ExternalPrepared(body=body, lead=lead, final=final, cleanup=cleanup_notes(ctx.module_id, pp.values, markdown),
                            invalid_markers=invalid_markers(body), remaining_markers=remaining)


class CheckResult(BaseModel):
    module_id: str
    part: str
    ok: bool                            # 오류 0 + 모르는 표식 0
    counts: dict[str, int]
    findings: list[Finding]             # 메시지·발췌의 사전 이름은 〔이름〕으로 바꿨다
    remaining_markers: list[str]        # 끼우지 못하고 남은 표식(이 문서에 없는 블록 등)
    missing_markers: list[str]          # 원고에 없어 코드가 보충할 필수 표식
    invalid_markers: list[str]          # 이 앱이 모르는 표식 — submit_draft는 422 invalid_markers
    cleanup: list[str]                  # 정리 단계에서 바뀐 것
    names_in_prose: int                 # 블록 밖 본문에 이름 사전의 이름이 나온 수(품질 주의)
    bytes: int
    brief_token: str                    # 지금 지침 지문(받은 brief_token과 다르면 지침을 다시 받는다)
    review_after_submit: bool


def name_warning(n: int) -> Finding:
    return Finding(level="주의", kind="고정 블록",
                   message=f"이름 사전에 있는 이름이 본문에 {n}번 나옵니다. 이름은 〔내빈:n〕·〔사회자〕 표식으로 두세요"
                           "(표식 자리는 앱 코드가 채웁니다).")


def check(prep: gen.Prepared, markdown: str, names: NameFilter) -> CheckResult:
    size = check_size(markdown)
    ep = prepare_external(prep, markdown)
    _, hits = names.apply(ep.body)
    found = list(ep.final.findings)
    if hits:
        found.append(name_warning(hits))
    for mk in ep.invalid_markers:
        found.append(Finding(level="오류", kind="고정 블록",
                             message=f"{mk}은(는) 이 앱이 모르는 표식입니다. 지침의 allowed_markers에 있는 표식만 쓰세요."))
    found = names.findings(found)
    c = counts(found)
    return CheckResult(module_id=prep.module_id, part=ds.MAIN, ok=c.get("오류", 0) == 0 and not ep.invalid_markers,
                       counts=c, findings=found, remaining_markers=ep.remaining_markers,
                       missing_markers=[marker(k) for k in ep.final.supplemented],
                       invalid_markers=ep.invalid_markers, cleanup=ep.cleanup, names_in_prose=hits, bytes=size,
                       brief_token=brief_token(prep), review_after_submit=bool(prep.ctx.module.review_rewrite))


# ---- 저장(submit_draft) ----------------------------------------------------------------

class DraftRequest(BaseModel):
    markdown: str
    brief_token: str
    note: str = ""


class CheckRequest(BaseModel):
    markdown: str


class DraftAccepted(BaseModel):
    """POST …/drafts 202. 검토·재작성은 작업으로 돌고, 끝난 결과는 GET …/drafts/{job_id}로 본다."""
    job_id: str
    job: JobView
    expected_outcome: Literal["became_current", "kept_as_new_draft"]
    review_after_submit: bool
    bytes: int
    status_path: str
    app_hint: str


class DraftResult(BaseModel):
    generation_id: str
    outcome: Literal["kept_as_new_draft", "became_current"]
    reviewed: bool
    review_failed: bool
    rewrite_rounds: int
    rejected_generation_id: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    findings: list[Finding] = Field(default_factory=list)
    remaining_markers: list[str] = Field(default_factory=list)
    side_effects: list[str] = Field(default_factory=list)
    app_hint: str = APP_HINT


class DraftStatus(BaseModel):
    job: JobView
    done: bool
    result: DraftResult | None = None
    error: str | None = None


def validate_submit(prep: gen.Prepared, body: DraftRequest) -> tuple[int, ExternalPrepared]:
    """작업을 받기 전 검사: 크기(413) → 지침 지문(409 stale_brief) → 모르는 표식(422 invalid_markers)."""
    size = check_size(body.markdown)
    if len(body.note) > NOTE_MAX or "\n" in body.note:
        raise ExternalError(422, "invalid", f"note는 {NOTE_MAX}자 이내 한 줄로 쓰세요.")
    now = brief_token(prep)
    if body.brief_token != now:
        raise ExternalError(409, "stale_brief",
                            "작성 지침을 받은 뒤 행사 사실·선행 문서·양식이 바뀌었습니다. get_writing_brief로 지침을 다시 받고 "
                            "바뀐 사실을 반영해 다시 쓰세요.", brief_token=now)
    if not body.markdown.strip():
        raise ExternalError(422, "invalid", "원고가 비어 있습니다.")
    ep = prepare_external(prep, body.markdown)
    if ep.invalid_markers:
        raise ExternalError(422, "invalid_markers",
                            "이 앱이 모르는 표식이나 경계 주석 꼴이 있습니다: " + ", ".join(ep.invalid_markers)
                            + ". check_draft로 고친 뒤 다시 저장하세요.", markers=ep.invalid_markers)
    return size, ep


def draft_result(event: Event, folder: Path, module_id: str, outcome: gen.Outcome, names: NameFilter) -> DraftResult:
    """작업이 끝난 뒤 결과 요약. 검사 결과는 생성본 기록(generations/<id>.json)에서 읽는다."""
    gid = outcome.generation_id
    snap = ds._read_gen_snapshot(folder, module_id, gid)
    text = ds.read_generation(folder, module_id, gid)
    found = names.findings(snap.findings)
    remaining = list(dict.fromkeys(m.group(0) for m in find_markers(text)))
    became = ds.MAIN in outcome.adopted_parts
    name = registry.get(module_id).name
    effects = [f"{name} 생성본 {gid} 추가"]
    if became:
        effects.append("문서가 처음 생겨 이 초안이 현재본이 됨")
        if outcome.first_created:
            effects.append("일정 업무를 '진행 중'으로 올림")
    else:
        effects.append("현재본은 그대로(앱 문서 화면의 [새 생성본 보기] → [현재본으로 바꾸기]로 확정)")
    if outcome.reviewed:
        effects.append(f"앱 검토 거침(재작성 {outcome.rewrite_rounds}회)" + (" — 검토 응답을 읽지 못함" if outcome.review_failed else ""))
    if outcome.rejected_generation_id:
        effects.append(f"더 나빠진 재작성본은 버리고 기록만 남김({outcome.rejected_generation_id})")
    if "approval_body" in ds.PART_MODULES and module_id in ds.PART_MODULES["approval_body"]:
        effects.append("기안 본문은 코드가 지음")
    return DraftResult(generation_id=gid, outcome="became_current" if became else "kept_as_new_draft",
                       reviewed=outcome.reviewed, review_failed=outcome.review_failed,
                       rewrite_rounds=outcome.rewrite_rounds, rejected_generation_id=outcome.rejected_generation_id,
                       counts=counts(found), findings=found, remaining_markers=remaining, side_effects=effects,
                       app_hint=APP_HINT_CURRENT if became else APP_HINT)


def write_log(folder: Path, record: dict) -> None:
    """행사 폴더 log/mcp.jsonl에 한 줄(시각·도구·gen_id·메모·바이트 수). 본문은 넣지 않는다. 실패해도 작업은 그대로."""
    from app.privacy import log_dir
    try:
        d = log_dir(folder)
        d.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"at": now_kst().isoformat(), **record}, ensure_ascii=False)
        with open(d / LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
    except OSError:
        log.warning("MCP 쓰기 기록을 남기지 못했습니다(%s)", folder, exc_info=True)


def read_log(folder: Path) -> list[dict]:
    from app.privacy import log_dir
    path = log_dir(folder) / LOG_FILE
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


__all__ = [
    "AUTHOR", "MAX_BYTES", "RATE_LIMIT", "ExternalError", "RateLimiter", "NameFilter", "MarkersView", "BriefView",
    "CheckResult", "CheckRequest", "DraftRequest", "DraftAccepted", "DraftResult", "DraftStatus", "open_doc_module",
    "main_part", "prepare", "brief", "brief_token", "check", "prepare_external", "validate_submit", "draft_result",
    "doc_markers_view", "generation_markers_view", "write_log", "read_log", "fold",
]
