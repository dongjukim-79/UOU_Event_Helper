"""참석자 페이지 공통 동작 — 전자서명(esign)·만족도(survey)의 보기·입력·올리기·상태·토큰 교체·[새로 보기]·구글 쪽
지우기·만족도 응답 가져오기(docs/stage5-design.md 2-6·2-9·7-2·7-4). 통합 갈래가 만들었다.

모집(recruit_page)은 같은 일을 attendee/recruit.py가 자기 규칙(민감 문항·포스터 QR·명단 가져오기)과 함께 하므로
여기서는 다루지 않는다. 공통으로 쓰는 것(meta 모양·문의처·[새로 보기]의 기한 만료 기록 옮기기)은 recruit와 나눈다.

지키는 것
- 웹 앱에 보내는 본문은 attendee.config.build_page_config(명단을 읽지 않음, 2-11)만 짓는다. 명단에서는 인원 수
  하나(roster_count)만 넘긴다.
- 사람이 고치지 않는 칸(page_id·토큰·커서·시험 확인·문구 판·상태, 전자서명 증빙 표시·개인 링크 판)은 PUT inputs가
  덮지 않는다.
- [페이지 올리기]·test·open은 관문(409 page_gate) → ping 판(409 webapp_version) → op=config. closed는 판과 무관한 op=close.
- 값(이름·접수 번호·열쇠)은 로그·예외 문구에 넣지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, Field, ValidationError

from app.attendee import config as page_config
from app.attendee import tokens
from app.attendee import webapp
from app.attendee.recruit import (RecruitMeta, PullCancelled, config_hash, config_parts, contact_text,
                                  note_unconfirmed_open, unconfirmed_finding)
from app.contracts import (ATTENDEE_PAGE_INPUTS, ATTENDEE_PAGE_KIND, RESPONSE_PAGE_KINDS, RID_RE, AttendeePageSettings,
                           AttendeePageView, EsignInputs, Finding, PageCommon, SurveyInputs, SurveySummary)
from app.events.schema import Event
from app.events.store import atomic_write_text, now_kst

log = logging.getLogger(__name__)

# 공통 라우터가 맡는 모듈(모집은 recruit_api가 고정 경로로 먼저 받는다)
COMMON_MODULES = ("esign", "survey")
# 사람이 화면에서 바꾸지 않는 칸 — PUT inputs가 보낸 값은 버리고 저장된 값을 쓴다
SERVER_FIELDS = ("page_id", "tokens", "prev_tokens", "last_seq", "test_checked_at", "consent_version", "status")
# 모듈별 더 지킬 칸: 전자서명 증빙 표시는 POST …/esign/evidence로만, 개인 링크 판은 POST …/rotate로만 바뀐다
# (옛 판으로 덮이면 무효로 한 옛 개인 링크가 다시 산다 — tokens.personal_link_sig가 판에 묶임)
EXTRA_SERVER_FIELDS: dict[str, tuple[str, ...]] = {"esign": ("evidence", "link_version")}
# 올리기·접수 열기 때 '진행 중'으로 올릴 일정 업무(8장)
SCHEDULE_KEYS: dict[str, dict[str, set[str]]] = {
    "esign": {"publish": {"esign_prepare"}, "open": {"event_day"}},
    "survey": {"publish": {"survey"}, "open": {"survey"}},
}
EXPORT_PAGE = 100
MAX_PAGES = 200
PURGE_CHUNK = 1000
REMOTE_LOG_KEEP = 200


class PageError(ValueError):
    """입력·상태 오류(422 invalid 또는 status/code를 정한 것). 메시지에 값은 넣지 않는다."""

    def __init__(self, message: str, *, status: int = 422, code: str = "invalid"):
        super().__init__(message)
        self.status = status
        self.code = code


def check_module(module: str) -> None:
    if module not in COMMON_MODULES:
        raise PageError("참석자 페이지 모듈이 아닙니다.", status=404, code="not_found")


# ---- 경로·읽기·쓰기 ------------------------------------------------------------------

def module_dir(folder: Path, module: str) -> Path:
    return Path(folder) / "outputs" / module


def inputs_path(folder: Path, module: str) -> Path:
    return module_dir(folder, module) / "inputs.json"


def meta_path(folder: Path, module: str) -> Path:
    return module_dir(folder, module) / "meta.json"


def read_inputs(folder: Path, module: str, *, strict: bool = True) -> PageCommon:
    model = ATTENDEE_PAGE_INPUTS[module]
    try:
        raw = inputs_path(folder, module).read_text(encoding="utf-8")
    except FileNotFoundError:
        return model()
    except (OSError, UnicodeDecodeError) as e:
        if strict:
            raise PageError("페이지 입력 파일을 읽을 수 없습니다.") from e
        return model()
    try:
        return model.model_validate_json(raw)
    except (ValidationError, ValueError) as e:
        if strict:
            raise PageError(f"페이지 입력(outputs/{module}/inputs.json)이 손상됐습니다. 입력을 다시 저장하세요.") from e
        return model()


def file_sha(folder: Path, module: str) -> str:
    try:
        return hashlib.sha256(inputs_path(folder, module).read_bytes()).hexdigest()
    except OSError:
        return ""


def write_inputs(folder: Path, module: str, inputs: PageCommon) -> str:
    text = inputs.model_dump_json(indent=2) + "\n"
    atomic_write_text(inputs_path(folder, module), text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# outputs/<모듈>/meta.json — 값 없음(해시·시각·건수만). 모집 meta와 같은 모양
PageMeta = RecruitMeta


def read_meta(folder: Path, module: str) -> PageMeta:
    try:
        return PageMeta.model_validate_json(meta_path(folder, module).read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return PageMeta()


def write_meta(folder: Path, module: str, meta: BaseModel) -> None:
    atomic_write_text(meta_path(folder, module), meta.model_dump_json(indent=2) + "\n")


def _lock(event_id: str, module: str):
    from app.docs.store import artifact_lock
    return artifact_lock(event_id, module)


# ---- 입력 저장 ---------------------------------------------------------------------------

def merge_user_inputs(module: str, current: PageCommon, body: dict) -> PageCommon:
    if not isinstance(body, dict):
        raise PageError("입력이 올바르지 않습니다.")
    keep = SERVER_FIELDS + EXTRA_SERVER_FIELDS.get(module, ())
    data = {k: v for k, v in body.items() if k not in keep}
    base = current.model_dump(mode="json")
    base.update(data)
    try:
        new = ATTENDEE_PAGE_INPUTS[module].model_validate(base)
    except ValidationError as e:
        raise PageError("페이지 입력이 올바르지 않습니다.") from e
    # 만족도 문항 검사(6-4)는 저장을 막지 않고 화면 검사 판에 보인다. 오류가 남아 있으면 [페이지 올리기]가 막는다
    return new


def default_inputs(module: str, event: Event) -> PageCommon:
    """처음 여는 화면에 보일 제안값(저장하지 않음). 만족도는 기본 7문항 틀(질문 24)."""
    if module == "survey":
        from app.attendee import survey as sv
        return sv.default_inputs(event)
    return ATTENDEE_PAGE_INPUTS[module]()


# ---- 웹 앱 연결 --------------------------------------------------------------------------

def make_client(settings: AttendeePageSettings, *, transport=None) -> webapp.WebappClient:
    from app.attendee.recruit import make_client as _mk
    return _mk(settings, transport=transport)


def roster_count(folder: Path) -> int | None:
    """설정 기본값(서명·만족도 건수 상한)과 관문(개인 링크인데 명단 0명)에 쓰는 인원 수 하나. 명단 값은 쓰지 않는다."""
    from app.roster import store as rs
    try:
        r = rs.read_optional(folder)
    except Exception:   # noqa: BLE001 — 명단이 깨졌어도 페이지 화면은 뜬다(관문은 명단 화면이 알린다)
        return None
    if r is None:
        return 0
    return sum(1 for a in r.attendees if a.attendance != "불참")


def build_body(module: str, event: Event, folder: Path, inputs: PageCommon, settings: AttendeePageSettings,
               status: str, *, count: int | None) -> dict:
    return page_config.build_page_config(module, event, inputs, settings, contact=contact_text(event, folder),
                                         roster_count=count, status=status)


def module_findings(module: str, event: Event, folder: Path, inputs: PageCommon, settings: AttendeePageSettings, *,
                    now: datetime, count: int | None, with_records: bool = False) -> list[Finding]:
    out = page_config.gate_findings(module, event, inputs, settings, now=now, roster_count=count)
    if module == "survey":
        from app.attendee import survey as sv
        seen = {(f.kind, f.message) for f in out}
        out += [f for f in sv.input_findings(inputs) if (f.kind, f.message) not in seen]    # type: ignore[arg-type]
    if module == "esign" and settings.privacy_ack is None:
        out.append(Finding(level="주의", kind="국외 보관",
                           message="개인정보 처리에 대한 담당 부서 확인 기록이 없습니다(질문 3). 접수를 열 때 확인하세요."))
    if module == "esign" and with_records:
        from app.attendee import esign
        from app.printing import rosterdata
        try:
            out += esign.esign_findings(event, folder, inputs, rosterdata.load_roster(folder), settings)  # type: ignore[arg-type]
        except Exception:   # noqa: BLE001 — 명단이 깨졌으면 서명 검사만 빼고 화면은 뜬다
            log.warning("전자서명 검사 실패", exc_info=True)
    return out


def _mark(store, event_id: str, module: str, keys: set[str]) -> None:
    if store is None or not keys:
        return
    from app.docs.store import mark_tasks_in_progress
    try:
        mark_tasks_in_progress(store, event_id, module, keys_only=keys)
    except Exception:   # noqa: BLE001 — 일정 파일 문제로 페이지 작업이 실패하지 않게
        log.warning("일정 업무 '진행 중' 올리기 실패(%s)", module, exc_info=True)


def publish(module: str, event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient, *,
            status: str | None = None, now: datetime | None = None, store=None,
            transform: Callable[[PageCommon], PageCommon] | None = None) -> PageCommon:
    """[페이지 올리기]·접수 상태 바꾸기(draft·test·open). 처음이면 시험 상태(test)로 올린다(질문 22).

    transform: 읽은 입력에 먼저 적용할 바꿈(공개 토큰 교체 등). 웹 앱에 올리기가 성공했을 때만 그 결과를 저장한다."""
    check_module(module)
    now = now or now_kst()
    count = roster_count(folder)
    with _lock(event.id, module):
        inputs = read_inputs(folder, module)
        if transform is not None:
            inputs = transform(inputs)
        if module == "survey" and not inputs.questions:     # type: ignore[attr-defined]
            raise PageError("만족도 문항이 없습니다. 문항 틀을 골라 저장한 뒤 올리세요.", status=409, code="page_gate")
        # 닫은 페이지를 [올리기]로 시험 중(test)으로 되돌리지 않는다 — 다시 열기는 상태 바꾸기(status 명시)로만(모집과 같음)
        if status is None and inputs.status == "closed":
            raise PageError("접수를 닫은 페이지입니다. 다시 열려면 상태 바꾸기로 하세요.", status=409, code="page_gate")
        target = status or (inputs.status if inputs.status in ("test", "open") else "test")
        if target == "closed":
            raise PageError("접수 닫기는 상태 바꾸기로 하세요.")
        inputs, _ = tokens.ensure_tokens(inputs, module, now=now)
        probe = inputs.model_copy(update={"status": target})
        findings = module_findings(module, event, folder, probe, settings, now=now, count=count)
        page_config.ensure_publishable(findings)
        body = build_body(module, event, folder, inputs, settings, target, count=count)   # PageTooLarge
        webapp.require_same_version(client.ping())
        client.config(body)
        inputs = inputs.model_copy(update={"status": target,
                                           "consent_version": body["settings"]["consent"]["version"]})
        write_inputs(folder, module, inputs)
        meta = read_meta(folder, module)
        meta.published_at = now
        meta.config_sha256 = config_hash(body)
        meta.config_parts = config_parts(body)
        meta.published_max = body["settings"].get("max")
        if module != "survey":          # 만족도(익명)는 확인 전 운영 경고 대상이 아니다
            note_unconfirmed_open(meta, settings, target, now)
        write_meta(folder, module, meta)
    keys = set(SCHEDULE_KEYS[module]["publish"]) | (SCHEDULE_KEYS[module]["open"] if target == "open" else set())
    _mark(store, event.id, module, keys)
    return inputs


def close(module: str, event: Event, folder: Path, client: webapp.WebappClient) -> PageCommon:
    """접수 닫기 — 판과 무관한 op=close(4-1)."""
    check_module(module)
    with _lock(event.id, module):
        inputs = read_inputs(folder, module)
        if not inputs.page_id:
            raise PageError("아직 올리지 않은 페이지입니다.", status=409, code="page_gate")
        client.close(inputs.page_id, ATTENDEE_PAGE_KIND[module])
        inputs = inputs.model_copy(update={"status": "closed"})
        write_inputs(folder, module, inputs)
    return inputs


def rotate(module: str, event: Event, folder: Path, settings: AttendeePageSettings,
           client: webapp.WebappClient | None, *, access: str | None = None, link_version: bool = False,
           now: datetime | None = None, store=None) -> PageCommon:
    """공개 토큰 교체(옛 값은 prev로 24시간) 또는 개인 링크 판 올리기(전자서명, 옛 링크 무효). 올린 페이지면 다시 보낸다."""
    check_module(module)
    now = now or now_kst()
    kinds = tokens.MODULE_ACCESS[module]
    def change(inputs: PageCommon) -> PageCommon:
        if link_version:
            if not isinstance(inputs, EsignInputs):
                raise PageError("개인 링크 판은 전자서명에만 있습니다.")
            return inputs.model_copy(update={"link_version": inputs.link_version + 1})
        acc = access or kinds[0]
        if acc not in kinds:
            raise PageError("이 페이지의 공개 토큰 종류가 아닙니다.")
        return tokens.rotate_public_token(inputs, acc, now=now)

    cur = read_inputs(folder, module)
    if cur.status in ("test", "open") and client is not None:
        # 올린 페이지: 웹 앱에 새 토큰을 보내는 데 성공했을 때만 로컬 토큰을 바꾼다 — 먼저 바꾸면 올리기가 실패했을 때
        # 화면 QR·주소가 웹 앱이 모르는 토큰을 가리킨다
        return publish(module, event, folder, settings, client, status=cur.status, now=now, store=store,
                       transform=change)
    with _lock(event.id, module):
        new = change(read_inputs(folder, module))
        write_inputs(folder, module, new)
    return new


# ---- [새로 보기]와 구글 쪽 지우기(2-9) ----------------------------------------------------

def record_remote_logs(folder: Path, client: webapp.WebappClient, page_id: str, res: webapp.CountResult, *,
                       seen: list[str], department: str = "") -> list[str]:
    """웹 앱이 기한 만료로 스스로 지운 기록(log:<e>, 값 없음)을 삭제 기록(remote:webapp, trigger expired)으로 옮기고
    웹 앱 쪽 기록을 지운다(ack_log). 같은 기록을 두 번 옮기지 않게 'kind|at'을 seen에 쌓아 돌려준다."""
    from app.privacy import purge as pg
    seen = list(seen)
    fresh = [x for x in res.log if f"{x.kind}|{x.at}" not in seen]
    for x in fresh:
        pg.record_remote(folder, {x.kind: x.deleted}, {x.kind: int(res.counts.get(x.kind, 0))}, trigger="expired",
                         department=department)
        seen.append(f"{x.kind}|{x.at}")
    if res.log and res.log_at:
        try:
            client.count(page_id, ack_log=res.log_at)
        except webapp.WebappError:      # 다음 [새로 보기]에서 다시 돌려준다(seen이 두 번 옮기기를 막음)
            log.warning("기한 만료 기록 받음 표시 실패")
    return seen[-REMOTE_LOG_KEEP:]


def refresh_count(module: str, event: Event, folder: Path, client: webapp.WebappClient, *,
                  now: datetime | None = None) -> PageMeta:
    """[새로 보기] — op=count로 구글 쪽 남은 응답 수만 받아 meta에 적는다(자동 주기 확인 없음, 질문 11)."""
    check_module(module)
    inputs = read_inputs(folder, module, strict=False)
    meta = read_meta(folder, module)
    if not inputs.page_id:
        return meta
    res = client.count(inputs.page_id)
    meta.remote_count = int(res.counts.get(ATTENDEE_PAGE_KIND[module], 0))
    meta.counted_at = now or now_kst()
    meta.remote_logs_seen = record_remote_logs(folder, client, inputs.page_id, res, seen=meta.remote_logs_seen,
                                               department=event.organizer.department)
    write_meta(folder, module, meta)
    return meta


def purge_remote_rids(module: str, event: Event, folder: Path, client: webapp.WebappClient, page_id: str,
                      rids: list[str], *, trigger: str = "confirm") -> tuple[int, int]:
    """구글 쪽 접수 번호 지우기 + remote:webapp 삭제 기록(값 없음). (지운 수, 남은 수)."""
    from app.privacy import purge as pg
    kind = ATTENDEE_PAGE_KIND[module]
    rids = [r for r in dict.fromkeys(rids) if RID_RE.fullmatch(r or "")]
    deleted = remaining = 0
    for i in range(0, len(rids), PURGE_CHUNK):
        res = client.purge_rids(page_id, kind, rids[i:i + PURGE_CHUNK])
        deleted += res.deleted if isinstance(res.deleted, int) else sum(res.deleted.values())
        remaining = res.remaining if isinstance(res.remaining, int) else sum(res.remaining.values())
    if rids:
        pg.record_remote(folder, {kind: deleted}, {kind: remaining}, trigger=trigger,
                         department=event.organizer.department)
    return deleted, remaining


def purge_remote_all(module: str, event: Event, folder: Path, client: webapp.WebappClient,
                     page_id: str) -> tuple[dict[str, int], dict[str, int]]:
    from app.privacy import purge as pg
    kind = ATTENDEE_PAGE_KIND[module]
    res = client.purge_all(page_id)
    deleted = res.deleted if isinstance(res.deleted, dict) else {kind: res.deleted}
    remaining = res.remaining if isinstance(res.remaining, dict) else {kind: res.remaining}
    pg.record_remote(folder, deleted, remaining, trigger="manual", department=event.organizer.department)
    return deleted, remaining


# ---- 만족도 응답 가져오기(7-2 pull, 7-4) ----------------------------------------------------

class SurveyPullResult(BaseModel):
    """[응답 가져오기](만족도) 작업 결과 — 값 없음(건수·집계만)."""
    fetched: int = 0
    test_rows: int = 0
    quarantined: int = 0
    purged: int | None = None
    remaining: int | None = None
    purge_error: str = ""
    next_seq: int = 0
    test_checked: bool = False
    summary: SurveySummary | None = None
    findings: list[Finding] = Field(default_factory=list)


def survey_pull(event: Event, folder: Path, client: webapp.WebappClient, *, now: datetime | None = None,
                progress: Callable[[str], None] | None = None,
                cancelled: Callable[[], bool] | None = None, purge: bool = True, store=None,
                commit: Callable[[], bool] | None = None) -> SurveyPullResult:
    """op=export 쪽 단위(after_seq 커서) → validate_export(6-5) → survey.ingest_webapp(원본에 더하고 집계 저장) →
    가져온 행·시험 행을 구글 쪽에서 지움(질문 8) → 커서·시험 확인 시각. 받는 도중 실패·취소면 아무것도 쓰지 않는다."""
    from app.attendee import survey as sv
    from app.attendee import validate as att_validate
    now = now or now_kst()
    module = sv.MODULE
    inputs = read_inputs(folder, module)
    assert isinstance(inputs, SurveyInputs)
    if not inputs.page_id or inputs.status == "draft":
        raise PageError("페이지를 올린 뒤에 응답을 가져올 수 있습니다.", status=409, code="page_gate")
    window = page_config.window(module, event, inputs)
    cursor = inputs.last_seq
    pages: list[att_validate.ValidatedExport] = []
    for n in range(1, MAX_PAGES + 1):
        if cancelled is not None and cancelled():
            raise PullCancelled()
        if progress:
            progress(f"응답 받는 중 {n}쪽")
        page = client.export(inputs.page_id, "survey", after_seq=cursor, limit=EXPORT_PAGE, with_sig=False)
        try:
            pages.append(att_validate.validate_export(page, "survey", max_rows=EXPORT_PAGE, window=window))
        except att_validate.SchemaError as e:
            raise PageError(str(e), status=502, code="webapp") from e
        if page.next_seq <= cursor or len(page.rows) < EXPORT_PAGE:
            cursor = max(cursor, page.next_seq)
            break
        cursor = page.next_seq
    # 쓰기 관문: 취소를 받았으면 아무것도 쓰지 않고, 지나면 취소를 받지 않고 끝까지 쓴다(7-4)
    if (cancelled is not None and cancelled()) or (commit is not None and not commit()):
        raise PullCancelled()
    out = SurveyPullResult(fetched=sum(len(p.rows) for p in pages), next_seq=cursor,
                           quarantined=sum(len(p.quarantined) for p in pages))
    for p in pages:
        out.findings += p.findings()
    with _lock(event.id, module):
        cur = read_inputs(folder, module)
        assert isinstance(cur, SurveyInputs)
        summary, rids, tests = sv.ingest_webapp(folder, event, cur, pages, now=now)
        upd: dict[str, Any] = {"last_seq": max(cur.last_seq, cursor)}
        if tests and cur.test_checked_at is None:
            upd["test_checked_at"] = now
            out.test_checked = True
        write_inputs(folder, module, cur.model_copy(update=upd))
        meta = read_meta(folder, module)
        meta.last_pulled_at = now
        write_meta(folder, module, meta)
    out.summary = summary
    out.test_rows = tests
    if tests:
        out.findings.append(Finding(level="정보", kind="시험 제출",
                                    message=f"시험 응답 {tests}건을 확인했습니다(집계에서 뺌). 이제 접수를 열 수 있습니다."))
    if purge and rids:
        try:
            out.purged, out.remaining = purge_remote_rids(module, event, folder, client, inputs.page_id, rids)
            meta = read_meta(folder, module)
            meta.remote_count = out.remaining
            meta.last_purge_error = ""
            write_meta(folder, module, meta)
        except webapp.WebappError as e:     # 지우기 실패가 가져오기를 망치지 않게(웹 앱 삭제 기한은 그대로)
            out.purge_error = e.code
            meta = read_meta(folder, module)
            meta.last_purge_error = e.code
            write_meta(folder, module, meta)
    _mark(store, event.id, module, {"survey_close"})
    return out


# ---- 화면 응답 ---------------------------------------------------------------------------

def judged_body(module: str, event: Event, folder: Path, inputs: PageCommon, settings: AttendeePageSettings, *,
                published_max: int | None, count: int | None = None) -> dict:
    """바뀜 판정에 쓰는 지금 본문(status는 지금 상태). 모집은 recruit.build_body, 전자서명·만족도는 build_body.

    건수 상한을 직접 정하지 않았으면 상한은 명단 인원 × 1.5 + 50이다. 당일 현장 추가 등으로 인원이 한두 명 바뀔
    때마다 '다시 올리기'를 띄우지 않고, 명단이 올린 상한의 2/3를 넘게 늘었을 때만(여유가 1.5배 밑으로) 바뀜으로 본다 —
    그 안이면 상한을 올린 값(published_max)으로 놓고 잰다. 모집에는 적용하지 않는다.
    ValueError·TypeError·KeyError·PageTooLarge를 낼 수 있다."""
    if module == "recruit_page":
        from app.attendee import recruit
        return recruit.build_body(event, folder, inputs, settings, inputs.status)    # type: ignore[arg-type]
    if count is None:
        count = roster_count(folder)
    body = build_body(module, event, folder, inputs, settings, inputs.status, count=count)
    if not inputs.max_responses and published_max and (count or 0) * 3 <= published_max * 2:
        body = {**body, "settings": {**body["settings"], "max": published_max}}
    return body


def imported_count(module: str, folder: Path) -> int:
    try:
        if module == "esign":
            from app.attendee import esign
            return len(esign.representatives(esign.load_records(folder)))
        from app.attendee import survey as sv
        return sum(1 for r in sv.read_responses(folder).responses if r.source == "webapp")
    except Exception:   # noqa: BLE001 — 화면 숫자 하나 때문에 화면이 막히지 않게
        return 0


def build_view(module: str, event: Event, folder: Path, settings: AttendeePageSettings, *,
               now: datetime | None = None, running_job: str | None = None) -> AttendeePageView:
    check_module(module)
    now = now or now_kst()
    inputs = read_inputs(folder, module, strict=False)
    if not inputs_path(folder, module).exists():
        inputs = default_inputs(module, event)
    meta = read_meta(folder, module)
    count = roster_count(folder)
    findings = module_findings(module, event, folder, inputs, settings, now=now, count=count, with_records=True)
    gate = publish_gate(module_findings(module, event, folder, inputs, settings, now=now, count=count), inputs)
    links = tokens.public_links(settings.webapp_url, inputs, module)
    if module == "esign" and isinstance(inputs, EsignInputs) and not inputs.kiosk:
        links.pop("kiosk", None)
    if module == "esign" and isinstance(inputs, EsignInputs) and not inputs.shared_qr:
        links.pop("sign", None)
    if meta.last_purge_error:
        findings.append(Finding(level="주의", kind="웹 앱",
                                message="가져온 뒤 구글 쪽 원본을 지우지 못했습니다. [구글 쪽 지우기]를 다시 누르세요."))
    if (uf := unconfirmed_finding(meta)) is not None:
        findings.append(uf)
    if meta.remote_count:
        pb = page_config.purge_by(module, event, inputs)
        if pb is not None and pb < now:
            findings.append(Finding(level="오류", kind="국외 보관", message="고지한 보관 기한이 지났습니다 — 구글 쪽 응답을 지우세요."))
    from app import changes as ch   # 바뀜 항목 — 행사 화면 카드(changes_all)와 같은 판정(changes/pages.py)
    changes = ch.changes(event, folder, module)
    return AttendeePageView(
        module=module, inputs=inputs.model_dump(mode="json"), status=inputs.status, links=links,
        remote_count=meta.remote_count, imported=imported_count(module, folder), last_pulled_at=meta.last_pulled_at,
        published_at=meta.published_at, changes=changes, publish_gate=gate,
        findings=findings, running_job=running_job)


def publish_gate(gate_findings: list[Finding], inputs: PageCommon) -> str | None:
    """[다시 올리기](상태 그대로 다시 보냄)가 공개 관문(page_config.ensure_publishable)에 걸리면 첫 오류 문구. 올린
    페이지(test·open)만 — draft·closed는 바뀜 항목이 없어 띠가 없다. publish가 보는 것과 같은 검사(관문 목록)다."""
    if inputs.status not in ("test", "open"):
        return None
    return next((f.message for f in gate_findings if f.level == "오류"), None)


def remote_summary(folder: Path) -> dict[str, int | None]:
    """개인정보 화면 '구글 쪽 남은 응답'(마지막으로 본 값, 모듈별). 페이지를 올린 적 없는 모듈은 넣지 않는다."""
    out: dict[str, int | None] = {}
    for module in ATTENDEE_PAGE_INPUTS:
        if ATTENDEE_PAGE_KIND[module] not in RESPONSE_PAGE_KINDS:     # 행사 소개(info)는 응답이 없다
            continue
        p = module_dir(folder, module) / "inputs.json"
        try:
            page_id = json.loads(p.read_text(encoding="utf-8")).get("page_id")
        except (OSError, ValueError, AttributeError):
            continue
        if not page_id:
            continue
        try:
            m = RecruitMeta.model_validate_json(meta_path(folder, module).read_text(encoding="utf-8"))
            out[module] = m.remote_count
        except (OSError, ValueError, ValidationError):
            out[module] = None
    return out
