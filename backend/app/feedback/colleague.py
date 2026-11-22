"""요청 탭(동료 PC) 서비스(docs/stage7-design.md 3-3-2·3-3-3·3-3-7, S8·S9·S14·S17).

- 연결: '요청 받는 곳 코드' → 토큰은 보안 저장소 `frsubmit:default`, 주소·라벨은 `Settings.feature_requests`.
- 보내기: 보내기 전 검사(`precheck.check`)를 다시 돌려 **미리보기와 같은 글**을 `op=submit`으로 보낸다. `sid`가 같으면
  요청함이 같은 `fr_id`를 돌려주므로(시간 초과 뒤 다시 보내기) `sent.json`에 두 번 넣지 않는다.
- 상태 보기: 탭을 열 때·[새로 고침] 때만 `op=status`(그 토큰 라벨의 행만, 원문 없음)로 상태·관리자 답을 합친다.
- 파일로 내보내기: 요청함이 없거나 학교망이 막힐 때. 같은 검사를 지난 글만 `기능요청_<YYYYMMDD>_<라벨>.uoufr.json`으로.
- [AI로 정리](1.8): 보내는 글은 정리본 + 원문 봉투(organize.compose). 요청함 `text` 칸 하나에 담아 스크립트는 그대로.
  파일은 정리본이 들면 schema_version 2(항목에 envelope 2), 아니면 1.
"""
from __future__ import annotations

import json
import secrets as pysecrets
from datetime import date, datetime, timezone
from pathlib import Path
from typing import get_args

from pydantic import BaseModel, ValidationError

from app import secrets as secret_store
from app import settings as settings_mod
from app.attendee import gas_client as gc
from app.contracts import FR_ID_RE, FRStatus, SentRequest, Settings
from app.feedback import connect as code_mod
from app.feedback import gas as frgas
from app.feedback import organize as og
from app.feedback import paths
from app.feedback import precheck as pc

SENT_FILE = "sent.json"
FILE_SCHEMA = "uoufr"
FILE_SCHEMA_VERSION = 1             # 정리본 없는 봉투. 정리본이 들면 organize.ENVELOPE_VERSION(2)
FILE_SCHEMA_VERSIONS = (1, 2)       # 받는 쪽(inbox.import_file)이 읽는 판
FILE_SUFFIX = ".uoufr.json"
SENT_MAX = 500


class PrecheckFailed(Exception):
    """보내기 전 검사에 걸림(막음 422 / 경고 미확인 409). view에 위치가 있다."""

    def __init__(self, view: pc.CheckView):
        self.view = view
        self.status = 422 if view.blocked else 409
        self.code = "precheck" if view.blocked else "precheck_confirm"
        msg = ("보내기 전 검사에 걸린 곳이 있어 보내지 않았습니다. 표시된 곳을 고치세요."
               if view.blocked else "확인이 필요한 곳이 있습니다. 미리보기를 확인한 뒤 다시 보내세요.")
        super().__init__(msg)
        self.message = msg


class ConnectionView(BaseModel):
    connected: bool                 # 주소·라벨·토큰이 모두 있음
    label: str | None = None
    url_kind: str = "none"          # gas_client.classify_url — 주소 자체는 비밀이 아니지만 화면에 글로만 보인다
    token_saved: bool = False
    token_error: str | None = None


class SubmitResult(BaseModel):
    fr_id: str
    at: datetime
    dup: bool = False
    text: str                       # 실제로 보낸 글(미리보기와 같다)
    sent: list[SentRequest]


class RefreshResult(BaseModel):
    sent: list[SentRequest]
    refreshed: bool = False
    error: str | None = None
    error_code: str | None = None


class FileExport(BaseModel):
    filename: str
    content: str


# ---- sent.json ---------------------------------------------------------------------------------

def sent_path(cfg: Path) -> Path:
    return paths.sent_dir(cfg) / SENT_FILE


def read_sent(cfg: Path) -> list[SentRequest]:
    raw = paths.read_json(sent_path(cfg), [])
    if not isinstance(raw, list):
        raise ValueError("sent.json 형식이 아닙니다.")
    out = []
    for x in raw:
        try:
            out.append(SentRequest.model_validate(x))
        except ValidationError:
            continue
    return out


def write_sent(cfg: Path, items: list[SentRequest]) -> None:
    items = sorted(items, key=lambda s: s.at, reverse=True)[:SENT_MAX]
    paths.write_json(sent_path(cfg), [s.model_dump(mode="json") for s in items])


# ---- 연결 ----------------------------------------------------------------------------------------

def connection(settings: Settings) -> ConnectionView:
    fr = settings.feature_requests
    try:
        saved = secret_store.has_secret(secret_store.frsubmit_key())
        err = None
    except secret_store.SecretStoreError as e:
        saved, err = False, str(e)
    kind = gc.classify_url(fr.inbox_url)
    return ConnectionView(connected=bool(saved and kind in ("exec", "workspace") and fr.label), label=fr.label,
                          url_kind=kind, token_saved=saved, token_error=err)


def connect(cfg: Path, code: str) -> Settings:
    """코드 → 보안 저장소·설정. 형식이 틀리면 CodeError(문구에 코드 없음). 다른 연결이 있으면 바꾼다."""
    ic = code_mod.decode(code)
    secret_store.set_secret(secret_store.frsubmit_key(), ic.token)
    s = settings_mod.load(cfg)
    fr = s.feature_requests.model_copy(update={"inbox_url": ic.url, "label": ic.label})
    s = s.model_copy(update={"feature_requests": fr})
    settings_mod.save(s, cfg)
    return s


def disconnect(cfg: Path) -> Settings:
    secret_store.delete_secret(secret_store.frsubmit_key())
    s = settings_mod.load(cfg)
    fr = s.feature_requests.model_copy(update={"inbox_url": None, "label": None})
    s = s.model_copy(update={"feature_requests": fr})
    settings_mod.save(s, cfg)
    return s


def client(settings: Settings, transport=None) -> gc.GasClient:
    url = settings.feature_requests.inbox_url
    if gc.classify_url(url) not in ("exec", "workspace") or not settings.feature_requests.label:
        raise frgas.COLLEAGUE_PROFILE.err("key", frgas.COLLEAGUE_PROFILE.missing_secret_message)
    try:
        token = secret_store.get_secret(secret_store.frsubmit_key())
    except secret_store.SecretStoreError as e:
        raise frgas.COLLEAGUE_PROFILE.err("key", str(e)) from e
    if not token:
        raise frgas.COLLEAGUE_PROFILE.err("key", frgas.COLLEAGUE_PROFILE.missing_secret_message)
    return frgas.colleague_client(url, token, transport=transport)


# ---- 보내기 -------------------------------------------------------------------------------------------

def _req_payload(view: pc.CheckView, draft: pc.DraftIn) -> dict:
    req: dict = {"kind_user": pc.kind_of(draft), "text": view.text, "app_version": pc.app_version()}
    hint = pc.valid_module_hint(draft.module_hint)
    if hint:
        req["module_hint"] = hint
    if view.context is not None:
        req["context"] = view.context.model_dump(mode="json")
    return req


def _parse_at(v) -> datetime:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def submit(cfg: Path, settings: Settings, draft: pc.DraftIn, *, transport=None) -> SubmitResult:
    view = pc.check(draft, settings)
    if not view.ok:
        raise PrecheckFailed(view)
    if draft.sid is not None and not pc.SID_RE.fullmatch(draft.sid):
        raise ValueError("다시 보내기 번호 형식이 아닙니다.")
    sid = draft.sid or ("s" + pysecrets.token_urlsafe(16))
    gas = client(settings, transport)
    res = gas.request("submit", {"sid": sid, "req": _req_payload(view, draft)})
    fr_id = res.get("fr_id")
    if not isinstance(fr_id, str) or not FR_ID_RE.fullmatch(fr_id):
        raise frgas.COLLEAGUE_PROFILE.fail("요청함 응답 형식이 아닙니다(fr_id).")
    at = _parse_at(res.get("at"))
    with paths.lock_for(paths.sent_dir(cfg)):
        items = read_sent(cfg)
        if not any(s.fr_id == fr_id for s in items):
            items.append(SentRequest(fr_id=fr_id, at=at, text=view.text, kind_user=pc.kind_of(draft)))
            write_sent(cfg, items)
        items = read_sent(cfg)
    return SubmitResult(fr_id=fr_id, at=at, dup=bool(res.get("dup")), text=view.text, sent=items)


_STATUSES = set(get_args(FRStatus))


def refresh(cfg: Path, settings: Settings, *, transport=None) -> RefreshResult:
    """op=status로 상태·답을 합친다. 실패해도 목록은 보인다(오류 문구만)."""
    with paths.lock_for(paths.sent_dir(cfg)):
        items = read_sent(cfg)
    if not items:
        return RefreshResult(sent=[], refreshed=False)
    try:
        gas = client(settings, transport)
        res = gas.request("status", {"fr_ids": [s.fr_id for s in items][:frgas.STATUS_MAX]})
    except gc.GasError as e:
        return RefreshResult(sent=items, error=e.message, error_code=e.code)
    got = {}
    for it in res.get("items") or []:
        if not isinstance(it, dict) or not FR_ID_RE.fullmatch(str(it.get("fr_id", ""))):
            continue
        if it.get("status") not in _STATUSES:
            continue
        got[it["fr_id"]] = it
    with paths.lock_for(paths.sent_dir(cfg)):
        items = read_sent(cfg)
        out = []
        for s in items:
            it = got.get(s.fr_id)
            if it is not None:
                upd = _parse_at(it["updated_at"]) if it.get("updated_at") else s.updated_at
                s = s.model_copy(update={"status": it["status"], "reply": str(it.get("reply") or "")[:1000],
                                         "updated_at": upd})
            out.append(s)
        write_sent(cfg, out)
        out = read_sent(cfg)
    return RefreshResult(sent=out, refreshed=True)


# ---- 파일로 내보내기 ------------------------------------------------------------------------------------

def export_file(settings: Settings, draft: pc.DraftIn, *, today: date, now: datetime | None = None) -> FileExport:
    """같은 검사를 지난 글만 파일로. 라벨이 없으면(아직 연결 전) 'nolabel'. fr_id는 이 파일에서 만든 무작위 22자 —
    관리자가 같은 파일을 두 번 가져와도 한 건이 된다."""
    view = pc.check(draft, settings)
    if not view.ok:
        raise PrecheckFailed(view)
    label = settings.feature_requests.label or "nolabel"
    item = {"fr_id": pysecrets.token_urlsafe(16)[:22], "at": (now or datetime.now(timezone.utc)).isoformat(),
            "kind_user": pc.kind_of(draft), "module_hint": pc.valid_module_hint(draft.module_hint), "text": view.text,
            "context": view.context.model_dump(mode="json") if view.context else None,
            "app_version": pc.app_version()}
    # 정리본이 든 봉투만 판 2 — 정리 없이 보낸 파일은 옛 관리자 앱도 그대로 읽는다(판 1)
    version = og.envelope_version(view.text)
    if version >= og.ENVELOPE_VERSION:
        item["envelope"] = og.ENVELOPE_VERSION
    body = {"schema": FILE_SCHEMA, "schema_version": version, "label": label, "requests": [item]}
    name = f"기능요청_{today:%Y%m%d}_{label}{FILE_SUFFIX}"
    return FileExport(filename=name, content=json.dumps(body, ensure_ascii=False, indent=2))

