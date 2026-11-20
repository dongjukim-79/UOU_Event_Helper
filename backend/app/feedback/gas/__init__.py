"""요청함 Apps Script 원본과 판·상한 상수(docs/stage7-design.md 3-3-2·3-3-7·3-3-9, 4장 S9·S13·S14·S19, 질문 33·36·37·42).

이 폴더의 `Code.gs`·`appsscript.json`은 **관리자 한 사람**이 부서 gmail의 새 스프레드시트에 붙인 Apps Script에
복사해 붙여 넣는 원본이다. 5단계 참석자 페이지 스크립트(`app/attendee/gas/`)와 따로 배포하고 판도 따로 센다.
비밀값은 들어 있지 않다. 앱은 이 파일을 실행하지 않는다 — 시험은 node 가짜 하네스(backend/tests/gas_fr/)로 돌린다.

여기 상수가 원천이고, `Code.gs`에 같은 값이 박혀 있는지 시험(tests/test_stage7_gas_fr.py)이 대조한다.
- 판: `SCRIPT_VERSION`(Code.gs 첫 줄 '// uou-event-helper-inbox script_version: N'). `op=ping`이 판·`code_sha`·시간대를
  돌려준다. 앱은 판이 다르면 '요청함 스크립트 갱신 필요'를 보인다(요청함은 관리자 한 사람만 배포하므로 막는 op는 없다).
- `code_sha`: `Code.gs`의 `var CODE_SHA = '…';` 줄을 빈 값으로 바꾼 원문의 SHA-256. `Code.gs`를 고치면
  `python -m app.feedback.gas --stamp`로 다시 박는다.

요청·응답 형식(모두 `POST <…/exec>` 본문 JSON, 공용 클라이언트 `app/attendee/gas_client.GasClient`로 보낸다)
- 동료(자격 칸 `t` = 제출 토큰, `COLLEAGUE_PROFILE`):
  - `submit` {sid?, req:{kind_user, module_hint?, text, context?, app_version?}} → {ok, fr_id, at, dup?}
  - `status` {fr_ids?} → {ok, items:[{fr_id, at, status, reply, updated_at}]} — 그 토큰 라벨의 행만, 원문·라벨·seq 없음
- 관리자(자격 칸 `key` = 관리 열쇠, `ADMIN_PROFILE`):
  - `ping` → {ok, app, script_version, code_sha, schema_version, tz, trigger, now, rows, last_seq, prop_bytes, prop_quota, log}
  - `export` {after_seq?, limit?} → {ok, schema_version, columns(EXPORT_COLUMNS), rows, next_seq}
  - `clear` {fr_ids} → {ok, cleared, missing} — text·context 비움
  - `reply` {items:[{fr_id, status, reply?}]} → {ok, updated, missing}
  - `purge` {fr_ids} | {expired: true} → {ok, deleted, remaining}
  - `tokens` {action:'list'} → {ok, tokens:[{label, created_at, revoked_at}]}
             {action:'add', label, token_sha, replace?} → {ok, label} | {ok:false, code:'exists'}
             {action:'revoke', label} → {ok, label, revoked}
  - `rotate` {new_key} → {ok, rotated}
- 실패: {ok:false, code}. 자격이 틀리면 무엇이 틀렸든 `forbidden` 하나(균일 응답). 입력이 틀리면 `bad_request`(+`field`),
  상한이면 `rate`, 잠금 실패면 `busy`, 관리 열쇠는 맞는데 모르는 op면 `bad_op`.
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets
from pathlib import Path

from app.attendee import gas_client as gc

GAS_DIR = Path(__file__).resolve().parent
FILES = ("Code.gs", "appsscript.json")

# ---- 판 ----------------------------------------------------------------------------------------
SCRIPT_VERSION = 1                       # Code.gs 첫 줄
SCHEMA_VERSION = 1                       # op=export 열 스키마 판
APP_NAME = "uou-event-helper-inbox"      # 5단계 'uou-event-helper'와 다르다 — 주소를 서로 바꿔 넣으면 ping에서 잡힌다
TIMEZONE = "Asia/Seoul"
TRIGGER_HANDLER = "purgeExpired"

# ---- 상한(Code.gs와 같은 값) ---------------------------------------------------------------------
LIMITS: dict[str, int] = {"text": 2000, "reply": 1000, "app_version": 40, "os": 40, "route": 80, "module": 40,
                          "last_error_code": 40}
PER_DAY = 20                             # 토큰(라벨)당 24시간 접수
PER_MIN = 30                             # 전체 분당 접수
KEEP_DAYS = 90                           # 최종 상태 + 90일 뒤 시트 행 삭제(질문 42)
EXPORT_PAGE_DEFAULT = 100
EXPORT_PAGE_MAX = 500
IDS_MAX = 500
STATUS_MAX = 200
LOCK_MS = 15_000
POST_MAX = 1_000_000
PROP_MAX_BYTES = 8_500

# 시트 열(export는 sid를 빼고 이 순서)
COLUMNS = ("fr_id", "seq", "at", "label", "kind_user", "module_hint", "text", "context", "app_version",
           "status", "reply", "updated_at", "final_at", "sid")
EXPORT_COLUMNS = tuple(c for c in COLUMNS if c != "sid")
TOKEN_COLUMNS = ("label", "token_sha", "created_at", "revoked_at")

COLLEAGUE_OPS = frozenset({"submit", "status"})
ADMIN_OPS = frozenset({"ping", "export", "clear", "reply", "purge", "tokens", "rotate"})

# ---- 공용 클라이언트 설정(gas_client.GasProfile) ----------------------------------------------------
ADMIN_PROFILE = gc.GasProfile(
    prefix="frinbox", name="요청함", ops=ADMIN_OPS, secret_field="key",
    key_codes=frozenset({"forbidden"}),
    key_message="요청함 관리 열쇠가 요청함 스크립트 속성 ADMIN_KEY와 맞지 않거나, 요청함에 열쇠가 없습니다.",
    missing_secret_message="요청함 관리 열쇠가 저장되어 있지 않습니다. 요청함 화면에서 열쇠를 만들거나 넣으세요.",
    server_errors={"busy": ("busy", "요청함이 다른 요청을 처리하는 중입니다. 잠시 뒤 다시 하세요.")},
)
COLLEAGUE_PROFILE = gc.GasProfile(
    prefix="frsubmit", name="요청함", ops=COLLEAGUE_OPS, secret_field="t",
    secret_label="제출 토큰", secret_topic="제출 토큰은",
    key_codes=frozenset({"forbidden"}),
    key_message="요청함이 이 PC의 연결을 받지 않습니다. 관리자에게 새 '요청 받는 곳 코드'를 받아 다시 연결하세요.",
    missing_secret_message="요청함에 연결되어 있지 않습니다. 관리자에게 받은 '요청 받는 곳 코드'를 넣으세요.",
    server_errors={
        "rate": ("rate", "요청을 너무 많이 보냈습니다. 내일 다시 보내거나 파일로 내보내 관리자에게 보내세요."),
        "busy": ("busy", "요청함이 다른 요청을 처리하는 중입니다. 잠시 뒤 다시 보내세요."),
    },
)

_VER_RE = re.compile(r"^// uou-event-helper-inbox script_version: (\d+)\s*$")
_CODE_SHA_LINE = re.compile(r"^var CODE_SHA = '[0-9a-f]*';$", re.M)


def read_file(name: str) -> str:
    if name not in FILES:
        raise ValueError("스크립트 파일 이름이 아닙니다")
    return (GAS_DIR / name).read_text(encoding="utf-8")


def script_files() -> dict[str, str]:
    """[요청함 스크립트 복사]로 내주는 두 파일(비밀값 없음)."""
    return {n: read_file(n) for n in FILES}


def file_version(text: str | None = None) -> int | None:
    src = read_file("Code.gs") if text is None else text
    m = _VER_RE.match(src.split("\n", 1)[0])
    return int(m.group(1)) if m else None


def code_sha(text: str | None = None) -> str:
    src = read_file("Code.gs") if text is None else text
    if not _CODE_SHA_LINE.search(src):
        raise ValueError("Code.gs에 CODE_SHA 줄이 없습니다")
    blank = _CODE_SHA_LINE.sub("var CODE_SHA = '';", src, count=1)
    return hashlib.sha256(blank.encode("utf-8")).hexdigest()


def embedded_code_sha(text: str | None = None) -> str | None:
    src = read_file("Code.gs") if text is None else text
    m = re.search(r"^var CODE_SHA = '([0-9a-f]*)';$", src, re.M)
    return m.group(1) if m else None


def stamp_code_sha() -> str:
    path = GAS_DIR / "Code.gs"
    src = path.read_text(encoding="utf-8")
    sha = code_sha(src)
    path.write_text(_CODE_SHA_LINE.sub(f"var CODE_SHA = '{sha}';", src, count=1), encoding="utf-8")
    return sha


CODE_SHA: str | None = embedded_code_sha()


# ---- 토큰·열쇠 --------------------------------------------------------------------------------
def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def new_submit_token() -> str:
    """동료 제출 토큰: 16바이트 무작위 → base64url 22자. 요청함에는 해시(token_hash)만 보낸다."""
    return _b64u(secrets.token_bytes(16))


def new_admin_key() -> str:
    """요청함 관리 열쇠: 32바이트 무작위 → base64url 43자(5단계 관리 열쇠와 같은 꼴, 값은 따로)."""
    return _b64u(secrets.token_bytes(32))


def token_hash(token: str) -> str:
    """요청함 tokens 탭에 두는 제출 토큰 해시(SHA-256 hex)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def admin_client(url: str, key: str, **kw) -> gc.GasClient:
    """관리자 앱 → 요청함(관리 열쇠). kw는 transport·timeout·max_bytes."""
    return gc.GasClient(url, key, profile=ADMIN_PROFILE, **kw)


def colleague_client(url: str, token: str, **kw) -> gc.GasClient:
    """동료 앱 → 요청함(제출 토큰)."""
    return gc.GasClient(url, token, profile=COLLEAGUE_PROFILE, **kw)
