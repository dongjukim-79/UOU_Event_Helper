"""요청함(관리자) API(docs/stage7-design.md 6-2, 2-6·3-3-4~3-3-7, S9·S12~S16·S19). main.py 등록은 통합 갈래가 한다.

| GET    /api/requests/admin/check                       | 관리 열쇠 유무·주소 형식·요청함 ping(판·code_sha)·'확인 전 — 고지로 운영' |
| GET    /api/requests/admin/script                      | 요청함 스크립트 원문(비밀 없음) |
| POST   /api/requests/admin/key                         | 새 관리 열쇠 → frinbox:default, 응답에 한 번만(no-store). 있으면 {rotate:true} → op=rotate |
| POST   /api/requests/admin/key/import                  | 기존 열쇠 넣기({key, replace}) → 형식 → (주소 있으면) ping으로 확인 → 저장. 응답에 열쇠 없음 |
| PUT    /api/requests/admin/settings                    | inbox_admin_url·issue_repo·show_admin |
| GET·POST /api/requests/admin/colleagues                | 동료 목록 / 동료 코드 만들기(op=tokens add, 해시만) — 코드는 응답에 한 번만(no-store) |
| DELETE /api/requests/admin/colleagues/{label}          | 그 동료만 끊기(op=tokens revoke) |
| POST   /api/requests/admin/pull                        | 웹 앱 가져오기(op=export → 검사 → 로컬 → op=clear) |
| POST   /api/requests/admin/import-file                 | `.uoufr.json` 가져오기({content, label} — 라벨은 관리자가 고른 동료) |
| POST   /api/requests/admin/analyze                     | 202 JobView(kind feedback, @global) — 온프레미스만, {cluster, fr_ids, redo} |
| GET    /api/requests/admin/report                      | 분석 보고서 표(코드가 짓는다) |
| PATCH  /api/requests/admin/items/{fr_id}               | 상태·답(게이트) 저장 → 그 자리에서 op=reply(실패하면 reply_pushed=false) · 이슈 번호·요약 고침 |
| POST   /api/requests/admin/push-status                 | 보내지 못한 상태만 다시 보내기 |
| PATCH  /api/requests/admin/groups/{gid}                | (묶기를 돌렸을 때) 확인·제목·결정·이슈 번호·합치기·나누기 |
| GET    /api/requests/admin/items/{fr_id}/issue-draft   | 채택한 요청의 이슈 초안(게이트 결과 포함) |
| GET    /api/requests/admin/groups/{gid}/issue-draft    | 채택한 묶음의 이슈 초안 |
| POST   /api/requests/admin/issue-draft/{id}/check      | [복사]·[브라우저로 열기] 직전 게이트(관리자가 고친 제목·본문) |
| POST   /api/requests/admin/issue-draft/{id}/save-files | 제목·본문 파일 저장(다운로드 폴더) + 고정 문자열 gh 명령 |
| GET    /api/requests/admin/box-export                  | 보관함 이전 파일(.uoufrbox.zip, 열쇠 없음) |
| POST   /api/requests/admin/box-import                  | 보관함 이전 파일 가져오기(본문 = zip 바이트, ?replace=1) |

`feature_inbox`가 열렸을 때만(404). **관리자 = 관리 열쇠가 이 PC 보안 저장소에 있는 사람**(S15): check·script·key·
settings 밖의 경로는 열쇠가 없으면 409 `inbox_key`. '관리자 화면 보기' 스위치는 경계가 아니다.
"""
from __future__ import annotations

import asyncio
import re
import secrets as pysecrets
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import secrets as secret_store
from app import settings as settings_mod
from app.api.deps import ApiError, config_dir, load_settings, today
from app.attendee import gas_client as gc
from app.contracts import FR_LABEL_RE, FRGroup, FRInboxRecord, FRStatus, FeatureRequestSettings, JobView, Settings
from app.feedback import analyze as an
from app.feedback import connect as code_mod
from app.feedback import gas as frgas
from app.feedback import inbox as ib
from app.feedback import issue as iss
from app.feedback import precheck as pc
from app.feedback import report as rp
from app.feedback import textcheck as tc
from app.feedback.api import gas_error, transport
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.modules import registry
from app.privacy import GLOBAL_EVENT_ID

router = APIRouter(prefix="/api/requests/admin", tags=["feature-inbox"])
MODULE = "feature_inbox"
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
NO_STORE = {"Cache-Control": "no-store"}
ROTATE_NOTE = ("요청함 관리 열쇠를 바꿨습니다. 새 열쇠는 이 화면에서 한 번만 보입니다 — 다른 PC에서 관리자 일을 하려면 복사해 "
               "[기존 열쇠 넣기]로 옮기세요. 동료의 요청 받는 곳 코드는 그대로 씁니다.")


# ---- 공통 ---------------------------------------------------------------------------------------------

def _require() -> None:
    registry.require_enabled(MODULE, "요청함 모듈이 아직 열리지 않았습니다.")


def _key() -> str:
    """관리 열쇠(없으면 409 inbox_key — 이것이 관리자 판정이다, S15)."""
    try:
        key = secret_store.get_secret(secret_store.frinbox_key())
    except secret_store.SecretStoreError as e:
        raise ApiError(409, "inbox_key", str(e)) from e
    if not key:
        raise ApiError(409, "inbox_key", "이 PC에 요청함 관리 열쇠가 없습니다. 관리자 PC에서만 쓰는 화면입니다 — 관리자가 될 "
                                         "사람은 요청함 설치 안내를 따라 열쇠를 만들거나 넣으세요.")
    return key


def _require_admin() -> None:
    _require()
    _key()


def _client(request: Request, s: Settings | None = None) -> gc.GasClient:
    key = _key()
    s = s or load_settings(request)
    url = s.feature_requests.inbox_admin_url
    if gc.classify_url(url) not in ("exec", "workspace"):
        raise ApiError(409, "inbox_url", "요청함 주소(…/exec)를 요청함 설정에 먼저 넣으세요.")
    return frgas.admin_client(url, key, transport=transport(request))


def _store(request: Request) -> ib.InboxStore:
    return ib.InboxStore(config_dir(request))


def _inbox_error(e: ib.InboxError) -> ApiError:
    return ApiError(e.status, e.code, e.message)


def _module_ids() -> set[str]:
    return {m.id for m in registry.all_modules()}


def _gate_ctx(store: ib.InboxStore, s: Settings) -> iss.GateContext:
    recs = store.records()
    cols = store.colleagues()
    labels = {c.label for c in cols} | {r.label for r in recs}
    urls = [u for u in (s.feature_requests.inbox_admin_url, s.feature_requests.inbox_url) if u]
    return iss.GateContext(labels=labels, colleague_names=[c.name for c in cols], pc_names=pc.pc_names(s),
                           event_titles=pc.pc_event_titles(s), originals={r.fr_id: r.text for r in recs},
                           inbox_urls=urls)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- 점검·스크립트·열쇠·설정 -------------------------------------------------------------------------

class AdminCheck(BaseModel):
    key_saved: bool
    key_error: str | None = None
    url_kind: str = "none"
    reachable: bool | None = None
    version_ok: bool | None = None
    script_version: int | None = None
    expected_version: int = frgas.SCRIPT_VERSION
    code_sha_ok: bool | None = None
    trigger: bool | None = None
    rows: int | None = None
    error: str | None = None
    error_code: str | None = None
    consent_state: str = pc.CONSENT_STATE
    show_admin: bool = False
    issue_repo: str | None = None
    ai_available: bool = False


@router.get("/check", response_model=AdminCheck)
async def admin_check(request: Request) -> AdminCheck:
    _require()
    s = load_settings(request)
    fr = s.feature_requests
    out = AdminCheck(key_saved=False, url_kind=gc.classify_url(fr.inbox_admin_url), show_admin=fr.show_admin,
                     issue_repo=fr.issue_repo, ai_available=an.onprem_available(s))
    try:
        key = secret_store.get_secret(secret_store.frinbox_key())
    except secret_store.SecretStoreError as e:
        out.key_error = str(e)
        return out
    out.key_saved = bool(key)
    if not key or out.url_kind not in ("exec", "workspace"):
        return out
    try:
        ping = await asyncio.to_thread(
            frgas.admin_client(fr.inbox_admin_url, key, transport=transport(request)).request, "ping")
    except gc.GasError as e:
        out.reachable = e.access != "error" if e.access else False
        out.error, out.error_code = e.message, e.code
        return out
    out.reachable = True
    if ping.get("app") != frgas.APP_NAME:
        out.error, out.error_code = ("이 주소는 요청함이 아닙니다(참석자 페이지 웹 앱 주소를 넣었는지 확인하세요).",
                                     "frinbox_version")
        out.version_ok = False
        return out
    sv = ping.get("script_version")
    out.script_version = sv if isinstance(sv, int) else None
    out.code_sha_ok = ping.get("code_sha") == frgas.CODE_SHA
    out.version_ok = out.script_version == frgas.SCRIPT_VERSION and bool(out.code_sha_ok)
    if not out.version_ok:
        out.error, out.error_code = "요청함 스크립트 갱신 필요 — [스크립트 복사]로 새 원본을 붙여 넣고 다시 배포하세요.", \
            "frinbox_version"
    out.trigger = ping.get("trigger") if isinstance(ping.get("trigger"), bool) else None
    out.rows = ping.get("rows") if isinstance(ping.get("rows"), int) else None
    return out


class ScriptView(BaseModel):
    files: dict[str, str]
    script_version: int
    code_sha: str | None


@router.get("/script", response_model=ScriptView)
def script() -> ScriptView:
    _require()
    return ScriptView(files=frgas.script_files(), script_version=frgas.SCRIPT_VERSION, code_sha=frgas.CODE_SHA)


class NewKeyBody(BaseModel):
    rotate: bool = False


class NewKeyView(BaseModel):
    key: str
    rotated: bool
    message: str


@router.post("/key", response_model=NewKeyView)
async def new_key(request: Request, body: NewKeyBody | None = None):
    _require()
    rotate = bool(body and body.rotate)
    existing = secret_store.get_secret(secret_store.frinbox_key())
    if existing and not rotate:
        raise ApiError(409, "inbox_key_exists", "요청함 관리 열쇠가 이미 있습니다. 바꾸려면 회전을 확인하세요(요청함의 열쇠도 "
                                                "함께 바뀝니다).")
    key = frgas.new_admin_key()
    if existing:
        # 회전: 요청함 스크립트 속성 ADMIN_KEY를 op=rotate로 먼저 바꾼다 — 실패하면 옛 열쇠를 그대로 둔다
        client = _client(request)
        try:
            res = await asyncio.to_thread(client.request, "rotate", {"new_key": key})
        except gc.GasError as e:
            raise gas_error(e) from e
        if res.get("rotated") is not True:
            raise ApiError(502, "frinbox", "요청함이 열쇠 바꾸기를 확인하지 않아 바꾸지 않았습니다.")
        msg = ROTATE_NOTE
    else:
        msg = ("새 요청함 관리 열쇠를 보안 저장소에 넣었습니다. 이 화면에서 한 번만 보입니다 — 복사해 요청함 Apps Script "
               "'프로젝트 설정 → 스크립트 속성 ADMIN_KEY'에 붙여 넣으세요.")
    secret_store.set_secret(secret_store.frinbox_key(), key)
    return JSONResponse(content=NewKeyView(key=key, rotated=bool(existing), message=msg).model_dump(), headers=NO_STORE)


class ImportKeyBody(BaseModel):
    key: str = ""                   # 모델 제약 없음 — 검증 오류 문구로 값이 새지 않게 직접 본다
    replace: bool = False


class ImportKeyView(BaseModel):
    saved: bool
    checked: bool                   # 요청함 ping으로 확인했는지(주소가 없으면 형식만)
    message: str = ""


@router.post("/key/import", response_model=ImportKeyView)
async def import_key(request: Request, body: ImportKeyBody) -> ImportKeyView:
    _require()
    value = (body.key or "").strip()
    if not KEY_RE.fullmatch(value):
        raise ApiError(422, "invalid", "관리 열쇠 형식이 아닙니다(영문·숫자·-·_ 32자 이상). 스크립트 속성 ADMIN_KEY 값을 그대로 넣으세요.")
    existing = secret_store.get_secret(secret_store.frinbox_key())
    if existing and existing != value and not body.replace:
        raise ApiError(409, "inbox_key_exists", "요청함 관리 열쇠가 이미 저장돼 있습니다. 다른 값으로 바꾸려면 확인하세요.")
    s = load_settings(request)
    url = s.feature_requests.inbox_admin_url
    checked = False
    if gc.classify_url(url) in ("exec", "workspace"):
        try:
            await asyncio.to_thread(frgas.admin_client(url, value, transport=transport(request)).request, "ping")
            checked = True
        except gc.GasError as e:
            if e.code == "frinbox_key":
                return ImportKeyView(saved=False, checked=True, message=e.message)
            return ImportKeyView(saved=False, checked=False, message=e.message)
    secret_store.set_secret(secret_store.frinbox_key(), value)
    return ImportKeyView(saved=True, checked=checked,
                         message="" if checked else "요청함 주소가 없어 형식만 확인했습니다. 주소를 넣은 뒤 [연결 시험]을 하세요.")


class AdminSettingsBody(BaseModel):
    inbox_admin_url: str | None = None
    issue_repo: str | None = None
    show_admin: bool | None = None


@router.put("/settings", response_model=FeatureRequestSettings)
def put_settings(request: Request, body: AdminSettingsBody) -> FeatureRequestSettings:
    _require()
    s = load_settings(request)
    fr = s.feature_requests
    upd: dict = {}
    if body.inbox_admin_url is not None:
        try:
            upd["inbox_admin_url"] = gc.normalize_exec_url(body.inbox_admin_url)
        except ValueError as e:
            raise ApiError(422, "invalid", str(e).replace("웹 앱", "요청함")) from e
    if body.issue_repo is not None:
        repo = body.issue_repo.strip() or None
        if repo is not None and not iss.REPO_RE.fullmatch(repo):
            raise ApiError(422, "invalid", "저장소 이름은 'owner/repo' 꼴(영문·숫자·-·_·.)로 넣으세요.")
        upd["issue_repo"] = repo
    if body.show_admin is not None:
        upd["show_admin"] = body.show_admin
    fr = fr.model_copy(update=upd)
    settings_mod.save(s.model_copy(update={"feature_requests": fr}), config_dir(request))
    return fr


# ---- 동료 ------------------------------------------------------------------------------------------------

class ColleagueView(BaseModel):
    label: str
    name: str
    created_at: datetime
    revoked_at: datetime | None = None
    file_only: bool = False
    requests: int = 0


class NewColleagueBody(BaseModel):
    name: str = Field(max_length=200)
    label: str | None = None        # 비우면 다음 cNN. 관리자 자신은 'admin'
    replace: bool = False           # 같은 라벨에 새 토큰(옛 토큰 폐기 — 코드를 잃었을 때)
    connect_self: bool = False      # 이 PC 요청 탭에 바로 연결(관리자 자신의 'admin' 코드) — 코드를 응답에 싣지 않음
    file_only: bool = False         # 코드 없이 등록(파일로만 받는 동료) — 요청함 주소·웹 앱 호출 없이 이 PC에만 적는다


class NewColleagueView(BaseModel):
    colleague: ColleagueView
    code: str | None = None         # 한 번만 보이는 요청 받는 곳 코드(메신저·메일로 전달)
    connected_self: bool = False
    message: str = ""


@router.get("/colleagues", response_model=list[ColleagueView])
def list_colleagues(request: Request) -> list[ColleagueView]:
    _require_admin()
    store = _store(request)
    try:
        cols = store.colleagues()
        counts: dict[str, int] = {}
        for r in store.records():
            counts[r.label] = counts.get(r.label, 0) + 1
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    return [ColleagueView(**c.model_dump(), requests=counts.get(c.label, 0)) for c in cols]


@router.post("/colleagues", response_model=NewColleagueView)
async def add_colleague(request: Request, body: NewColleagueBody):
    _require_admin()
    s = load_settings(request)
    store = _store(request)
    try:
        name = ib.clean_name(body.name)
        cols = store.colleagues()
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    label = body.label or ib.next_label(cols)
    if not FR_LABEL_RE.fullmatch(label):
        raise ApiError(422, "invalid", "요청자 구분 번호는 'c01' 꼴이나 'admin'으로 넣으세요.")
    old = next((c for c in cols if c.label == label), None)
    if body.file_only:
        # 대체 경로(3-3-2): 요청함이 없거나 학교망이 막혀도 .uoufr.json을 받을 동료를 등록한다. 토큰·웹 앱 호출 없음
        if body.connect_self:
            raise ApiError(422, "invalid", "관리자 자신은 코드로 연결합니다. '코드 없이 등록'과 함께 고를 수 없습니다.")
        if old is not None:
            raise ApiError(409, "colleague_exists", "이미 있는 요청자 구분 번호입니다.")
        c = ib.Colleague(label=label, name=name, created_at=_now(), file_only=True)
        with store.lock:
            cols = [x for x in store.colleagues() if x.label != label] + [c]
            store.write_colleagues(sorted(cols, key=lambda x: x.label))
        out = NewColleagueView(colleague=ColleagueView(**c.model_dump()),
                               message="코드 없이 등록했습니다. 그 동료가 보낸 파일을 [파일로 가져오기]에서 이 번호로 가져오세요.")
        return JSONResponse(content=out.model_dump(mode="json"), headers=NO_STORE)
    client = _client(request, s)
    if old is not None and not body.replace:
        raise ApiError(409, "colleague_exists", "이미 있는 요청자 구분 번호입니다. 그 동료의 코드를 새로 만들려면 바꾸기를 확인하세요"
                                                "(옛 코드는 끊깁니다).")
    token = frgas.new_submit_token()
    try:
        res = await asyncio.to_thread(client.request, "tokens", {"action": "add", "label": label,
                                                                 "token_sha": frgas.token_hash(token),
                                                                 "replace": bool(body.replace)})
    except gc.GasError as e:
        if e.server_code == "exists":
            raise ApiError(409, "colleague_exists", "요청함에 이미 그 번호의 토큰이 있습니다. 바꾸려면 바꾸기를 확인하세요.") from e
        raise gas_error(e) from e
    if res.get("ok") is not True:
        raise ApiError(502, "frinbox", "요청함이 동료 토큰 등록을 확인하지 않았습니다.")
    now = _now()
    c = ib.Colleague(label=label, name=name, created_at=now)
    with store.lock:
        cols = [x for x in store.colleagues() if x.label != label] + [c]
        store.write_colleagues(sorted(cols, key=lambda x: x.label))
    url = s.feature_requests.inbox_admin_url
    code = code_mod.encode(url, token, label)
    view = ColleagueView(**c.model_dump())
    if body.connect_self:
        from app.feedback import colleague as colmod
        colmod.connect(config_dir(request), code)
        out = NewColleagueView(colleague=view, connected_self=True,
                               message="이 PC 요청 탭에 연결했습니다. 관리자 자신의 요청도 동료와 같은 길로 보냅니다.")
    else:
        out = NewColleagueView(colleague=view, code=code,
                               message="요청 받는 곳 코드는 이 화면에서 한 번만 보입니다. 메신저·메일로 그 동료에게만 보내세요.")
    return JSONResponse(content=out.model_dump(mode="json"), headers=NO_STORE)


@router.delete("/colleagues/{label}", response_model=ColleagueView)
async def revoke_colleague(request: Request, label: str) -> ColleagueView:
    _require_admin()
    if not FR_LABEL_RE.fullmatch(label):
        raise ApiError(404, "not_found", "없는 동료입니다.")
    store = _store(request)
    cols = store.colleagues()
    c = next((x for x in cols if x.label == label), None)
    if c is None:
        raise ApiError(404, "not_found", "없는 동료입니다.")
    if not c.file_only:              # 코드 없이 등록한 동료는 요청함에 토큰이 없다 — 이 PC 기록만 끊는다
        client = _client(request)
        try:
            await asyncio.to_thread(client.request, "tokens", {"action": "revoke", "label": label})
        except gc.GasError as e:
            raise gas_error(e) from e
    c = c.model_copy(update={"revoked_at": c.revoked_at or _now()})
    with store.lock:
        store.write_colleagues([c if x.label == label else x for x in store.colleagues()])
    return ColleagueView(**c.model_dump())


# ---- 가져오기 ---------------------------------------------------------------------------------------------

@router.post("/pull", response_model=ib.PullResult)
async def pull(request: Request) -> ib.PullResult:
    _require_admin()
    client = _client(request)
    try:
        return await asyncio.to_thread(ib.pull, _store(request), client, _module_ids())
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    except gc.GasError as e:
        raise gas_error(e) from e


class ImportFileBody(BaseModel):
    content: str = Field(max_length=ib.FILE_MAX_BYTES)
    label: str


@router.post("/import-file", response_model=ib.ImportResult)
def import_file(request: Request, body: ImportFileBody) -> ib.ImportResult:
    _require_admin()
    try:
        return ib.import_file(_store(request), body.content, body.label, _module_ids())
    except ib.InboxError as e:
        raise _inbox_error(e) from e


# ---- 분석 --------------------------------------------------------------------------------------------------

class AnalyzeBody(BaseModel):
    cluster: bool = False
    fr_ids: list[str] | None = Field(default=None, max_length=1000)
    redo: bool = False


@router.post("/analyze", status_code=202, response_model=JobView)
async def analyze(request: Request, body: AnalyzeBody | None = None) -> JobView:
    _require_admin()
    body = body or AnalyzeBody()
    s = load_settings(request)
    try:
        provider = an.resolve_onprem(s)
    except an.AnalyzeError as e:
        raise ApiError(e.status, e.code, e.message) from e
    store = _store(request)
    try:
        recs = an.targets(store, body.fr_ids, body.redo)
        cols = store.colleagues()
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    if not recs and not body.cluster:
        raise ApiError(422, "invalid", "분석할 요청이 없습니다(이미 분석했거나 원문이 비었습니다).")
    labels = sorted({c.label for c in cols} | {r.label for r in store.records()})
    md = an.MaskDict(names=pc.pc_names(s) + [c.name for c in cols] + ([s.profile.name] if s.profile.name else []),
                     titles=pc.pc_event_titles(s))
    modules = [(m.id, m.name) for m in registry.all_modules()]
    m = get_manager(request)

    async def body_fn(ctx):
        return await an.run_job(ctx, store=store, settings=s, recs=recs, md=md, modules=modules, labels=labels,
                                cluster=body.cluster, queue=m.queue)

    try:
        return m.submit(GLOBAL_EVENT_ID, MODULE, body_fn, provider=provider, kind="feedback",
                        initial_state="drafting", step=f"0/{len(recs)} 분석", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/report", response_model=rp.ReportView)
def report(request: Request) -> rp.ReportView:
    _require_admin()
    s = load_settings(request)
    try:
        view = rp.build(_store(request), ai_available=an.onprem_available(s),
                        module_stage={m.id: m.stage for m in registry.all_modules()})
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    try:
        view.running_job = get_manager(request).running(GLOBAL_EVENT_ID, MODULE)
    except Exception:      # noqa: BLE001 — 작업 관리자가 없는 시험 앱: 진행 중 작업 없음
        view.running_job = None
    return view


# ---- 상태·답 ------------------------------------------------------------------------------------------------

class ItemPatch(BaseModel):
    status: FRStatus | None = None
    reply: str | None = Field(default=None, max_length=frgas.LIMITS["reply"])
    issue_no: int | None = Field(default=None, ge=1)
    clear_issue_no: bool = False
    summary_edit: str | None = Field(default=None, max_length=200)
    blocks_release: bool | None = None


class ItemSaved(BaseModel):
    record: FRInboxRecord
    pushed: bool
    push_error: str | None = None
    hits: list[tc.Hit] = Field(default_factory=list)


def _gate_response(hits: list[tc.Hit], message: str) -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": message, "code": "gate",
                                                  "hits": [h.model_dump(mode="json") for h in hits]})


@router.patch("/items/{fr_id}", response_model=ItemSaved)
async def patch_item(request: Request, fr_id: str, body: ItemPatch):
    _require_admin()
    s = load_settings(request)
    store = _store(request)
    try:
        rec = store.record(fr_id)
        if body.reply is not None:
            hits = iss.gate_reply(body.reply, rec, _gate_ctx(store, s))
            if hits:
                return _gate_response(hits, "답에 다른 요청의 글·요청자 번호·개인정보 형태가 있어 저장하지 않았습니다.")
        if body.summary_edit:
            # 요약 고침은 이슈 본문으로 간다 — 그 요청 자신의 원문 조각도 막는다(원문을 붙여 넣는 길, 3-3-6)
            hits = iss.scan(body.summary_edit, _gate_ctx(store, s), field_name="summary")
            if hits:
                return _gate_response(hits, "요약에 원문 조각·개인정보 형태가 있어 저장하지 않았습니다.")
        with store.lock:
            recs = store.records()
            rec = next(r for r in recs if r.fr_id == fr_id)
            new = ib.set_status(rec, body.status, body.reply, _now())
            store.write_records([new if r.fr_id == fr_id else r for r in recs])
            extras = store.items()
            ex = extras.get(fr_id, ib.ItemExtra())
            upd: dict = {}
            if body.issue_no is not None:
                upd["issue_no"] = body.issue_no
            if body.clear_issue_no:
                upd["issue_no"] = None
            if body.summary_edit is not None:
                upd["summary_edit"] = body.summary_edit.strip() or None
            if body.blocks_release is not None:
                upd["blocks_release"] = body.blocks_release
            if upd:
                extras[fr_id] = ex.model_copy(update=upd)
                store.write_items(extras)
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    pushed, err = False, None
    if ib.needs_push(new):
        try:
            client = _client(request, s)
            done, err = await asyncio.to_thread(ib.push, client, [new])
        except ApiError as e:
            done, err = set(), e.message
        if fr_id in done:
            ib.mark_pushed(store, done)
            pushed = True
        elif err is None:
            err = "요청함에 그 요청이 없습니다(이미 지워졌을 수 있음)."
        new = store.record(fr_id)
    elif new.source == "file":
        err = "파일로 받은 요청입니다 — 답은 메일로 보내세요."
    return ItemSaved(record=new, pushed=pushed, push_error=err and f"보내지 못함 — 다시 보내기 ({err})")


class PushResult(BaseModel):
    pushed: int
    left: int
    error: str | None = None


@router.post("/push-status", response_model=PushResult)
async def push_status(request: Request) -> PushResult:
    _require_admin()
    store = _store(request)
    todo = [r for r in store.records() if ib.needs_push(r)]
    if not todo:
        return PushResult(pushed=0, left=0)
    client = _client(request)
    done, err = await asyncio.to_thread(ib.push, client, todo)
    ib.mark_pushed(store, done)
    return PushResult(pushed=len(done), left=len(todo) - len(done), error=err)


# ---- 묶음 ---------------------------------------------------------------------------------------------------

class GroupPatch(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    confirmed: bool | None = None
    decision: str | None = None            # '채택'·'보류'·'범위 밖', ''이면 지움
    issue_no: int | None = Field(default=None, ge=1)
    clear_issue_no: bool = False
    merge_with: str | None = None          # 다른 묶음 id — 그 요청을 이 묶음으로
    split_out: list[str] | None = None     # 이 묶음에서 떼어 새 묶음으로


@router.patch("/groups/{gid}", response_model=list[rp.GroupRow])
def patch_group(request: Request, gid: str, body: GroupPatch) -> list[rp.GroupRow]:
    _require_admin()
    store = _store(request)
    with store.lock:
        gf = store.groups()
        g = next((x for x in gf.groups if x.id == gid), None)
        if g is None:
            raise ApiError(404, "not_found", "묶음을 찾을 수 없습니다.")
        groups = list(gf.groups)
        upd: dict = {}
        if body.title is not None:
            t = body.title.strip()
            if not t or iss.scan_line(t, "title"):
                raise ApiError(422, "invalid", "묶음 제목에 줄바꿈·제어문자·셸 메타문자를 넣을 수 없습니다.")
            upd["title"] = t
        if body.confirmed is not None:
            upd["confirmed"] = body.confirmed
        if body.decision is not None:
            if body.decision not in ("", "채택", "보류", "범위 밖"):
                raise ApiError(422, "invalid", "결정은 채택·보류·범위 밖 가운데 하나입니다.")
            upd["decision"] = body.decision or None
        if body.issue_no is not None:
            upd["issue_no"] = body.issue_no
        if body.clear_issue_no:
            upd["issue_no"] = None
        if body.merge_with:
            other = next((x for x in groups if x.id == body.merge_with and x.id != gid), None)
            if other is None:
                raise ApiError(404, "not_found", "합칠 묶음을 찾을 수 없습니다.")
            upd["member_ids"] = list(dict.fromkeys(g.member_ids + other.member_ids))
            upd["confirmed"] = False
            groups = [x for x in groups if x.id != other.id]
        new_groups: list[FRGroup] = []
        if body.split_out:
            out = [i for i in body.split_out if i in g.member_ids]
            keep = [i for i in g.member_ids if i not in out]
            if not out or not keep:
                raise ApiError(422, "invalid", "떼어 낼 요청은 이 묶음의 일부(전부가 아닌)여야 합니다.")
            upd["member_ids"] = keep
            upd["confirmed"] = False
            new_groups.append(FRGroup(id="g_" + pysecrets.token_hex(6), title=g.title, member_ids=out,
                                      relation="related"))
        g2 = g.model_copy(update=upd)
        groups = [g2 if x.id == gid else x for x in groups] + new_groups
        gf = gf.model_copy(update={"groups": groups})
        store.write_groups(gf)
    recs = {r.fr_id: r for r in store.records()}
    return rp.group_rows(gf, recs, store.analysis().entries)


# ---- 이슈 초안 ------------------------------------------------------------------------------------------------

def _draft_for(request: Request, target: str, did: str, *, title: str | None = None,
               body: str | None = None) -> iss.IssueDraft:
    s = load_settings(request)
    store = _store(request)
    recs = {r.fr_id: r for r in store.records()}
    entries = store.analysis().entries
    extras = store.items()
    ctx = _gate_ctx(store, s)
    if target == "item":
        rec = recs.get(did)
        if rec is None:
            raise ApiError(404, "not_found", "요청을 찾을 수 없습니다.")
        if rec.status not in ("채택", "반영됨"):
            raise ApiError(409, "not_adopted", "채택한 요청만 이슈 초안을 만듭니다. 먼저 상태를 '채택'으로 바꾸세요.")
        return iss.draft("item", did, [rec], entries=entries, extras=extras, group=None,
                         repo=s.feature_requests.issue_repo, ctx=ctx, title_override=title, body_override=body)
    g = next((x for x in store.groups().groups if x.id == did), None)
    if g is None:
        raise ApiError(404, "not_found", "묶음을 찾을 수 없습니다.")
    if g.decision != "채택":
        raise ApiError(409, "not_adopted", "채택한 묶음만 이슈 초안을 만듭니다.")
    members = [recs[i] for i in g.member_ids if i in recs]
    return iss.draft("group", did, members, entries=entries, extras=extras, group=g,
                     repo=s.feature_requests.issue_repo, ctx=ctx, title_override=title, body_override=body)


@router.get("/items/{fr_id}/issue-draft", response_model=iss.IssueDraft)
def item_issue_draft(request: Request, fr_id: str) -> iss.IssueDraft:
    _require_admin()
    return _draft_for(request, "item", fr_id)


@router.get("/groups/{gid}/issue-draft", response_model=iss.IssueDraft)
def group_issue_draft(request: Request, gid: str) -> iss.IssueDraft:
    _require_admin()
    return _draft_for(request, "group", gid)


class DraftEdit(BaseModel):
    target: str = "item"                   # 'item' · 'group'
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=20_000)


def _target(did: str, target: str) -> str:
    if target not in ("item", "group"):
        raise ApiError(422, "invalid", "초안 대상은 item·group 가운데 하나입니다.")
    return target


@router.post("/issue-draft/{did}/check", response_model=iss.IssueDraft)
def check_draft(request: Request, did: str, body: DraftEdit) -> iss.IssueDraft:
    """[본문 복사]·[브라우저로 열기] 직전 두 번째 게이트(관리자가 고친 제목·본문)."""
    _require_admin()
    return _draft_for(request, _target(did, body.target), did, title=body.title, body=body.body)


@router.post("/issue-draft/{did}/save-files", response_model=iss.SavedFiles)
def save_draft_files(request: Request, did: str, body: DraftEdit):
    _require_admin()
    d = _draft_for(request, _target(did, body.target), did, title=body.title, body=body.body)
    if d.blocked:
        return _gate_response(d.hits, "게이트에 걸린 곳이 있어 초안 파일을 저장하지 않았습니다.")
    out_dir = getattr(request.app.state, "downloads_dir", None) or (Path.home() / "Downloads")
    try:
        return iss.save_files(d, Path(out_dir))
    except iss.GateFailed as e:
        return _gate_response(e.hits, e.message)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


# ---- 보관함 이전 ----------------------------------------------------------------------------------------------

@router.get("/box-export")
def box_export(request: Request) -> Response:
    _require_admin()
    try:
        data = ib.box_export(_store(request), app_version=pc.app_version())
    except ib.InboxError as e:
        raise _inbox_error(e) from e
    name = f"requests-box-{today(request):%Y%m%d}{ib.BOX_SUFFIX}"
    return Response(content=data, media_type="application/zip",
                    headers={**NO_STORE, "Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/box-import")
async def box_import(request: Request, replace: int = 0) -> dict:
    _require_admin()
    data = await request.body()
    try:
        return ib.box_import(_store(request), data, replace=bool(replace))
    except ib.InboxError as e:
        raise _inbox_error(e) from e
