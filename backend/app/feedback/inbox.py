"""관리자 요청함 보관함(설정 폴더 `feature_inbox/`, docs/stage7-design.md 2-6·3-3-4·3-3-5·3-3-7, S13·S15·S16·S19).

파일(모두 이 폴더에만 — 행사 폴더 밖):
- `requests.jsonl`  — `FRInboxRecord` 한 줄씩(원문). 최종 상태 + 1년이 지나면 `text`·`context`를 비운다(게으른 만료, 질문 42).
- `analysis.json`   — 요청별 AI 분석 결과(`AnalysisEntry`). 원문·라벨은 담지 않는다.
- `groups.json`     — (선택) 묶음(`FRGroup`)과 묶기 실행 기록.
- `items.json`      — 요청별 관리자 덧붙임(이슈 번호·요약 고침·'공개를 막는 버그' 표시).
- `colleagues.json` — 동료 이름 ↔ 라벨(여기에만 있다, S16). 토큰은 어디에도 저장하지 않는다(요청함에는 해시만).
- `state.json`      — 가져오기 커서(`next_seq`)·시트 본문 비우기 실패분.

가져오기(웹 앱 `op=export`·파일)는 스키마 판·열·`kind_user`(FRKind)·`module_hint`(등록부 id 또는 없음)를 검사하고
아니면 거부한다(S19). 파일 가져오기의 라벨은 파일 값을 믿지 않고 관리자가 고른 동료로 덮어쓴다. 로컬에 먼저 쓰고,
그다음 요청함 시트의 `text`·`context`를 비운다(`op=clear`, 국외 보관 최소화). 실패하면 다음 가져오기 때 다시 비운다.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel, Field, ValidationError

from app.attendee import gas_client as gc
from app.contracts import (FR_FINAL_STATUSES, FR_ID_RE, FR_LABEL_RE, FRAnalysis, FRContext, FRGroup, FRInboxRecord,
                           FRKind, FRStatus)
from app.feedback import gas as frgas
from app.feedback import paths

RETAIN_DAYS = 365                 # 관리자 PC 원문: 최종 상태 + 1년 뒤 비움(질문 42, 제안값)
MAX_PAGES = 40
FILE_MAX_BYTES = 2 * 1024 * 1024
FILE_MAX_ITEMS = 50
BOX_MAX_BYTES = 50 * 1024 * 1024
BOX_SCHEMA = "uoufrbox"
BOX_SCHEMA_VERSION = 1
BOX_SUFFIX = ".uoufrbox.zip"
NAME_MAX = 40

REQUESTS = "requests.jsonl"
ANALYSIS = "analysis.json"
GROUPS = "groups.json"
ITEMS = "items.json"
COLLEAGUES = "colleagues.json"
STATE = "state.json"
BOX_MANIFEST = "box.json"
BOX_FILES = (REQUESTS, ANALYSIS, GROUPS, ITEMS, COLLEAGUES, STATE)

KINDS = set(get_args(FRKind))
STATUSES = set(get_args(FRStatus))
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")


class InboxError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ---- 모델(보관함 안에서만 쓴다) ----------------------------------------------------------------

class Colleague(BaseModel):
    label: str
    name: str = Field(max_length=NAME_MAX)
    created_at: datetime
    revoked_at: datetime | None = None
    file_only: bool = False          # 코드(토큰) 없이 파일([파일로 가져오기])로만 받는 동료 — 요청함이 없어도 등록(3-3-2 대체 경로)


class ItemExtra(BaseModel):
    issue_no: int | None = Field(default=None, ge=1)
    summary_edit: str | None = Field(default=None, max_length=200)   # 관리자가 고친 요약(이슈 초안에 씀)
    blocks_release: bool = False                                      # '공개를 막는 버그'(단계 공개 표, 9-2)


class AnalysisEntry(BaseModel):
    fr_id: str
    at: datetime
    state: str                      # 'ok' · 'summary_failed'(요약 버림) · 'failed'(분석 실패)
    analysis: FRAnalysis | None = None
    error: str = ""
    provider_id: str = ""
    kind_mismatch: bool = False     # AI 종류가 사람이 고른 종류와 다름(둘 다 보임)
    # 1.8 판별 '추천'(관리자가 확정 — AI는 상태를 정하지 않는다). 옛 analysis.json에는 없다(None)
    verdict: str | None = None      # fix · review · hold · out_of_scope
    verdict_reason: str = ""
    text_sha: str = ""              # 분석한 원문의 해시(원문이 비거나 바뀌면 다시 분석 대상)


class AnalysisFile(BaseModel):
    entries: dict[str, AnalysisEntry] = Field(default_factory=dict)
    last_run_at: datetime | None = None
    provider_id: str = ""


class GroupsFile(BaseModel):
    groups: list[FRGroup] = Field(default_factory=list)
    at: datetime | None = None
    provider_id: str = ""
    error: str = ""


class InboxState(BaseModel):
    next_seq: int = 0
    pending_clear: list[str] = Field(default_factory=list)
    last_pull_at: datetime | None = None


class PullResult(BaseModel):
    imported: int = 0
    skipped: int = 0                # 이미 있는 fr_id
    rejected: list[dict] = Field(default_factory=list)   # {fr_id, reason}
    cleared: int = 0
    clear_pending: int = 0
    clear_error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    next_seq: int = 0


class ImportResult(BaseModel):
    imported: int = 0
    skipped: int = 0
    rejected: list[dict] = Field(default_factory=list)
    file_label: str | None = None
    label: str


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_dt(v: Any) -> datetime | None:
    if v in (None, ""):
        return None
    try:
        return _aware(datetime.fromisoformat(str(v).replace("Z", "+00:00")))
    except ValueError:
        return None


def clean_name(name: str) -> str:
    n = _CTRL_RE.sub("", (name or "")).strip()
    if not n or len(n) > NAME_MAX:
        raise InboxError(422, "invalid", f"동료 이름은 1~{NAME_MAX}자로 넣으세요.")
    return n


# ---- 보관함 ----------------------------------------------------------------------------------------

class InboxStore:
    def __init__(self, cfg: Path):
        self.dir = paths.inbox_dir(cfg)
        self.lock = paths.lock_for(self.dir)

    def p(self, name: str) -> Path:
        return self.dir / name

    # ---- requests.jsonl ----
    def _read_records_raw(self) -> list[FRInboxRecord]:
        try:
            raw = self.p(REQUESTS).read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        out = []
        for i, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                out.append(FRInboxRecord.model_validate_json(line))
            except ValidationError as e:
                raise InboxError(500, "inbox_file", f"{REQUESTS} {i}번째 줄을 읽지 못했습니다.") from e
        return out

    def write_records(self, recs: list[FRInboxRecord]) -> None:
        recs = sorted(recs, key=lambda r: (_aware(r.at), r.fr_id))
        paths.write_text(self.p(REQUESTS), "".join(r.model_dump_json() + "\n" for r in recs))

    def records(self, *, now: datetime | None = None) -> list[FRInboxRecord]:
        """원문 1년 만료(게으른)를 적용한 목록."""
        with self.lock:
            recs = self._read_records_raw()
            recs, changed = expire(recs, now or now_utc())
            if changed:
                self.write_records(recs)
            return recs

    def record(self, fr_id: str) -> FRInboxRecord:
        for r in self.records():
            if r.fr_id == fr_id:
                return r
        raise InboxError(404, "not_found", "요청을 찾을 수 없습니다.")

    # ---- 작은 파일들 ----
    def _model(self, name: str, cls, default):
        try:
            data = paths.read_json(self.p(name), None)
        except ValueError as e:
            raise InboxError(500, "inbox_file", str(e)) from e
        if data is None:
            return default
        try:
            return cls.model_validate(data)
        except ValidationError as e:
            raise InboxError(500, "inbox_file", f"{name} 파일 형식이 아닙니다.") from e

    def state(self) -> InboxState:
        return self._model(STATE, InboxState, InboxState())

    def write_state(self, st: InboxState) -> None:
        paths.write_json(self.p(STATE), st.model_dump(mode="json"))

    def analysis(self) -> AnalysisFile:
        return self._model(ANALYSIS, AnalysisFile, AnalysisFile())

    def write_analysis(self, a: AnalysisFile) -> None:
        paths.write_json(self.p(ANALYSIS), a.model_dump(mode="json"))

    def put_analysis(self, entry: AnalysisEntry, provider_id: str = "") -> None:
        """분석 한 건을 바로 쓴다 — 작업을 취소해도 끝난 요청의 결과는 남는다(6-4)."""
        with self.lock:
            a = self.analysis()
            a.entries[entry.fr_id] = entry
            a.last_run_at = entry.at
            if provider_id:
                a.provider_id = provider_id
            self.write_analysis(a)

    def groups(self) -> GroupsFile:
        return self._model(GROUPS, GroupsFile, GroupsFile())

    def write_groups(self, g: GroupsFile) -> None:
        paths.write_json(self.p(GROUPS), g.model_dump(mode="json"))

    def items(self) -> dict[str, ItemExtra]:
        try:
            data = paths.read_json(self.p(ITEMS), {})
        except ValueError as e:
            raise InboxError(500, "inbox_file", str(e)) from e
        try:
            return {k: ItemExtra.model_validate(v) for k, v in (data or {}).items()}
        except (ValidationError, AttributeError) as e:
            raise InboxError(500, "inbox_file", f"{ITEMS} 파일 형식이 아닙니다.") from e

    def write_items(self, items: dict[str, ItemExtra]) -> None:
        paths.write_json(self.p(ITEMS), {k: v.model_dump(mode="json") for k, v in items.items()})

    def colleagues(self) -> list[Colleague]:
        try:
            data = paths.read_json(self.p(COLLEAGUES), [])
        except ValueError as e:
            raise InboxError(500, "inbox_file", str(e)) from e
        try:
            return [Colleague.model_validate(x) for x in data or []]
        except ValidationError as e:
            raise InboxError(500, "inbox_file", f"{COLLEAGUES} 파일 형식이 아닙니다.") from e

    def write_colleagues(self, cs: list[Colleague]) -> None:
        paths.write_json(self.p(COLLEAGUES), [c.model_dump(mode="json") for c in cs])

    def is_empty(self) -> bool:
        return not any(self.p(n).exists() for n in BOX_FILES)


# ---- 원문 만료 ---------------------------------------------------------------------------------------

def expire(recs: list[FRInboxRecord], now: datetime) -> tuple[list[FRInboxRecord], int]:
    """최종 상태 + RETAIN_DAYS가 지난 요청의 text·context를 비운다. 요약·상태·이슈 번호는 남는다(3-3-7)."""
    out, n = [], 0
    limit = timedelta(days=RETAIN_DAYS)
    for r in recs:
        if (r.status in FR_FINAL_STATUSES and r.final_at is not None and (r.text or r.context is not None)
                and _aware(now) - _aware(r.final_at) >= limit):
            r = r.model_copy(update={"text": "", "context": None})
            n += 1
        out.append(r)
    return out, n


# ---- 가져오기 -----------------------------------------------------------------------------------------

def _row_record(row: dict, module_ids: set[str], *, source: str, label: str | None = None,
                file_label: str | None = None) -> FRInboxRecord | str:
    """export 한 행·파일 한 건 → 기록. 거부면 까닭 문구(S19)."""
    fr_id = str(row.get("fr_id") or "")
    if not FR_ID_RE.fullmatch(fr_id):
        return "요청 번호 형식이 아님"
    lab = label if label is not None else str(row.get("label") or "")
    if not FR_LABEL_RE.fullmatch(lab):
        return "요청자 구분 번호 형식이 아님"
    kind = row.get("kind_user")
    if kind not in KINDS:
        return "종류가 목록 밖"
    hint = row.get("module_hint")
    if hint in (None, ""):
        hint = None
    elif not isinstance(hint, str) or hint not in module_ids:
        return "관련 모듈이 등록부에 없음"
    text = row.get("text")
    if not isinstance(text, str) or len(text) > frgas.LIMITS["text"]:
        return "본문 형식이 아님"
    at = parse_dt(row.get("at"))
    if at is None:
        return "받은 시각 형식이 아님"
    ctx_raw = row.get("context")
    ctx = None
    if ctx_raw not in (None, ""):
        try:
            ctx = (FRContext.model_validate_json(ctx_raw) if isinstance(ctx_raw, str)
                   else FRContext.model_validate(ctx_raw))
        except (ValidationError, ValueError):
            return "상황 정보 형식이 아님"
        if ctx.module is not None and ctx.module not in module_ids:
            ctx = ctx.model_copy(update={"module": None})
    if source == "webapp":
        try:
            seq = int(str(row.get("seq") or "0"))
        except ValueError:
            return "seq 형식이 아님"
        status = row.get("status") if row.get("status") in STATUSES else "접수"
        reply = str(row.get("reply") or "")[:frgas.LIMITS["reply"]]
        final_at = parse_dt(row.get("final_at"))
    else:
        seq, status, reply, final_at = 0, "접수", "", None
    return FRInboxRecord(fr_id=fr_id, seq=max(0, seq), at=at, label=lab, source=source, file_label=file_label,
                         kind_user=kind, module_hint=hint, text=text, context=ctx, status=status, reply=reply,
                         final_at=final_at if status in FR_FINAL_STATUSES else None, reply_pushed=True)


def _clear_remote(client: gc.GasClient, ids: list[str]) -> tuple[list[str], int, str | None]:
    """(아직 못 비운 id, 비운 수, 오류 문구)."""
    left = list(ids)
    n = 0
    while left:
        batch = left[:frgas.IDS_MAX]
        try:
            res = client.request("clear", {"fr_ids": batch})
        except gc.GasError as e:
            return left, n, e.message
        n += int(res.get("cleared") or 0)
        left = left[len(batch):]
    return [], n, None


def pull(store: InboxStore, client: gc.GasClient, module_ids: set[str], *, now: datetime | None = None) -> PullResult:
    now = now or now_utc()
    out = PullResult()
    with store.lock:
        st = store.state()
        recs = store.records(now=now)
        have = {r.fr_id for r in recs}
        after = st.next_seq
        new: list[FRInboxRecord] = []
        reject_ids: list[str] = []
        prev = after
        for _ in range(MAX_PAGES):
            res = client.request("export", {"after_seq": after, "limit": frgas.EXPORT_PAGE_MAX})
            if res.get("schema_version") != frgas.SCHEMA_VERSION or list(res.get("columns") or []) != list(
                    frgas.EXPORT_COLUMNS):
                raise InboxError(409, "frinbox_version", "요청함 스크립트 판이 앱과 달라 가져오지 않았습니다. 요청함 "
                                                         "스크립트를 갱신하세요.")
            rows = res.get("rows") or []
            if not rows:
                break
            for raw in rows:
                if not isinstance(raw, list) or len(raw) != len(frgas.EXPORT_COLUMNS):
                    raise InboxError(502, "frinbox", "요청함 응답 형식이 아닙니다(행).")
                row = dict(zip(frgas.EXPORT_COLUMNS, raw))
                try:
                    seq = int(str(row.get("seq")))
                except ValueError:
                    seq = -1
                if seq <= prev:
                    out.warnings.append(f"요청 순번이 거꾸로 왔습니다({seq}).")
                elif seq > prev + 1:
                    out.warnings.append(f"요청 순번 {prev + 1}~{seq - 1}이 비어 있습니다(가져오기 전에 지워졌을 수 있음).")
                prev = max(prev, seq)
                rec = _row_record(row, module_ids, source="webapp")
                if isinstance(rec, str):
                    out.rejected.append({"fr_id": row.get("fr_id") if FR_ID_RE.fullmatch(str(row.get("fr_id")))
                                         else None, "reason": rec})
                    if FR_ID_RE.fullmatch(str(row.get("fr_id"))):
                        reject_ids.append(str(row["fr_id"]))
                    continue
                if rec.fr_id in have:
                    out.skipped += 1
                    continue
                rec = rec.model_copy(update={"reply_pushed": True})
                have.add(rec.fr_id)
                new.append(rec)
            nxt = int(res.get("next_seq") or after)
            if nxt <= after:
                break
            after = nxt
            if len(rows) < frgas.EXPORT_PAGE_MAX:
                break
        # 로컬에 먼저 쓴다 — 그다음 시트 본문을 비운다
        if new:
            store.write_records(recs + new)
        st.next_seq = after
        st.pending_clear = list(dict.fromkeys(st.pending_clear + [r.fr_id for r in new]))
        st.last_pull_at = now
        store.write_state(st)
        out.imported = len(new)
        out.next_seq = after
    if reject_ids:
        # 거부한 행(등록부 밖 모듈 등)은 시트에 두지 않는다 — 본문이 국외에 남지 않게. 화면에 까닭과 번호를 보인다
        try:
            client.request("purge", {"fr_ids": reject_ids[:frgas.IDS_MAX]})
        except gc.GasError as e:
            out.warnings.append(f"거부한 요청을 요청함에서 지우지 못했습니다: {e.message}")
    left, n, err = _clear_remote(client, st.pending_clear)
    with store.lock:
        st2 = store.state()
        st2.pending_clear = left
        store.write_state(st2)
    out.cleared, out.clear_pending, out.clear_error = n, len(left), err
    return out


def _safe_file_label(v: Any) -> str | None:
    if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,20}", v):
        return v
    return None


def import_file(store: InboxStore, content: str, label: str, module_ids: set[str]) -> ImportResult:
    """`.uoufr.json` 가져오기. label은 관리자가 고른 동료(colleagues.json에 있어야 함) — 파일의 라벨은 참고만."""
    if len(content.encode("utf-8")) > FILE_MAX_BYTES:
        raise InboxError(413, "too_large", "파일이 너무 큽니다.")
    with store.lock:
        known = {c.label for c in store.colleagues()}
    if label not in known:
        raise InboxError(422, "invalid", "요청을 보낸 동료를 목록에서 고르세요(파일에 적힌 번호는 믿지 않습니다).")
    try:
        data = json.loads(content)
    except ValueError as e:
        raise InboxError(422, "import_format", "기능 요청 파일(.uoufr.json)이 아닙니다.") from e
    if (not isinstance(data, dict) or data.get("schema") != "uoufr" or data.get("schema_version") not in (1, 2)
            or not isinstance(data.get("requests"), list)):
        raise InboxError(422, "import_format", "기능 요청 파일(.uoufr.json) 형식이 아니거나 판이 다릅니다.")
    items = data["requests"]
    if len(items) > FILE_MAX_ITEMS:
        raise InboxError(422, "import_format", f"한 파일에 요청은 {FILE_MAX_ITEMS}건까지입니다.")
    flabel = _safe_file_label(data.get("label"))
    out = ImportResult(label=label, file_label=flabel)
    with store.lock:
        recs = store.records()
        have = {r.fr_id for r in recs}
        new = []
        for it in items:
            if not isinstance(it, dict):
                out.rejected.append({"fr_id": None, "reason": "항목 형식이 아님"})
                continue
            rec = _row_record(it, module_ids, source="file", label=label, file_label=flabel)
            if isinstance(rec, str):
                fid = it.get("fr_id") if isinstance(it.get("fr_id"), str) and FR_ID_RE.fullmatch(it["fr_id"]) else None
                out.rejected.append({"fr_id": fid, "reason": rec})
                continue
            if rec.fr_id in have:
                out.skipped += 1
                continue
            rec = rec.model_copy(update={"reply_pushed": False})
            have.add(rec.fr_id)
            new.append(rec)
        if new:
            store.write_records(recs + new)
        out.imported = len(new)
    return out


# ---- 상태·답 --------------------------------------------------------------------------------------------

def needs_push(r: FRInboxRecord) -> bool:
    return r.source == "webapp" and not r.reply_pushed and (r.status != "접수" or bool(r.reply))


def set_status(r: FRInboxRecord, status: str | None, reply: str | None, now: datetime) -> FRInboxRecord:
    upd: dict[str, Any] = {}
    if status is not None and status != r.status:
        upd["status"] = status
        if status in FR_FINAL_STATUSES:
            upd["final_at"] = r.final_at or now          # 처음 최종이 된 때(요청함과 같은 규칙)
        else:
            upd["final_at"] = None
    if reply is not None and reply != r.reply:
        upd["reply"] = reply
    if upd:
        upd["reply_pushed"] = False
    return r.model_copy(update=upd)


def push(client: gc.GasClient, recs: list[FRInboxRecord]) -> tuple[set[str], str | None]:
    """op=reply. (보낸 fr_id, 오류 문구)."""
    done: set[str] = set()
    todo = [r for r in recs if r.source == "webapp"]
    for i in range(0, len(todo), frgas.IDS_MAX):
        batch = todo[i:i + frgas.IDS_MAX]
        try:
            res = client.request("reply", {"items": [{"fr_id": r.fr_id, "status": r.status, "reply": r.reply}
                                                     for r in batch]})
        except gc.GasError as e:
            return done, e.message
        missing = set(res.get("missing") or [])
        done |= {r.fr_id for r in batch if r.fr_id not in missing}
    return done, None


def mark_pushed(store: InboxStore, ids: set[str]) -> None:
    if not ids:
        return
    with store.lock:
        recs = store.records()
        store.write_records([r.model_copy(update={"reply_pushed": True}) if r.fr_id in ids else r for r in recs])


# ---- 동료 ---------------------------------------------------------------------------------------------------

def next_label(cs: list[Colleague]) -> str:
    used = {c.label for c in cs}
    for i in range(1, 10000):
        lab = f"c{i:02d}"
        if lab not in used:
            return lab
    raise InboxError(409, "invalid", "더 만들 수 있는 요청자 구분 번호가 없습니다.")


# ---- 보관함 이전(관리자 교체, 2-6) ------------------------------------------------------------------------

def box_export(store: InboxStore, *, app_version: str, now: datetime | None = None) -> bytes:
    """feature_inbox/ 전체를 zip으로(열쇠 없음 — 열쇠는 보안 저장소에만). 원문 1년 만료를 먼저 적용해 기한 지난 원문은 빠진다."""
    now = now or now_utc()
    buf = io.BytesIO()
    with store.lock:
        store.records(now=now)
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(BOX_MANIFEST, json.dumps({"schema": BOX_SCHEMA, "schema_version": BOX_SCHEMA_VERSION,
                                                 "exported_at": now.isoformat(), "app_version": app_version}))
            for name in BOX_FILES:
                p = store.p(name)
                if p.is_file():
                    z.writestr(name, p.read_bytes())
    return buf.getvalue()


def box_import(store: InboxStore, data: bytes, *, replace: bool) -> dict[str, int]:
    if len(data) > BOX_MAX_BYTES:
        raise InboxError(413, "too_large", "보관함 파일이 너무 큽니다.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise InboxError(422, "import_format", "보관함 이전 파일(.uoufrbox.zip)이 아닙니다.") from e
    allowed = set(BOX_FILES) | {BOX_MANIFEST}
    files: dict[str, bytes] = {}
    total = 0
    with z:
        for info in z.infolist():
            if info.is_dir() or info.filename not in allowed or "/" in info.filename or "\\" in info.filename:
                raise InboxError(422, "import_format", "보관함 이전 파일에 모르는 파일이 들어 있습니다.")
            total += info.file_size
            if info.file_size > BOX_MAX_BYTES or total > BOX_MAX_BYTES:
                raise InboxError(413, "too_large", "보관함 파일이 너무 큽니다.")
            files[info.filename] = z.read(info.filename)
    try:
        man = json.loads(files.get(BOX_MANIFEST, b"{}").decode("utf-8"))
    except ValueError:
        man = {}
    if man.get("schema") != BOX_SCHEMA or man.get("schema_version") != BOX_SCHEMA_VERSION:
        raise InboxError(422, "import_format", "보관함 이전 파일 형식이 아니거나 판이 다릅니다.")
    # 내용 검사(쓰기 전에 전부)
    try:
        recs = [FRInboxRecord.model_validate_json(line) for line in files.get(REQUESTS, b"").decode("utf-8").splitlines()
                if line.strip()]
        for name, cls in ((ANALYSIS, AnalysisFile), (GROUPS, GroupsFile), (STATE, InboxState)):
            if name in files:
                cls.model_validate_json(files[name])
        if ITEMS in files:
            {k: ItemExtra.model_validate(v) for k, v in json.loads(files[ITEMS]).items()}
        cols = [Colleague.model_validate(x) for x in json.loads(files[COLLEAGUES])] if COLLEAGUES in files else []
    except (ValidationError, ValueError, AttributeError, UnicodeDecodeError) as e:
        raise InboxError(422, "import_format", "보관함 이전 파일 안의 내용 형식이 아닙니다.") from e
    if any(not FR_LABEL_RE.fullmatch(c.label) for c in cols):
        raise InboxError(422, "import_format", "보관함 이전 파일 안의 동료 번호 형식이 아닙니다.")
    with store.lock:
        if not store.is_empty() and not replace:
            raise InboxError(409, "box_exists", "이 PC에 이미 요청함 보관함이 있습니다. 바꾸려면 확인하세요(지금 보관함은 지워집니다).")
        store.dir.mkdir(parents=True, exist_ok=True)
        for name in BOX_FILES:
            if name in files:
                paths.write_text(store.p(name), files[name].decode("utf-8"))
            elif store.p(name).exists():
                store.p(name).unlink()
    return {"requests": len(recs), "colleagues": len(cols)}
