"""참석자 페이지 Apps Script 원본과 판·크기 상수(docs/stage5-design.md 2-1·2-3·4장).

이 폴더의 `Code.gs`·`Page.html`·`appsscript.json`은 사용자가 자기 구글 계정(부서 전용 gmail, 결정 33·질문 2)의
시트에 붙인 Apps Script에 **복사해 붙여 넣는** 원본이다. 비밀값은 들어 있지 않다([스크립트 복사], 7-2).
앱은 이 파일을 실행하지 않는다 — 시험은 node 가짜 하네스(backend/tests/gas/)로 돌린다.

여기 상수가 원천이고, `Code.gs`에 같은 값이 박혀 있는지 시험(tests/test_stage5_gas.py)이 대조한다.
`Page.html`은 크기 상수를 박지 않고 `doGet`이 넣은 화면 맥락(ctx.sig·ctx.limits)에서 읽는다(3-2).

- 판: `SCRIPT_VERSION`(Code.gs 첫 줄), `PAGE_VERSION`(Page.html 첫 줄). `op=ping`이 둘과 `code_sha`·`page_sha`·
  시간대를 돌려주고, 로컬은 판이 다르면 [페이지 올리기]만 막는다(4-1, 질문 29).
- `code_sha`: 서버는 자기 원문을 읽을 수 없으므로 `Code.gs`의 `var CODE_SHA = '…';` 줄을 빈 값으로 바꾼 원문의
  SHA-256을 그 줄에 박아 둔다. `Code.gs`를 고치면 `python -m app.attendee.gas --stamp`로 다시 박는다.
- 열쇠 유도(2-3): 개인 링크·같은 사람 판정·렌더 시각 서명 열쇠는 따로 저장하지 않고 관리 열쇠에서 행사(·판)마다
  HMAC으로 유도한다. 로컬이 개인 서명 링크를 지을 때 쓰는 함수(`personal_link_sig`)가 여기 있고, 웹 앱 쪽
  `linkSig_`와 같은 값을 내는지 시험이 대조한다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

GAS_DIR = Path(__file__).resolve().parent
FILES = ("Code.gs", "Page.html", "appsscript.json")

# ---- 판(4-1) ----------------------------------------------------------------------------------
SCRIPT_VERSION = 2                       # Code.gs 첫 줄 '// uou-event-helper script_version: N'
PAGE_VERSION = 3                         # Page.html 첫 줄 '<!-- uou-event-helper page_version: N -->'
# 판 2(7단계 P-2, docs/stage7-design.md 11-4): 모집 수집·이용 동의 '목적'에 '결과 보고(학내)'를 더했다
# 스크립트 판 2·화면 판 3(docs/event-page-design.md 6-1): 행사 소개(p=i)·applyState_·학교 초록 강조색을 한 번에 넣었다
SCHEMA_VERSION = 1                       # op=export 열 스키마 판(schemas.py)
APP_NAME = "uou-event-helper"
TIMEZONE = "Asia/Seoul"
TRIGGER_HANDLER = "purgeExpired"         # 매일 도는 시간 기반 트리거 함수(질문 9). 설치는 편집기에서 installTrigger 실행

# ---- 서명 이미지(3-2, 4-4, 6-5, 질문 14) -----------------------------------------------------------
SIG_EXPORT_W = 600                       # 화면이 다시 그리는 고정 해상도(기기 DPR과 무관)
SIG_EXPORT_H = 200
SIG_PAD_MIN_W = 120                      # 잘라 낸 잉크 상자가 이보다 작으면 가운데 정렬 여백으로 넓힌다
SIG_PAD_MIN_H = 60
SIG_MIN_W = 20                           # 서버·로컬 하한(IHDR 치수)
SIG_MIN_H = 20
SIG_MAX_W = 1200                         # 서버·로컬 상한
SIG_MAX_H = 600
SIG_MAX_CHARS = 45_000                   # data URL 전체 글자 수 상한(시트 셀 한도 안쪽)
SIG_PREFIX = "data:image/png;base64,"

# ---- 입력 길이(4-4) ------------------------------------------------------------------------------
LIMITS: dict[str, int] = {
    "name": 40, "affiliation": 80, "position": 40, "phone": 20, "email": 100, "car_plate": 12,
    "short": 100, "text": 1000, "body": 200_000,
}

# ---- 저장·요청 상한 --------------------------------------------------------------------------------
PROP_MAX_BYTES = 8_500                   # 스크립트 속성 값 하나(UTF-8 바이트, 4-2). 할당량 표 '9KB' 안쪽
RENDER_MIN_SEC = 3                       # 렌더 시각 서명 rs 유효 하한(R8)
RENDER_MAX_SEC = 2 * 3600                # 상한 2시간(질문 28)
PREV_GRACE_HOURS = 24                    # 공개 토큰 회전 때 옛 값을 받아 주는 기본 시간(2-3)
PREV_GRACE_MAX_HOURS = 168
RESIGN_MAX = 3                           # 같은 사람 서명 행은 3행까지 쓰고 4번째부터는 쓰지 않는다(3-2)
EXPORT_PAGE_DEFAULT = 100                # op=export 쪽당 기본(2-7)
EXPORT_PAGE_MAX = 500
PURGE_RIDS_MAX = 1000                    # op=purge 한 번에 지우는 접수 번호 수
LOCK_MS = 15_000                         # LockService.tryLock 대기(R9)
DEFAULT_MAX_RESPONSES = 500              # 설정이 건수 상한을 주지 않을 때(질문 28)

# 주소 매개변수 p → 페이지 종류. 시트 탭(a_/s_/v_)은 응답을 받는 종류만 있다(info = 행사 소개, 탭 없음)
ACCESS_TO_KIND = {"a": "apply", "s": "sign", "k": "sign", "v": "survey", "i": "info"}
TAB_PREFIX = {"apply": "a_", "sign": "s_", "survey": "v_"}
PAGE_KINDS = ("apply", "sign", "survey", "info")   # op=config·close가 받는 종류(Code.gs PAGE_KINDS)
# 소개 화면 내용 속성(부록 A-1): i1:<e>(첫 화면·정보·알림·찾아오는 길·신청 연결), i2:<e>(소개글·일정·발표). 각 PROP_MAX_BYTES 이하
INFO_PROPS = ("i1", "i2")
# Page.html 안 공유 조각 표식(부록 A-3). 로컬 HTML 판·미리보기가 잘라 쓴다
PAGE_MARKERS = {
    "root": ("/* root:start */", "/* root:end */"),
    "info_css": ("/* info-css:start */", "/* info-css:end */"),
    "info_js": ("// info-js:start", "// info-js:end"),
}

_VER_RE = {
    "Code.gs": re.compile(r"^// uou-event-helper script_version: (\d+)\s*$", re.M),
    "Page.html": re.compile(r"^<!-- uou-event-helper page_version: (\d+) -->\s*$", re.M),
}
_CODE_SHA_LINE = re.compile(r"^var CODE_SHA = '[0-9a-f]*';$", re.M)


def read_file(name: str) -> str:
    """원본 파일 하나(UTF-8). 이름은 FILES 셋 중 하나만."""
    if name not in FILES:
        raise ValueError("스크립트 파일 이름이 아닙니다")
    return (GAS_DIR / name).read_text(encoding="utf-8")


def page_fragment(name: str, text: str | None = None) -> str:
    """Page.html에서 표식으로 감싼 조각(표식 줄 제외)을 잘라 낸다. name은 PAGE_MARKERS 열쇠(root·info_css·info_js)."""
    start, end = PAGE_MARKERS[name]
    src = read_file("Page.html") if text is None else text
    a = src.index(start) + len(start)
    return src[a:src.index(end, a)].strip("\n")


def script_files() -> dict[str, str]:
    """[스크립트 복사]로 내주는 세 파일(비밀값 없음)."""
    return {n: read_file(n) for n in FILES}


def file_version(name: str, text: str | None = None) -> int | None:
    """첫 줄 주석의 판 번호. Code.gs·Page.html만."""
    src = read_file(name) if text is None else text
    first = src.split("\n", 1)[0]
    m = _VER_RE[name].match(first)
    return int(m.group(1)) if m else None


def code_sha(text: str | None = None) -> str:
    """Code.gs의 CODE_SHA 줄을 빈 값으로 바꾼 원문의 SHA-256(hex)."""
    src = read_file("Code.gs") if text is None else text
    if not _CODE_SHA_LINE.search(src):
        raise ValueError("Code.gs에 CODE_SHA 줄이 없습니다")
    blank = _CODE_SHA_LINE.sub("var CODE_SHA = '';", src, count=1)
    return hashlib.sha256(blank.encode("utf-8")).hexdigest()


def embedded_code_sha(text: str | None = None) -> str | None:
    src = read_file("Code.gs") if text is None else text
    m = re.search(r"^var CODE_SHA = '([0-9a-f]*)';$", src, re.M)
    return m.group(1) if m else None


def page_sha(text: str | None = None) -> str:
    """Page.html 원문 SHA-256(hex). 웹 앱은 getContent() 결과로 같은 값을 계산한다(정보용, B-5)."""
    src = read_file("Page.html") if text is None else text
    return hashlib.sha256(src.encode("utf-8")).hexdigest()


def stamp_code_sha() -> str:
    """Code.gs의 CODE_SHA 줄에 지금 원문 해시를 박는다(개발용). 박은 값을 돌려준다."""
    path = GAS_DIR / "Code.gs"
    src = path.read_text(encoding="utf-8")
    sha = code_sha(src)
    path.write_text(_CODE_SHA_LINE.sub(f"var CODE_SHA = '{sha}';", src, count=1), encoding="utf-8")
    return sha


# 앱이 기대하는 값(app/attendee/webapp.expected()가 읽는다). 박아 둔 값이 원문 해시와 다르면 시험이 잡는다
CODE_SHA: str | None = embedded_code_sha()
PAGE_SHA: str = page_sha()
CONFIG_FMT = 1                           # op=config settings.fmt(app/attendee/config.CONFIG_FORMAT와 같은 값)


# ---- 토큰·열쇠 유도(2-3) --------------------------------------------------------------------------
def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def new_public_token() -> str:
    """공개 토큰: 16바이트 무작위 → base64url 22자(행사 × 종류마다 따로, R3)."""
    return _b64u(secrets.token_bytes(16))


def token_hash(token: str) -> str:
    """웹 앱 속성에 두는 공개 토큰 해시(SHA-256 hex). 원문은 웹 앱에 보내지 않는다."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def derive_key(admin_key: str, purpose: str, e: str, v: int | str | None = None) -> bytes:
    """K_<purpose> = HMAC-SHA256(ADMIN_KEY, purpose|e[|v]). purpose: link·dedupe·render."""
    if purpose not in ("link", "dedupe", "render"):
        raise ValueError("유도 열쇠 용도가 아닙니다")
    msg = f"{purpose}|{e}" + (f"|{v}" if v is not None else "")
    return hmac.new(admin_key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).digest()


def exp_minutes(at: datetime) -> str:
    """개인 링크 만료 x: 유닉스 분(내림)을 36진 소문자로."""
    if at.tzinfo is None:
        raise ValueError("만료 시각에 시간대가 없습니다")
    n = int(at.astimezone(timezone.utc).timestamp() // 60)
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        n, r = divmod(n, 36)
        out = digits[r] + out
        if n == 0:
            return out


def personal_link_sig(admin_key: str, e: str, r: str, x: str, v: int) -> str:
    """개인 서명 링크 s = base64url(HMAC(K_link, e|r|x|v)) 앞 22자. K_link = derive_key(…, 'link', e, v)."""
    k = derive_key(admin_key, "link", e, v)
    return _b64u(hmac.new(k, f"{e}|{r}|{x}|{v}".encode("utf-8"), hashlib.sha256).digest())[:22]


def personal_link_params(admin_key: str, e: str, ref: str, expires_at: datetime, v: int) -> dict[str, str]:
    """개인 서명 링크 주소 매개변수(e·p=s·r·x·v·s). 주소를 붙이는 것은 호출하는 쪽."""
    x = exp_minutes(expires_at)
    return {"e": e, "p": "s", "r": ref, "x": x, "v": str(v), "s": personal_link_sig(admin_key, e, ref, x, v)}
