"""이전 행사 폴더 — AI 없이 읽기(docs/event-import-design.md 2-4).

intake가 허용 목록(event.json·schedule.json·outputs/<모듈>/inputs.json·document.md)만 넘긴다. 여기서는
- event.json: migrate → Event 검사. 날짜·시각을 뺀 칸은 values(method prior, high). 시작·종료는 **시각만**.
  날짜는 decisions(prior_date). program·budget은 그대로 표로. 문서 서식 묶음은 이 PC에 있을 때만.
- schedule.json: tasks[*].memo와 manual_date → offset_days(옛 직접 날짜 − 옛 행사일). 절대 날짜는 쓰지 않는다.
  status·done_on·removed는 버린다.
- inputs.json: 모듈별 허용 키만 남긴다(날짜·결재번호·사람을 가리키는 값은 뺀다).
- document.md: 참고 자료 후보(AI에는 보내지 않는다).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from app.contracts import (ImportBudgetRow, ImportBudgetSource, ImportDecision, ImportProgramRow, ImportValue,
                           PriorEventExtras, PriorScheduleMemo)
from app.events.schema import Event, format_date_ko

# 모듈 → 남기는 키. 값이 dict 목록인 키는 (키, 남기는 하위 키들)
INPUT_KEYS: dict[str, tuple] = {
    "plan": ("attachments", "extra_sections", "awards", "main_content"),
    "budget_table": ("funding_detail",),
    "coop_letter": ("recipients", ("requests", ("department", "request", "reply_method")), "reply_method",
                    "attachments"),
    "venue": ("facility", "applicant_role", "external_org_user", "setup_from", "teardown_to",
              ("equipment", ("department", "request", "reply_method"))),
    "scenario": ("national_ceremony",),
    "press": ("mode",),
    "notice": ("arrive_by", "parking_note", "requests", "links", "address"),
}
DOC_GUESS_OF_MODULE = {"plan": "plan", "budget_table": "budget", "coop_letter": "coop_letter", "venue": "venue",
                       "scenario": "scenario", "press": "press", "notice": "notice", "report": "report"}
_INPUTS_RE = re.compile(r"^outputs/([a-z_]+)/inputs\.json$")
_DOC_RE = re.compile(r"^outputs/([a-z_]+)/document\.md$")


class PriorError(ValueError):
    """event.json을 읽지 못했다(화면 문구)."""


@dataclass
class PriorRead:
    values: list[ImportValue] = field(default_factory=list)
    program: list[ImportProgramRow] = field(default_factory=list)
    budget: list[ImportBudgetRow] = field(default_factory=list)
    budget_source: ImportBudgetSource | None = None
    decisions: list[ImportDecision] = field(default_factory=list)
    extras: PriorEventExtras | None = None
    inputs: dict[str, dict] = field(default_factory=dict)          # 모듈 → 허용 키만 남긴 inputs
    documents: list[tuple[str, str, str]] = field(default_factory=list)   # (모듈, 이름, 원고)
    warnings: list[str] = field(default_factory=list)


def filter_inputs(module_id: str, raw: object) -> dict | None:
    keys = INPUT_KEYS.get(module_id)
    if not keys or not isinstance(raw, dict):
        return None
    out: dict = {}
    for k in keys:
        if isinstance(k, tuple):
            name, sub = k
            items = raw.get(name)
            if isinstance(items, list):
                out[name] = [{s: it[s] for s in sub if s in it} for it in items if isinstance(it, dict)]
        elif k in raw:
            out[k] = raw[k]
    return out or None


def _module_name(module_id: str) -> str:
    from app.modules import registry
    m = registry.get(module_id)
    return m.name if m is not None else module_id


def _task_labels() -> dict[str, str]:
    from app.schedule.template import all_tasks
    return {t.key: t.title for t in all_tasks()}


def _bundle_exists(config_dir: Path | None, bundle_id: str) -> bool:
    if config_dir is None:
        return False
    from app.bundles.store import BundleError, BundleStore
    try:
        BundleStore(config_dir).get(bundle_id)
        return True
    except (BundleError, OSError, ValueError):
        return False


def read(files: dict[str, bytes], event_sid: str, *, config_dir: Path | None = None) -> PriorRead:
    from app.events.store import migrate
    out = PriorRead()
    try:
        raw = json.loads(files["event.json"].decode("utf-8"))
        ev = Event.model_validate(migrate(raw))
    except (KeyError, ValueError, UnicodeDecodeError, ValidationError) as e:
        raise PriorError("지난 행사 정보(event.json)를 읽지 못했습니다 — 이 앱에서 만든 행사 폴더인지 확인해 주세요") from e
    old_date = ev.starts_at.date()
    old_text = format_date_ko(old_date)

    def val(fld: str, v) -> None:
        if v in (None, "", []):
            return
        out.values.append(ImportValue(field=fld, value=v, source_id=event_sid, evidence="지난 행사 정보",
                                      confidence="high", method="prior"))

    val("title", ev.title)
    val("kind", ev.kind)
    val("purpose", ev.purpose)
    val("summary", ev.summary)
    val("start_time", ev.starts_at.strftime("%H:%M"))
    if ev.ends_at is not None:
        val("end_time", ev.ends_at.strftime("%H:%M"))
    val("venue.name", ev.venue.name)
    val("venue.kind", ev.venue.kind)
    val("venue.map_url", ev.venue.map_url)
    val("audience.description", ev.audience.description)
    if ev.audience.capacity is not None:
        val("audience.capacity", ev.audience.capacity)
    if ev.audience.external:
        val("audience.external", True)
    val("organizer.department", ev.organizer.department)
    val("organizer.co_hosts", list(ev.organizer.co_hosts))
    val("notes", ev.notes)
    val("modules", list(ev.modules))
    bundle_note = ""
    if ev.template_bundle:
        if _bundle_exists(config_dir, ev.template_bundle):
            val("template_bundle", ev.template_bundle)
        else:
            bundle_note = "지난 행사의 문서 서식이 이 PC에 없어 기본 서식으로 합니다"
            out.warnings.append(bundle_note)
    out.decisions.append(ImportDecision(
        key="date", label="날짜", reason="prior_date",
        message=f"지난 행사 날짜({old_text})는 가져오지 않았습니다. 새 날짜를 고르세요."))
    for p in ev.program:
        out.program.append(ImportProgramRow(
            start=p.start or "", end=p.end or "", title=p.title, owner=p.owner, section=p.section, note=p.note,
            affiliation=p.affiliation, topic=p.topic, source_id=event_sid, confidence="high", method="prior"))
    for b in ev.budget.items:
        out.budget.append(ImportBudgetRow(
            category=b.category, name=b.name, unit_price=b.unit_price, quantity=b.quantity, unit=b.unit,
            basis=b.basis, note=b.note, source_id=event_sid, confidence="high", method="prior"))
    if ev.budget.source:
        out.budget_source = ImportBudgetSource(value=ev.budget.source, source_id=event_sid, confidence="high",
                                               method="prior")

    memos: list[PriorScheduleMemo] = []
    if "schedule.json" in files:
        memos = _schedule_memos(files["schedule.json"], old_date)
    for path in sorted(files):
        m = _INPUTS_RE.match(path)
        if m:
            try:
                filtered = filter_inputs(m.group(1), json.loads(files[path].decode("utf-8")))
            except (ValueError, UnicodeDecodeError):
                filtered = None
            if filtered:
                out.inputs[m.group(1)] = filtered
            continue
        m = _DOC_RE.match(path)
        if m:
            text = files[path].decode("utf-8", errors="replace").strip()
            if text:
                out.documents.append((m.group(1), f"지난 행사 {_module_name(m.group(1))} 원고", text))
    out.extras = PriorEventExtras(title=ev.title, old_date_text=old_text, schedule_memos=memos,
                                  inputs_modules=sorted(out.inputs), bundle_note=bundle_note)
    return out


def _schedule_memos(data: bytes, old_date: date) -> list[PriorScheduleMemo]:
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    tasks = raw.get("tasks") if isinstance(raw, dict) else None
    if not isinstance(tasks, dict):
        return []
    labels = _task_labels()
    out: list[PriorScheduleMemo] = []
    for key in sorted(tasks):
        st = tasks[key]
        if key not in labels or not isinstance(st, dict):
            continue      # 이 행사에만 더한 업무·모르는 업무는 버린다
        memo = st.get("memo") if isinstance(st.get("memo"), str) else ""
        offset = None
        md = st.get("manual_date")
        if isinstance(md, str):
            try:
                offset = (date.fromisoformat(md) - old_date).days
            except ValueError:
                offset = None
        if memo.strip() or offset is not None:
            out.append(PriorScheduleMemo(task_key=key, task_label=labels[key], memo=memo.strip()[:500],
                                         offset_days=offset))
    return out
