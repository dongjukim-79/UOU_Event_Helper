"""MCP 서버 — 도구 6개·prompts·resources·instructions(docs/mcp-design.md 3·4장).

도구 결과는 모두 JSON 문자열이다: 성공 `{ok:true, data, notes[], app_hint}`, 실패 `{ok:false, error:{code, message, ...}}`.
사람이나 학외인이 쓴 자유 글은 envelope.wrap으로 감싸 따로 낸다(6-1). 판정은 하지 않고 앱이 낸 값을 옮긴다.

수준(UOU_EVENT_HELPER_MCP_LEVEL):
- read(기본): find_event·event_overview·read_doc + weekly_checkup prompt
- draft: + get_writing_brief·check_draft·submit_draft + write_doc·write_plan prompt
앱 쪽 수준(설정 화면 'Claude 데스크톱 연결 (MCP)' 칸의 허용 범위 read·brief·write)이 실제 허용을 정한다. 다리 수준은 목록을 줄이는 이중 장치다.
"""
from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import time
from datetime import date, timedelta
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp_bridge import envelope, texts
from mcp_bridge.client import AppClient, BridgeError, seg

log = logging.getLogger(__name__)

LEVELS = ("read", "draft")
DEFAULT_LEVEL = "read"
WRITE_MODULES = ("plan", "coop_letter")          # 1차 쓰기 대상(앱 EXTERNAL_MODULES와 같은 이중 장치)
MAX_BYTES = 200 * 1024
NOTE_MAX = 200
DONE = ("완료", "건너뜀")
MAX_EVENTS = 20
# read_doc(job_id)이 작업 끝을 기다리는 최대 시간(초). 검토·재작성은 보통 10~60초라, 모델이 곧바로 여러 번
# 다시 묻다 "아직 진행 중"으로 끝내지 않게 다리에서 잠깐 기다린다. 데스크톱 도구 시간 제한보다 짧게 둔다
JOB_WAIT_S = 40.0
JOB_POLL_S = 2.0
REMEDY_BUTTONS = {"refill": "표 다시 채우기", "regenerate": "다시 만들기", "reexport": "다시 내보내기",
                  "reprint": "다시 출력", "republish": "다시 올리기"}
READ_TOOLS = ("find_event", "event_overview", "read_doc")
DRAFT_TOOLS = ("get_writing_brief", "check_draft", "submit_draft")


# ---- 결과 꼴 ------------------------------------------------------------------------------

def ok(data: Any, notes: list[str] | None = None, app_hint: str | None = None) -> str:
    out: dict[str, Any] = {"ok": True, "data": data, "notes": notes or []}
    if app_hint:
        out["app_hint"] = app_hint
    return json.dumps(out, ensure_ascii=False, default=str)


def fail(err: BridgeError) -> str:
    return json.dumps({"ok": False, "error": err.as_dict()}, ensure_ascii=False, default=str)


def guarded(fn):
    """도구 몸통의 BridgeError·예상 못 한 오류를 실패 결과로 바꾼다(예외 글에는 토큰이 없다)."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except BridgeError as e:
            return fail(e)
        except Exception as e:                       # pragma: no cover — 방어
            log.exception("도구 %s 실패", fn.__name__)
            return fail(BridgeError("internal", f"커넥터 내부 오류입니다({type(e).__name__})."))
    return wrapper


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s)).lower()


def _event_row(e: dict) -> dict:
    return {"event_id": e.get("id"), "title": e.get("title"), "kind": e.get("kind"),
            "starts_at": e.get("starts_at"), "d_day": e.get("d_day"), "next_task": e.get("next_task")}


def _findings(items: list[dict] | None, source: str) -> list[dict]:
    """검사 결과 — level·kind·line은 기계값, 메시지·발췌는 문서 글이 섞이므로 봉투에 넣는다."""
    out = []
    for f in items or []:
        text = str(f.get("message", ""))
        if f.get("excerpt"):
            text += "\n발췌: " + str(f["excerpt"])
        out.append({"level": f.get("level"), "kind": f.get("kind"), "line": f.get("line"),
                    "detail": envelope.wrap(text, source)})
    return out


def _job(j: dict | None) -> dict | None:
    if not j:
        return None
    return {k: j.get(k) for k in ("id", "state", "step", "error", "generation_id", "provider_id",
                                  "started_at", "finished_at")}


def _check_size(markdown: str) -> int:
    if not isinstance(markdown, str) or not markdown.strip():
        raise BridgeError("invalid", "원고(markdown)가 비어 있습니다.")
    size = len(markdown.encode("utf-8"))
    if size > MAX_BYTES:
        raise BridgeError("too_large", f"원고가 너무 큽니다({size:,}바이트, 상한 {MAX_BYTES:,}바이트).",
                          bytes=size, limit=MAX_BYTES)
    return size


# ---- 도구 몸통 ------------------------------------------------------------------------------

class Tools:
    def __init__(self, client: AppClient, draft: bool):
        self.c = client
        self.draft = draft

    # -- 찾기 --
    async def _events(self) -> tuple[list[dict], int]:
        data = await self.c.get("/api/events")
        return list(data.get("events") or []), len(data.get("skipped") or [])

    async def modules(self) -> list[dict]:
        return list(await self.c.get("/api/modules"))

    async def resolve_event(self, event: str) -> dict:
        q = (event or "").strip()
        if not q:
            raise BridgeError("invalid", "행사를 알려 주세요(id `e_…` 또는 이름 일부).")
        rows, _ = await self._events()
        for e in rows:
            if e.get("id") == q:
                return e
        nq = _norm(q)
        exact = [e for e in rows if _norm(e.get("title", "")) == nq]
        if len(exact) == 1:
            return exact[0]
        hits = [e for e in rows if nq in _norm(e.get("title", ""))]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise BridgeError("not_found", f"'{q[:40]}'에 맞는 행사가 없습니다. find_event로 목록을 보세요.")
        raise BridgeError("ambiguous_event", "맞는 행사가 여럿입니다. 사용자에게 어느 행사인지 물어 event_id로 다시 부르세요.",
                          candidates=[_event_row(e) for e in hits[:MAX_EVENTS]])

    @staticmethod
    def resolve_module(mods: list[dict], module: str, *, doc: bool = True, write: bool = False) -> dict:
        q = (module or "").strip()
        if not q:
            raise BridgeError("invalid", "문서(모듈)를 알려 주세요(예: plan, coop_letter).")
        pool = [m for m in mods if m.get("doc_kind")] if doc else list(mods)
        hit = next((m for m in pool if m.get("id") == q), None)
        if hit is None:
            nq = _norm(q).replace("(안)", "")
            exact = [m for m in pool if _norm(m.get("name", "")).replace("(안)", "") == nq]
            subs = exact or [m for m in pool if nq and nq in _norm(m.get("name", ""))]
            if len(subs) == 1:
                hit = subs[0]
            elif len(subs) > 1:
                raise BridgeError("ambiguous_module", "맞는 문서가 여럿입니다. 모듈 id로 다시 부르세요.",
                                  candidates=[{"id": m["id"], "name": m["name"]} for m in subs])
        if hit is None:
            options = [{"id": m["id"], "name": m["name"]} for m in pool if m.get("implemented")]
            raise BridgeError("not_found", f"'{q[:40]}' 문서를 찾지 못했습니다.", options=options)
        if not hit.get("implemented"):
            raise BridgeError("module_not_open", f"'{hit.get('name')}' 기능이 아직 열리지 않았습니다.")
        if write and hit["id"] not in WRITE_MODULES:
            names = "·".join(m["name"] for m in mods if m.get("id") in WRITE_MODULES)
            raise BridgeError("module_not_open", f"커넥터로 초안을 쓸 수 있는 문서는 지금 {names}뿐입니다. "
                                                 f"'{hit.get('name')}'은(는) 앱 [만들기]를 쓰세요.",
                              writable_modules=list(WRITE_MODULES))
        return hit

    def writable(self, mods: list[dict]) -> list[dict]:
        if not self.draft:
            return []
        return [{"id": m["id"], "name": m["name"]} for m in mods
                if m.get("id") in WRITE_MODULES and m.get("implemented") and m.get("doc_kind")]

    # -- 1 find_event --
    async def find_event(self, query: str | None = None, include_past: bool = False) -> str:
        rows, skipped = await self._events()
        if query and query.strip():
            nq = _norm(query)
            rows = [e for e in rows if e.get("id") == query.strip() or nq in _norm(e.get("title", ""))]
        if not include_past:
            rows = [e for e in rows if isinstance(e.get("d_day"), int) and e["d_day"] >= 0]
        rows.sort(key=lambda e: str(e.get("starts_at", "")))
        mods = await self.modules()
        open_modules = [{"id": m["id"], "name": m["name"], "status": "미리 써 보기" if m.get("preview") else "공개",
                         "doc": bool(m.get("doc_kind")),
                         "writable": self.draft and m["id"] in WRITE_MODULES and bool(m.get("doc_kind"))}
                        for m in mods if m.get("implemented")]
        notes = []
        if len(rows) > MAX_EVENTS:
            notes.append(f"행사가 {len(rows)}건이라 앞 {MAX_EVENTS}건만 보였습니다. query로 좁히세요.")
        if skipped:
            notes.append(f"이 앱이 읽지 못한 행사 폴더가 {skipped}개 있습니다(앱 화면에서 확인).")
        if not rows:
            notes.append("맞는 행사가 없습니다." + ("" if include_past else " 지난 행사는 include_past=true로 찾습니다."))
        return ok({"events": [_event_row(e) for e in rows[:MAX_EVENTS]], "total": len(rows),
                   "open_modules": open_modules}, notes)

    # -- 2 event_overview --
    async def event_overview(self, event: str, module: str | None = None) -> str:
        e = await self.resolve_event(event)
        eid = seg(e["id"])
        detail = await self.c.get(f"/api/events/{eid}")
        sched = await self.c.get(f"/api/events/{eid}/schedule")
        arts = await self.c.get(f"/api/events/{eid}/artifacts")
        mods = await self.modules()
        only = self.resolve_module(mods, module, doc=False)["id"] if module else None
        ev = detail.get("event") or {}
        facts = self._facts(ev, detail.get("derived") or {})
        schedule = self._schedule(sched)
        artifacts = [self._artifact(a) for a in arts if only is None or a.get("module_id") == only]
        notes = []
        if only and not artifacts:
            notes.append("이 문서는 아직 만든 적이 없습니다.")
        return ok({"event_id": ev.get("id"), "facts": facts, "schedule": schedule, "artifacts": artifacts,
                   "writable_modules": self.writable(mods)}, notes)

    @staticmethod
    def _facts(ev: dict, derived: dict) -> dict:
        budget = ev.get("budget") or {}
        items = [{k: i.get(k) for k in ("name", "category", "unit_price", "quantity", "unit")}
                 | {"amount": (i.get("unit_price") or 0) * (i.get("quantity") or 0)}
                 for i in budget.get("items") or []]
        audience = ev.get("audience") or {}
        venue = ev.get("venue") or {}
        organizer = ev.get("organizer") or {}
        program_lines = []
        for p in ev.get("program") or []:
            span = p.get("start") or ""
            if p.get("end"):
                span += f"~{p['end']}"
            cols = [c for c in (p.get("section"), span, p.get("title"), p.get("owner"), p.get("affiliation"),
                                p.get("topic"), p.get("note")) if c]
            program_lines.append(" | ".join(cols))
        texts_ = {
            "purpose": envelope.maybe(ev.get("purpose"), "event.purpose"),
            "summary": envelope.maybe(ev.get("summary"), "event.summary"),
            "notes": envelope.maybe(ev.get("notes"), "event.notes"),
            "audience": envelope.maybe(audience.get("description"), "event.audience.description"),
            "program": envelope.maybe("\n".join(program_lines), "event.program"),
        }
        return {
            "event_id": ev.get("id"), "title": ev.get("title"), "kind": ev.get("kind"),
            "starts_at": ev.get("starts_at"), "ends_at": ev.get("ends_at"), "revision": ev.get("revision"),
            "venue": {"name": venue.get("name"), "kind": venue.get("kind")},
            "audience": {"capacity": audience.get("capacity"), "external": audience.get("external")},
            "organizer": {"department": organizer.get("department"), "co_hosts": organizer.get("co_hosts") or []},
            "budget": {"source": budget.get("source"), "items": items, "total": derived.get("budget_total")},
            "template_bundle": ev.get("template_bundle"), "modules": ev.get("modules") or [],
            "derived": derived,
            "texts": {k: v for k, v in texts_.items() if v is not None},
        }

    @staticmethod
    def _schedule(s: dict) -> dict:
        try:
            today = date.fromisoformat(str(s.get("today")))
        except ValueError:
            today = None
        week_end = today + timedelta(days=6) if today else None

        def row(t: dict) -> dict:
            out = {k: t.get(k) for k in ("key", "due", "status", "module", "module_name", "human_only", "blocked_by",
                                         "progress")}
            out["title"] = envelope.wrap(t.get("title"), "schedule.custom_title") if t.get("custom") else t.get("title")
            if t.get("memo"):
                out["memo"] = envelope.wrap(t["memo"], "schedule.memo")
            return out

        open_tasks = [t for t in s.get("tasks") or [] if t.get("status") not in DONE]
        overdue = [row(t) for t in open_tasks if t.get("overdue")]
        this_week = []
        later = 0
        for t in open_tasks:
            if t.get("overdue"):
                continue
            try:
                due = date.fromisoformat(str(t.get("due")))
            except ValueError:
                continue
            if week_end is not None and due <= week_end:
                this_week.append(row(t))
            else:
                later += 1
        done = sum(1 for t in s.get("tasks") or [] if t.get("status") in DONE)
        return {"today": s.get("today"), "d_day": s.get("d_day"), "this_week": this_week, "overdue": overdue,
                "later_count": later, "done_count": done}

    @staticmethod
    def _artifact(a: dict) -> dict:
        ch = a.get("changes") or {}
        items = [{"kind": i.get("kind"), "remedy": i.get("remedy"),
                  "button": REMEDY_BUTTONS.get(i.get("remedy") or "", None),
                  "text": envelope.wrap(i.get("text"), "artifact.changes")} for i in ch.get("items") or []]
        out = {"module_id": a.get("module_id"), "module_name": a.get("module_name"), "created_at": a.get("created_at"),
               "user_edited": a.get("user_edited", False), "has_newer_generation": a.get("has_newer_generation", False),
               "finding_counts": a.get("finding_counts") or {},
               "changes": {"items": items,
                           "buttons": [REMEDY_BUTTONS.get(r, r) for r in ch.get("remedies") or []]}}
        if ch.get("note"):
            out["changes"]["note"] = envelope.wrap(ch["note"], "artifact.changes.note")
        return out

    # -- 3 read_doc --
    async def read_doc(self, event: str, module: str, part: str | None = None, generation_id: str | None = None,
                       job_id: str | None = None) -> str:
        e = await self.resolve_event(event)
        m = self.resolve_module(await self.modules(), module)
        eid, mid = seg(e["id"]), seg(m["id"])
        params = {"view": "markers"}
        if part:
            params["part"] = part
        draft_job = None
        if job_id:
            path = f"/api/events/{eid}/docs/{mid}/drafts/{seg(job_id)}"
            deadline = time.monotonic() + JOB_WAIT_S
            st = await self.c.get(path)
            while not st.get("done") and time.monotonic() < deadline:
                await asyncio.sleep(JOB_POLL_S)
                st = await self.c.get(path)
            draft_job = self._draft_status(st)
        if generation_id:
            v = await self.c.get(f"/api/events/{eid}/docs/{mid}/generations/{seg(generation_id)}", params)
        else:
            v = await self.c.get(f"/api/events/{eid}/docs/{mid}", params)
        data = {
            "event_id": e["id"], "module_id": v.get("module_id"), "module_name": m.get("name"), "part": v.get("part"),
            "generation_id": v.get("generation_id"), "exists": v.get("exists"),
            "markdown": envelope.wrap(v.get("markdown", ""), f"doc.{m['id']}"),
            "sha256": v.get("sha256"), "user_edited": v.get("user_edited"),
            "has_newer_generation": v.get("has_newer_generation"), "latest_generation": v.get("latest_generation"),
            "finding_counts": v.get("finding_counts") or {},
            "findings": _findings(v.get("findings"), f"doc.{m['id']}.findings"),
            "names_replaced": v.get("names_replaced", 0),
            "generations": [{k: g.get(k) for k in ("id", "kind", "created_at", "author", "review_failed",
                                                   "rewrite_rounds", "discarded_rewrite")}
                            | ({"note": envelope.wrap(g["note"], "generation.note")} if g.get("note") else {})
                            for g in v.get("generations") or []],
            "missing_requires": v.get("missing_requires") or [],
            "running_job": _job(v.get("running_job")),
        }
        if draft_job is not None:
            data["draft_job"] = draft_job
        notes = []
        if not v.get("exists"):
            notes.append("이 문서는 아직 없습니다." + (" get_writing_brief로 초안을 시작할 수 있습니다."
                                                if self.draft and m["id"] in WRITE_MODULES else ""))
        if v.get("names_replaced"):
            notes.append("〔이름〕은 이름 사전의 이름이 있던 자리입니다. 새 원고에 옮기지 말고 지침의 표식을 쓰세요.")
        if v.get("has_newer_generation"):
            notes.append("현재본보다 새 생성본이 있습니다. 확정은 사람이 합니다: " + texts.ADOPT_HOW + ".")
        if draft_job is not None and not draft_job["done"]:
            notes.append(f"앱이 아직 검토·재작성 중입니다({int(JOB_WAIT_S)}초 기다렸음). 같은 job_id로 한 번 더 확인하고, "
                         "그래도 끝나지 않았으면 앱 화면에서 결과를 보라고 안내하세요.")
        hint = (draft_job or {}).get("result", {}) or {}
        return ok(data, notes, hint.get("app_hint"))

    @staticmethod
    def _draft_status(st: dict) -> dict:
        r = st.get("result")
        out = {"job": _job(st.get("job")), "done": bool(st.get("done")), "error": st.get("error"), "result": None}
        if r:
            out["result"] = {
                **{k: r.get(k) for k in ("generation_id", "outcome", "reviewed", "review_failed", "rewrite_rounds",
                                         "rejected_generation_id", "remaining_markers", "side_effects", "app_hint")},
                "counts": r.get("counts") or {},
                "findings": _findings(r.get("findings"), "draft.findings"),
            }
        return out

    # -- 4 get_writing_brief --
    async def get_writing_brief(self, event: str, module: str) -> str:
        e = await self.resolve_event(event)
        m = self.resolve_module(await self.modules(), module, write=True)
        b = await self.c.get(f"/api/events/{seg(e['id'])}/docs/{seg(m['id'])}/brief")
        brief = b.get("brief") or {}
        data = {
            "event_id": e["id"], "module_id": b.get("module_id"), "module_name": b.get("module_name"),
            "part": b.get("part"),
            "brief": {"system": envelope.wrap(brief.get("system", ""), "brief.system", brief=True),
                      "user": envelope.wrap(brief.get("user", ""), "brief.user", brief=True)},
            "brief_token": b.get("brief_token"),
            "required_markers": b.get("required_markers") or [], "allowed_markers": b.get("allowed_markers") or [],
            "current": b.get("current") or {}, "on_submit": b.get("on_submit"),
            "review_after_submit": b.get("review_after_submit"),
        }
        notes = list(b.get("notes") or [])
        notes.append("지침의 골격·표식 규칙대로 표식 원고를 쓰고 check_draft로 검사하세요. submit_draft에는 brief_token을 그대로 넘깁니다.")
        if b.get("on_submit") == "kept_as_new_draft":
            notes.append("이 문서에는 현재본이 있어 저장하면 '새 초안'으로만 남습니다(확정은 사람이: " + texts.ADOPT_HOW + ").")
        else:
            notes.append("이 문서는 아직 없어 저장하면 이 초안이 바로 현재본이 됩니다.")
        return ok(data, notes)

    # -- 5 check_draft --
    async def check_draft(self, event: str, module: str, markdown: str, brief_token: str | None = None) -> str:
        _check_size(markdown)
        e = await self.resolve_event(event)
        m = self.resolve_module(await self.modules(), module, write=True)
        r = await self.c.post(f"/api/events/{seg(e['id'])}/docs/{seg(m['id'])}/check", {"markdown": markdown})
        data = {
            "event_id": e["id"], "module_id": r.get("module_id"), "ok": r.get("ok"), "counts": r.get("counts") or {},
            "findings": _findings(r.get("findings"), "check.findings"),
            **{k: r.get(k) or [] for k in ("remaining_markers", "missing_markers", "invalid_markers", "cleanup")},
            "names_in_prose": r.get("names_in_prose", 0), "bytes": r.get("bytes"),
            "brief_token": r.get("brief_token"), "review_after_submit": r.get("review_after_submit"),
        }
        notes = []
        stale = bool(brief_token) and brief_token != r.get("brief_token")
        data["brief_changed"] = stale
        if stale:
            notes.append("지침을 받은 뒤 행사 사실이 바뀌었습니다. get_writing_brief를 다시 불러 반영하세요"
                         "(이대로 저장하면 stale_brief).")
        if r.get("invalid_markers"):
            notes.append("앱이 모르는 표식이 있습니다. 지우거나 allowed_markers의 표식으로 바꾸세요(저장 거절 사유).")
        if r.get("missing_markers"):
            notes.append("빠진 필수 표식은 저장할 때 코드가 보충하지만, 알맞은 자리에 직접 두는 편이 좋습니다.")
        if r.get("ok") and not stale:
            notes.append("검사 통과. 저장 요약을 보이고 사용자의 승인을 받은 뒤 submit_draft를 부르세요.")
        return ok(data, notes)

    # -- 6 submit_draft --
    async def submit_draft(self, event: str, module: str, markdown: str, brief_token: str, note: str = "") -> str:
        size = _check_size(markdown)
        if not brief_token or not str(brief_token).strip():
            raise BridgeError("invalid", "brief_token이 없습니다. get_writing_brief로 받은 값을 그대로 넘기세요.")
        note = (note or "").strip()
        if "\n" in note or "\r" in note or len(note) > NOTE_MAX:
            raise BridgeError("invalid", f"note는 줄바꿈 없는 한 줄, {NOTE_MAX}자 이내여야 합니다.")
        e = await self.resolve_event(event)
        m = self.resolve_module(await self.modules(), module, write=True)
        eid, mid = seg(e["id"]), seg(m["id"])
        acc = await self.c.post(f"/api/events/{eid}/docs/{mid}/drafts",
                                {"markdown": markdown, "brief_token": brief_token, "note": note})
        job = _job(acc.get("job"))
        data = {
            "event_id": e["id"], "module_id": m["id"], "module_name": m.get("name"),
            "job_id": acc.get("job_id"), "job": job, "expected_outcome": acc.get("expected_outcome"),
            "review_after_submit": acc.get("review_after_submit"), "bytes": acc.get("bytes", size),
            "check_with": {"tool": "read_doc", "args": {"event": e["id"], "module": m["id"],
                                                        "job_id": acc.get("job_id")}},
        }
        notes = ["초안을 앱에 넘겼습니다. 앱이 검토·재작성을 돌린 뒤 생성본으로 남깁니다(수 분 걸릴 수 있음)."
                 if acc.get("review_after_submit") else "초안을 앱에 넘겼습니다. 곧 생성본으로 남습니다.",
                 "결과는 read_doc(event, module, job_id)로 확인하세요."]
        if acc.get("expected_outcome") == "kept_as_new_draft":
            notes.append("현재본은 그대로입니다. 확정은 사람이 합니다: " + texts.ADOPT_HOW + ".")
        else:
            notes.append("문서가 처음 생겨 이 초안이 현재본이 됩니다.")
        return ok(data, notes, acc.get("app_hint"))


# ---- 서버 조립 ------------------------------------------------------------------------------

EventArg = Annotated[str, Field(description="행사 id(e_…) 또는 행사 이름 일부. 후보가 여럿이면 ambiguous_event로 후보를 돌려준다.")]
ModuleArg = Annotated[str, Field(description="문서 모듈 id 또는 이름. 초안 작성은 plan(계획서(안))·coop_letter(협조 공문)만.")]
MarkdownArg = Annotated[str, Field(description="표식 원고(마크다운). 표·이름·연락처는 값 대신 표식(〔표:예산〕·〔내빈:1〕 등)으로 둔다. 200KB 이내.")]

_RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def parse_level(value: str | None) -> str:
    v = (value or "").strip().lower()
    return v if v in LEVELS else DEFAULT_LEVEL


def build_server(level: str = DEFAULT_LEVEL, client: AppClient | None = None) -> FastMCP:
    level = parse_level(level)
    draft = level == "draft"
    tools = Tools(client or AppClient(), draft)
    mcp = FastMCP(texts.SERVER_NAME, instructions=texts.instructions(draft), log_level="WARNING")

    @guarded
    async def find_event(
        query: Annotated[str | None, Field(description="행사 이름 일부 또는 id. 비우면 전체.")] = None,
        include_past: Annotated[bool, Field(description="지난 행사도 넣을지(기본 false).")] = False,
    ) -> str:
        return await tools.find_event(query, include_past)

    @guarded
    async def event_overview(
        event: EventArg,
        module: Annotated[str | None, Field(description="이 모듈의 산출물만 볼 때(선택).")] = None,
    ) -> str:
        return await tools.event_overview(event, module)

    @guarded
    async def read_doc(
        event: EventArg, module: ModuleArg,
        part: Annotated[str | None, Field(description="문서 part(기본 main. 계획서 기안 본문은 approval_body).")] = None,
        generation_id: Annotated[str | None, Field(description="생성본 id(g_…). 주면 현재본 대신 그 생성본을 읽는다.")] = None,
        job_id: Annotated[str | None, Field(description="submit_draft가 돌려준 job_id. 주면 작업이 끝날 때까지 최대 40초 기다려 검토·재작성 결과도 함께 낸다.")] = None,
    ) -> str:
        return await tools.read_doc(event, module, part, generation_id, job_id)

    @guarded
    async def get_writing_brief(event: EventArg, module: ModuleArg) -> str:
        return await tools.get_writing_brief(event, module)

    @guarded
    async def check_draft(
        event: EventArg, module: ModuleArg, markdown: MarkdownArg,
        brief_token: Annotated[str | None, Field(description="get_writing_brief의 brief_token(주면 지침이 바뀌었는지도 알려 준다).")] = None,
    ) -> str:
        return await tools.check_draft(event, module, markdown, brief_token)

    @guarded
    async def submit_draft(
        event: EventArg, module: ModuleArg, markdown: MarkdownArg,
        brief_token: Annotated[str, Field(description="get_writing_brief가 준 brief_token 그대로(필수).")],
        note: Annotated[str, Field(description="생성 기록에 남길 한 줄 메모(선택, 200자 이내).")] = "",
    ) -> str:
        return await tools.submit_draft(event, module, markdown, brief_token, note)

    mcp.add_tool(find_event, name="find_event", title="행사 찾기", annotations=_RO, structured_output=False,
                 description=(
                     "행사도우미의 행사를 찾는다. 다가오는 행사(지난 행사는 include_past) 최대 20건과 열린 모듈 목록을 낸다. "
                     "사용자가 행사를 말하면 가장 먼저 부른다. 읽기 전용."))
    mcp.add_tool(event_overview, name="event_overview", title="행사 개요", annotations=_RO, structured_output=False,
                 description=(
                     "한 행사의 사실(기본정보·계산값), 이번 주 할 일·밀린 일, 산출물별 상태(직접 고침·새 초안 있음·오류/주의), "
                     "바뀜과 앱에서 눌러야 할 버튼 이름을 낸다. '이번 주 뭐 해야 해?'에 쓴다. 읽기 전용."))
    mcp.add_tool(read_doc, name="read_doc", title="문서 읽기", annotations=_RO, structured_output=False,
                 description=(
                     "문서 현재본(또는 generation_id의 생성본)을 표식 원고 꼴로 읽는다. 표·이름은 표식으로 접혀 나오고 "
                     "이름 사전의 이름은 〔이름〕으로 바뀐다. submit_draft 뒤에는 job_id를 주어 검토·재작성 결과를 확인한다. "
                     "읽기 전용."))
    if draft:
        mcp.add_tool(get_writing_brief, name="get_writing_brief", title="작성 지침 받기", annotations=_RO,
                     structured_output=False, description=(
                         "초안 쓰기 1단계. 앱이 자기 AI에 보내는 것과 같은 작성 지침(골격·표식 규칙·행사 사실), brief_token, "
                         "필수·허용 표식, 지금 저장하면 현재본이 되는지를 낸다. 계획서(plan)·협조 공문(coop_letter)만. 읽기 전용."))
        mcp.add_tool(check_draft, name="check_draft", title="초안 검사(저장 없음)", annotations=_RO,
                     structured_output=False, description=(
                         "초안 쓰기 2단계. 표식 원고를 저장 없이 앱 검사에 돌린다(디스크에 아무것도 쓰지 않음). 오류·주의, "
                         "모르는 표식, 빠진 필수 표식, 정리 단계에서 바뀐 것을 낸다. 오류가 0이 될 때까지 고쳐 다시 부른다(최대 3회)."))
        mcp.add_tool(submit_draft, name="submit_draft", title="초안 저장(생성본)", structured_output=False,
                     annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                                                 openWorldHint=False),
                     description=(
                         "초안 쓰기 3단계(유일한 쓰기). 부르기 전에 반드시 저장 요약(행사·문서, 현재본이 되는지/새 초안으로 남는지, "
                         "오류/주의 건수, 저장 뒤 앱 검토·재작성)을 사용자에게 보이고 승인받는다. 앱이 검토·재작성을 거쳐 생성본으로 "
                         "남기며, 현재본이 이미 있으면 바꾸지 않는다. job_id를 돌려주니 read_doc(job_id=…)로 결과를 확인한다."))

    # ---- prompts ----
    @mcp.prompt(name="weekly_checkup", title="이번 주 점검",
                description="행사의 이번 주 할 일·밀린 일·앱에서 눌러야 할 버튼을 세 칸으로 보고한다(쓰기 없음).")
    def weekly_checkup(event: str | None = None) -> str:
        return texts.weekly_checkup_prompt(event)

    if draft:
        @mcp.prompt(name="write_doc", title="문서 초안 쓰기",
                    description="행사 문서(계획서·협조 공문) 초안을 지침 → 검사 → 승인 → 저장 순서로 쓴다.")
        def write_doc(event: str, module: str) -> str:
            return texts.write_doc_prompt(event, module)

        @mcp.prompt(name="write_plan", title="계획서 초안 쓰기",
                    description="행사 계획서(안) 초안을 써서 새 초안으로 저장한다. 기안 본문은 앱 코드가 짓는다.")
        def write_plan(event: str) -> str:
            return texts.write_plan_prompt(event)

    # ---- resources ----
    @mcp.resource("helper://guide/markers", name="markers", title="표식 사전", mime_type="text/markdown",
                  description="원고에 쓰는 표식(〔표:예산〕·〔내빈:n〕 등)과 '표·이름은 코드가 채운다' 설명.")
    def markers_resource() -> str:
        return texts.markers_guide()

    @mcp.resource("helper://guide/workflow", name="workflow", title="커넥터 흐름", mime_type="text/markdown",
                  description="행사 찾기부터 초안 저장까지의 흐름과 사람이 확정하는 지점.")
    def workflow_resource() -> str:
        return texts.workflow_guide()

    return mcp
