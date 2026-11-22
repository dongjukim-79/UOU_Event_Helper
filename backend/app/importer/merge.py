"""AI 답 다듬기·정해야 할 것·결과 조립(docs/event-import-design.md 3-2 '코드가 다시 다듬는 규칙').

AI 답을 그대로 믿지 않는다.
1. 자료 목록에 없는 source → null + 확실도 low.  2. 근거(evidence)가 그 자료 글에 없으면 low(그림 출처는 건너뜀).
3. 형식: 종류·장소 종류는 목록 안만, 날짜 `2027. 3. 18.`·`2027-03-18`·`2027년 3월 18일`(연도 없으면 버림),
   시각 HH:MM, 인원 숫자, 학외 참/거짓 낱말, 공동 주최 쉼표 나누기.
4. 지난 날짜(오늘 서울보다 앞)는 칸에 넣지 않고 decisions(old_date)로만.  5. 필수 칸이 비면 missing.
6. needs_decision → conflict(최대 8개).  7. 프로그램 행은 제목이 빈 것을 버리고, 시각이 틀리면 빈 글.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, get_args

from app.contracts import (ImportBudgetRow, ImportBudgetSource, ImportDecision, ImportField, ImportProgramRow,
                           ImportValue)
from app.events.schema import EventKind, VenueKind, format_date_ko
from app.importer import limits

LABELS: dict[str, str] = {
    "title": "행사명", "kind": "행사 종류", "purpose": "목적", "summary": "주요 내용", "date": "날짜",
    "start_time": "시작 시각", "end_date": "끝나는 날짜", "end_time": "끝나는 시각", "venue.name": "장소",
    "venue.kind": "장소 종류", "venue.map_url": "지도 주소", "audience.description": "대상",
    "audience.capacity": "대상 인원", "audience.external": "학외 참석자", "organizer.department": "주관 부서",
    "organizer.co_hosts": "공동 주최", "notes": "메모", "modules": "만들 문서", "template_bundle": "문서 서식",
    "program": "프로그램", "budget": "예산", "other": "그 밖",
}
FIELDS = set(get_args(ImportField))
EVENT_KINDS = set(get_args(EventKind))
VENUE_KINDS = set(get_args(VenueKind))
REQUIRED = ("title", "date", "start_time")
OFTEN_DECIDED = ("purpose", "audience.description", "audience.capacity", "venue.name")   # 목적: 계획서 등 만들 때 꼭 필요
_TRUE = ("true", "yes", "y", "예", "네", "있음", "포함", "참", "o", "해당")
_FALSE = ("false", "no", "n", "아니오", "아니요", "없음", "미포함", "거짓", "x", "해당 없음", "해당없음")
_WS = re.compile(r"\s+")


@dataclass
class SourceText:
    sid: str
    text: str = ""
    image: bool = False


@dataclass
class Merged:
    values: list[ImportValue] = field(default_factory=list)
    program: list[ImportProgramRow] = field(default_factory=list)
    budget: list[ImportBudgetRow] = field(default_factory=list)
    budget_source: ImportBudgetSource | None = None
    decisions: list[ImportDecision] = field(default_factory=list)
    doc_types: dict[str, str] = field(default_factory=dict)


# ---- 값 바꾸기 -------------------------------------------------------------------------------

def parse_date(text: str) -> date | None:
    s = (text or "").strip()
    m = re.search(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", s)
    if not m:
        return None   # 연도 없는 '3월 18일'은 버린다
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_time(text: str) -> str | None:
    s = (text or "").strip()
    m = re.search(r"(오전|오후)?\s*(\d{1,2})\s*(?::|시)\s*(\d{1,2})?\s*분?", s)
    if not m:
        return None
    h, mm = int(m.group(2)), int(m.group(3) or 0)
    if m.group(1) == "오후" and h < 12:
        h += 12
    if m.group(1) == "오전" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mm <= 59):
        return None
    return f"{h:02d}:{mm:02d}"


def parse_bool(text: str) -> bool | None:
    s = _WS.sub(" ", (text or "").strip().lower())
    if s in _FALSE or s.startswith(("없", "아니", "미포함")):
        return False
    if s in _TRUE or s.startswith(("있", "포함")):
        return True
    return None


def norm(text: str) -> str:
    return re.sub(r"[\s|｜]", "", text or "")


def _clip(s: str, n: int) -> str:
    s = _WS.sub(" ", s or "").strip()
    return s if len(s) <= n else s[:n]


# ---- 출처·근거 -------------------------------------------------------------------------------

class Checker:
    def __init__(self, sources: list[SourceText]):
        self.by_id = {s.sid: s for s in sources}
        self._norm = {s.sid: norm(s.text) for s in sources}

    def source(self, sid: Any) -> str | None:
        return sid if isinstance(sid, str) and sid in self.by_id else None

    def confidence(self, sid: str | None, evidence: str, conf: Any) -> str:
        c = conf if conf in ("high", "medium", "low") else "low"
        if sid is None:
            return "low"
        if self.by_id[sid].image:
            return c
        ev = norm(evidence)
        if not ev or ev not in self._norm[sid]:
            return "low"
        return c


# ---- 조립 -----------------------------------------------------------------------------------

def merge(parsed: dict | None, sources: list[SourceText], rule_rows: list[ImportBudgetRow],
          rule_source: ImportBudgetSource | None, today: date) -> Merged:
    out = Merged()
    chk = Checker(sources)
    out.budget = [r.model_copy(deep=True) for r in rule_rows]
    out.budget_source = rule_source
    got: set[str] = set()
    if parsed:
        _fields(parsed.get("fields") or {}, chk, today, out, got)
        _program(parsed.get("program") or [], chk, out)
        _budget(parsed, chk, out)
        for d in (parsed.get("doc_types") or [])[:200]:
            if isinstance(d, dict) and chk.source(d.get("source")) and isinstance(d.get("doc_type"), str):
                out.doc_types[d["source"]] = d["doc_type"]
        n = 0
        for nd in parsed.get("needs_decision") or []:
            if n >= limits.MAX_CONFLICTS or not isinstance(nd, dict):
                break
            msg = _clip(str(nd.get("message") or ""), 160)
            if not msg:
                continue
            key = nd.get("field") if nd.get("field") in FIELDS else "other"
            out.decisions.append(ImportDecision(key=key, label=LABELS.get(key, "그 밖"), reason="conflict", message=msg))
            n += 1
    for f in REQUIRED + OFTEN_DECIDED:
        if f not in got and not any(d.key == f for d in out.decisions):
            out.decisions.append(ImportDecision(key=f, label=LABELS[f], reason="missing",
                                                message="자료에서 찾지 못했습니다."))
    return out


def _fields(fields: dict, chk: Checker, today: date, out: Merged, got: set[str]) -> None:
    for name in fields:
        if name not in FIELDS:
            continue
        item = fields[name]
        if not isinstance(item, dict):
            continue
        raw = item.get("value")
        if not isinstance(raw, str) or not raw.strip():
            continue
        raw = raw.strip()
        sid = chk.source(item.get("source"))
        evidence = _clip(str(item.get("evidence") or ""), limits.EVIDENCE_CHARS)
        conf = chk.confidence(sid, evidence, item.get("confidence"))
        value: Any = None
        if name in ("kind", "venue.kind"):
            allowed = EVENT_KINDS if name == "kind" else VENUE_KINDS
            if raw in allowed:
                value = raw
        elif name in ("date", "end_date"):
            d = parse_date(raw)
            if d is not None and d < today:
                out.decisions.append(ImportDecision(
                    key=name, label=LABELS[name], reason="old_date",
                    message=f"자료의 {LABELS[name]}는 이미 지났습니다. 새 날짜를 고르세요.",
                    hint=f"자료에 적힌 날짜: {format_date_ko(d)}"))
                continue
            value = d.isoformat() if d is not None else None
        elif name in ("start_time", "end_time"):
            value = parse_time(raw)
        elif name == "audience.capacity":
            m = re.search(r"\d[\d,]*", raw)
            value = int(m.group(0).replace(",", "")) if m else None
        elif name == "audience.external":
            value = parse_bool(raw)
        elif name == "organizer.co_hosts":
            value = [p.strip() for p in re.split(r"[,，、·/]", raw) if p.strip()][:10] or None
        elif name == "venue.map_url":
            value = raw if re.match(r"^https?://\S+$", raw) else None
        else:
            value = _clip(raw, 2000 if name in ("purpose", "summary", "notes") else 200)
        if value is None:
            continue
        out.values.append(ImportValue(field=name, value=value, source_id=sid, evidence=evidence,
                                      confidence=conf, method="ai"))
        got.add(name)
        if conf == "low" and name in REQUIRED:
            out.decisions.append(ImportDecision(key=name, label=LABELS[name], reason="low_confidence",
                                                message="AI가 확실하지 않다고 본 값입니다. 확인해 주세요."))


def _program(rows: list, chk: Checker, out: Merged) -> None:
    for r in rows[:60]:
        if not isinstance(r, dict):
            continue
        title = _clip(str(r.get("title") or ""), 120)
        if not title:
            continue
        sid = chk.source(r.get("source"))
        evidence = _clip(str(r.get("evidence") or ""), limits.EVIDENCE_CHARS)
        out.program.append(ImportProgramRow(
            start=parse_time(str(r.get("start") or "")) or "", end=parse_time(str(r.get("end") or "")) or "",
            title=title, owner=_clip(str(r.get("owner") or ""), 80), section=_clip(str(r.get("section") or ""), 40),
            note=_clip(str(r.get("note") or ""), 200), affiliation=_clip(str(r.get("affiliation") or ""), 80),
            topic=_clip(str(r.get("topic") or ""), 120), source_id=sid, evidence=evidence,
            confidence=chk.confidence(sid, evidence, r.get("confidence")), method="ai"))


def _budget(parsed: dict, chk: Checker, out: Merged) -> None:
    for c in parsed.get("budget_categories") or []:
        if not isinstance(c, dict) or not isinstance(c.get("row"), int):
            continue
        i = c["row"] - 1
        cat = _clip(str(c.get("category") or ""), 40)
        if 0 <= i < len(out.budget) and cat and not out.budget[i].category and out.budget[i].method == "rule":
            out.budget[i].category = cat
    seen = {(r.name.replace(" ", ""), r.unit_price * r.quantity) for r in out.budget}
    for e in (parsed.get("budget_extra") or [])[:40]:
        if not isinstance(e, dict):
            continue
        name = _clip(str(e.get("name") or ""), 80)
        if not name:
            continue
        warnings = []
        price, qty = e.get("unit_price"), e.get("quantity")
        if not isinstance(price, int) or isinstance(price, bool) or price < 0:
            price = 0
            warnings.append("단가를 확인하세요")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 0:
            qty = 0
            if not warnings:
                warnings.append("단가를 확인하세요")
        key = (name.replace(" ", ""), price * qty)
        if key in seen:
            continue
        seen.add(key)
        sid = chk.source(e.get("source"))
        evidence = _clip(str(e.get("evidence") or ""), limits.EVIDENCE_CHARS)
        conf = chk.confidence(sid, evidence, e.get("confidence"))
        out.budget.append(ImportBudgetRow(
            category=_clip(str(e.get("category") or ""), 40), name=name, unit_price=price, quantity=qty,
            unit=_clip(str(e.get("unit") or ""), 10), basis=_clip(str(e.get("basis") or ""), 120),
            note=_clip(str(e.get("note") or ""), 120), source_id=sid, evidence=evidence,
            confidence="medium" if conf == "high" else conf, method="ai", warnings=warnings))
    if out.budget_source is None:
        bs = parsed.get("budget_source")
        if isinstance(bs, dict) and isinstance(bs.get("value"), str) and bs["value"].strip():
            sid = chk.source(bs.get("source"))
            evidence = _clip(str(bs.get("evidence") or ""), limits.EVIDENCE_CHARS)
            out.budget_source = ImportBudgetSource(value=_clip(bs["value"], 80), source_id=sid, evidence=evidence,
                                                   confidence=chk.confidence(sid, evidence, bs.get("confidence")),
                                                   method="ai")
