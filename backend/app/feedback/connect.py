"""'요청 받는 곳 코드'(docs/stage7-design.md 3-3-2, 질문 37, S9).

`uoufr1:` + base64url(JSON `{"url": <요청함 /exec>, "t": <동료별 22자 제출 토큰>, "label": <c01·c02… 또는 admin>}`).
관리자 앱이 동료마다 만들고(동료 코드 만들기), 관리자가 메신저·메일로 전한다(사람 행위). 동료는 요청 탭 [연결하기]에 붙여
넣는다 — 토큰은 이 PC 보안 저장소 `frsubmit:default`, 주소·라벨은 설정 파일(`Settings.feature_requests`).
코드에는 토큰이 들어 있으므로 저장소·앱 빌드·로그에 넣지 않는다. 오류 문구에도 코드·토큰을 넣지 않는다.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass

from app.attendee import gas_client as gc
from app.contracts import FR_LABEL_RE

PREFIX = "uoufr1:"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")
CODE_MAX = 1000


@dataclass(frozen=True)
class InboxCode:
    url: str
    token: str
    label: str

    def __repr__(self) -> str:      # 토큰이 repr·로그로 새지 않게
        return f"InboxCode(url=<url>, token=<secret>, label={self.label!r})"


class CodeError(ValueError):
    """코드 형식이 아님. 문구에 코드 원문을 넣지 않는다."""


def encode(url: str, token: str, label: str) -> str:
    norm = gc.normalize_exec_url(url)
    if norm is None:
        raise CodeError("요청함 주소가 없습니다.")
    if not TOKEN_RE.fullmatch(token or ""):
        raise CodeError("제출 토큰 형식이 아닙니다.")
    if not FR_LABEL_RE.fullmatch(label or ""):
        raise CodeError("요청자 구분 번호 형식이 아닙니다.")
    raw = json.dumps({"url": norm, "t": token, "label": label}, separators=(",", ":"), ensure_ascii=True)
    return PREFIX + base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def decode(code: str) -> InboxCode:
    c = (code or "").strip()
    if len(c) > CODE_MAX or not c.startswith(PREFIX):
        raise CodeError("요청 받는 곳 코드가 아닙니다. 관리자에게 받은 'uoufr1:'로 시작하는 코드를 그대로 붙여 넣으세요.")
    body = c[len(PREFIX):]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", body):
        raise CodeError("요청 받는 곳 코드가 깨졌습니다. 다시 복사해 붙여 넣으세요.")
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError) as e:
        raise CodeError("요청 받는 곳 코드가 깨졌습니다. 다시 복사해 붙여 넣으세요.") from e
    if not isinstance(data, dict) or set(data) != {"url", "t", "label"}:
        raise CodeError("요청 받는 곳 코드 형식이 아닙니다.")
    url, token, label = data["url"], data["t"], data["label"]
    if not all(isinstance(x, str) for x in (url, token, label)):
        raise CodeError("요청 받는 곳 코드 형식이 아닙니다.")
    try:
        norm = gc.normalize_exec_url(url)
    except ValueError as e:
        raise CodeError("요청 받는 곳 코드의 주소가 요청함 주소(…/exec) 형식이 아닙니다.") from e
    if norm is None or not TOKEN_RE.fullmatch(token) or not FR_LABEL_RE.fullmatch(label):
        raise CodeError("요청 받는 곳 코드 형식이 아닙니다.")
    return InboxCode(url=norm, token=token, label=label)
