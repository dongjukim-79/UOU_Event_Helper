"""참석자 페이지 토큰 — 공개 토큰·페이지 id·관리 열쇠 만들기와 개인 링크 서명 유도(docs/stage5-design.md 2-3, 질문 6).

세 종류를 섞지 않는다.
- 공개 토큰: 행사 × 종류(a·s·k·v·i)마다 16바이트 무작위 → base64url 22자. 비밀이 아니다(포스터 QR에 실림).
  원문은 outputs/<모듈>/inputs.json의 PageCommon.tokens, 웹 앱에는 SHA-256 해시(hex 소문자)만 보낸다.
- 관리 열쇠: secrets.token_urlsafe(32) 43자. OS 보안 저장소 'webapp:default'에만 두고 POST 본문으로만 보낸다.
  이 모듈은 열쇠를 만들거나 형식만 본다 — 저장·읽기는 app.secrets가 한다.
- 개인 링크 서명: K_link = HMAC-SHA256(key=관리 열쇠 UTF-8, msg="link|"+e+"|"+v) 원 바이트 32개,
  s = base64url(HMAC-SHA256(key=K_link, msg=e+"|"+r+"|"+x+"|"+v))에서 '='를 떼고 앞 22자.
  x는 만료 시각(UTC 분 단위 epoch)의 36진 소문자. 웹 앱(Code.gs)도 같은 식으로 다시 계산해 비교한다.

값을 로그·예외 문구에 넣지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import string
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from app.contracts import ACCESS_PARAM, PAGE_ID_RE, PageCommon, PrevToken

PUBLIC_TOKEN_BYTES = 16
PUBLIC_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")
ADMIN_KEY_BYTES = 32
# [기존 열쇠 넣기]가 받는 모양: base64url 글자 32~128자(R13 — 웹 앱은 32자 미만이면 관리 요청을 모두 거부)
ADMIN_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
# 개인 링크의 r(명단 Attendee.id, roster/store.new_attendee_id 모양)
REF_RE = re.compile(r"^a_[0-9a-f]{12}$")
LINK_SIG_LEN = 22
# 공개 토큰 회전 유예 기본값(2-3: 옛 값을 24시간 받아 준 뒤 지움)
PREV_GRACE = timedelta(hours=24)
# 페이지 id 글자: 웹 앱 doGet이 e를 ^[a-z0-9]{8,12}$로 보므로(4-3) 소문자·숫자만 쓴다(PAGE_ID_RE의 부분집합)
_PAGE_ID_ALPHABET = string.ascii_lowercase + string.digits

# 참석자 페이지 모듈 → 그 모듈이 쓰는 공개 토큰 종류(2-1 표)
MODULE_ACCESS: dict[str, tuple[str, ...]] = {
    "recruit_page": ("apply",),
    "esign": ("sign", "kiosk"),
    "survey": ("survey",),
    "event_page": ("info",),          # 행사 소개(p=i, docs/event-page-design.md 6-1)
}


def new_public_token() -> str:
    return secrets.token_urlsafe(PUBLIC_TOKEN_BYTES)


def new_admin_key() -> str:
    return secrets.token_urlsafe(ADMIN_KEY_BYTES)


def new_page_id() -> str:
    return "p" + "".join(secrets.choice(_PAGE_ID_ALPHABET) for _ in range(9))


def valid_admin_key(value: str) -> bool:
    return bool(ADMIN_KEY_RE.fullmatch(value or ""))


def token_hash(token: str) -> str:
    """웹 앱 속성에 보내는 공개 토큰 해시: SHA-256(UTF-8) hex 소문자 64자."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ensure_tokens(inputs: PageCommon, module: str, *, now: datetime) -> tuple[PageCommon, bool]:
    """페이지 id와 그 모듈의 공개 토큰이 없으면 만들고, 유예가 끝난 옛 토큰은 지운다. (새 입력, 바뀌었는가)."""
    kinds = MODULE_ACCESS.get(module)
    if kinds is None:
        raise ValueError("참석자 페이지 모듈이 아닙니다")
    update: dict = {}
    if not inputs.page_id or not PAGE_ID_RE.fullmatch(inputs.page_id):
        update["page_id"] = new_page_id()
    tokens = dict(inputs.tokens)
    for k in kinds:
        if not PUBLIC_TOKEN_RE.fullmatch(tokens.get(k, "") or ""):
            tokens[k] = new_public_token()
    if tokens != inputs.tokens:
        update["tokens"] = tokens
    alive = [p for p in inputs.prev_tokens if _aware(p.until) > now]
    if len(alive) != len(inputs.prev_tokens):
        update["prev_tokens"] = alive
    if not update:
        return inputs, False
    return inputs.model_copy(update=update), True


def rotate_public_token(inputs: PageCommon, access: str, *, now: datetime,
                        grace: timedelta = PREV_GRACE) -> PageCommon:
    """공개 토큰을 새 값으로 바꾸고 옛 값을 prev_tokens에 유예 시각과 함께 둔다(같은 종류의 앞 prev는 버림)."""
    if access not in ACCESS_PARAM:
        raise ValueError("공개 토큰 종류가 아닙니다")
    tokens = dict(inputs.tokens)
    old = tokens.get(access)
    tokens[access] = new_public_token()
    prev = [p for p in inputs.prev_tokens if p.kind != access and _aware(p.until) > now]
    if old and PUBLIC_TOKEN_RE.fullmatch(old):
        prev.append(PrevToken(kind=access, token=old, until=now + grace))
    return inputs.model_copy(update={"tokens": tokens, "prev_tokens": prev})


# ---- 주소 ------------------------------------------------------------------------

def public_link(webapp_url: str, page_id: str, access: str, token: str) -> str:
    """공용 링크 …/exec?e=<page_id>&p=<a|s|k|v|i>&t=<공개 토큰>. 관리 열쇠는 절대 넣지 않는다."""
    return f"{webapp_url}?{urlencode({'e': page_id, 'p': ACCESS_PARAM[access], 't': token})}"


def public_links(webapp_url: str | None, inputs: PageCommon, module: str) -> dict[str, str]:
    if not webapp_url or not inputs.page_id:
        return {}
    out: dict[str, str] = {}
    for k in MODULE_ACCESS.get(module, ()):
        t = inputs.tokens.get(k)
        if t:
            out[k] = public_link(webapp_url, inputs.page_id, k, t)
    return out


def encode_expiry(expires_at: datetime) -> str:
    """만료 시각 → UTC 분 단위 epoch의 36진 소문자(x 매개변수). 초는 버린다."""
    minutes = int(_aware(expires_at).timestamp()) // 60
    if minutes <= 0:
        raise ValueError("만료 시각이 올바르지 않습니다")
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while minutes:
        minutes, r = divmod(minutes, 36)
        out = digits[r] + out
    return out


def decode_expiry(x: str) -> datetime:
    return datetime.fromtimestamp(int(x, 36) * 60, tz=timezone.utc)


def derive_link_key(admin_key: str, page_id: str, link_version: int) -> bytes:
    """K_link = HMAC-SHA256(관리 열쇠, "link|e|v"). 저장하지 않고 쓸 때마다 계산한다(질문 6 (a))."""
    return hmac.new(admin_key.encode("utf-8"), f"link|{page_id}|{link_version}".encode("utf-8"),
                    hashlib.sha256).digest()


def personal_link_sig(admin_key: str, page_id: str, ref: str, x: str, link_version: int) -> str:
    k = derive_link_key(admin_key, page_id, link_version)
    mac = hmac.new(k, f"{page_id}|{ref}|{x}|{link_version}".encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")[:LINK_SIG_LEN]


def personal_link(webapp_url: str, page_id: str, ref: str, expires_at: datetime, link_version: int,
                  admin_key: str) -> str:
    """개인 서명 링크 …/exec?e&p=s&r&x&v&s. r은 명단 Attendee.id(개인정보 아님)만 받는다."""
    if not REF_RE.fullmatch(ref or ""):
        raise ValueError("명단 id 형식이 아닙니다")
    if not PAGE_ID_RE.fullmatch(page_id or ""):
        raise ValueError("페이지 id 형식이 아닙니다")
    x = encode_expiry(expires_at)
    s = personal_link_sig(admin_key, page_id, ref, x, link_version)
    q = urlencode({"e": page_id, "p": ACCESS_PARAM["sign"], "r": ref, "x": x, "v": str(link_version), "s": s})
    return f"{webapp_url}?{q}"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
