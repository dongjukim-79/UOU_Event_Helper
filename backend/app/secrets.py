"""비밀값 저장 — keyring(맥 키체인 / 윈도우 자격 증명 관리자) 래퍼.

모듈 이름이 표준 라이브러리 secrets와 같으므로 이 패키지 안에서는 `from app import secrets`로만 쓴다.
"""
from __future__ import annotations

import re

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "UOU_Event_Helper"

# 아무 이름이나 키체인에 쓰지 못하게 형식을 제한한다.
#   provider:<공급자 id>   AI 공급자 키(1단계)
#   nicepark:<계정 별칭>   주차 계정(3단계, docs/stage3-design.md 4-3). 값은 JSON 문자열 {"id":…,"pw":…} 하나
#   webapp:<별칭>          참석자 페이지 웹 앱 관리 열쇠(5단계, docs/stage5-design.md 2-3·질문 6). 'webapp:default' 하나
#   frsubmit:<별칭>        기능 요청 제출 토큰(7단계 동료 PC, docs/stage7-design.md 3-3-2·S9). 'frsubmit:default' 하나
#   frinbox:<별칭>         요청함 관리 열쇠(7단계 관리자 PC — 이것이 있으면 관리자, 2-6·S15). 'frinbox:default' 하나
#   셋(webapp·frsubmit·frinbox)은 서로 섞지 않는다(S9). 원문은 POST 본문에만, 로그·작업 기록·화면 주소에 0건
_NAME_RE = re.compile(r"^(?:provider|nicepark|webapp|frsubmit|frinbox):[A-Za-z0-9_.-]{1,64}$")
PARKING_DEFAULT_ALIAS = "default"
WEBAPP_DEFAULT_ALIAS = "default"
FR_DEFAULT_ALIAS = "default"


class SecretStoreError(Exception):
    """보안 저장소를 쓰지 못했을 때. 한국어 메시지를 담는다."""


def provider_key(provider_id: str) -> str:
    return f"provider:{provider_id}"


def parking_key(alias: str = PARKING_DEFAULT_ALIAS) -> str:
    """주차 계정 비밀값 이름. 화면의 계정 저장·삭제는 'nicepark:default' 하나를 쓴다(7-2)."""
    return f"nicepark:{alias}"


def webapp_key(alias: str = WEBAPP_DEFAULT_ALIAS) -> str:
    """웹 앱 관리 열쇠 비밀값 이름. 화면의 열쇠 만들기·넣기는 'webapp:default' 하나를 쓴다(7-2).
    열쇠 원문은 POST 본문에만 싣고 주소·요청 머리·로그·파일에 남기지 않는다(2-3)."""
    return f"webapp:{alias}"


def frsubmit_key(alias: str = FR_DEFAULT_ALIAS) -> str:
    """기능 요청 제출 토큰 비밀값 이름(동료 PC, 7단계). '요청 받는 곳 코드'를 넣으면 토큰만 여기 둔다."""
    return f"frsubmit:{alias}"


def frinbox_key(alias: str = FR_DEFAULT_ALIAS) -> str:
    """요청함 관리 열쇠 비밀값 이름(관리자 PC, 7단계). 열쇠 원문은 요청함 첫 POST 본문에만 싣는다(S9)."""
    return f"frinbox:{alias}"


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name))


def _check(name: str) -> None:
    if not valid_name(name):
        raise ValueError(
            f"비밀값 이름 형식이 아닙니다: {name!r} "
            "('provider:<공급자 id>'·'nicepark:<계정 별칭>'·'webapp:<별칭>'·'frsubmit:<별칭>'·'frinbox:<별칭>' 형식)")


def _wrap(action: str, e: Exception) -> SecretStoreError:
    return SecretStoreError(
        f"운영체제 보안 저장소에서 비밀값을 {action} 못했습니다. "
        f"맥은 키체인 접근 허용, 윈도우는 자격 증명 관리자를 확인하세요. ({type(e).__name__})"
    )


def get_secret(name: str) -> str | None:
    _check(name)
    try:
        return keyring.get_password(SERVICE, name)
    except KeyringError as e:
        raise _wrap("읽지", e) from e


def set_secret(name: str, value: str) -> None:
    _check(name)
    if not value:
        raise ValueError("비밀값이 비어 있습니다")
    try:
        keyring.set_password(SERVICE, name, value)
    except KeyringError as e:
        raise _wrap("저장하지", e) from e


def delete_secret(name: str) -> None:
    """없는 값을 지워도 오류가 아니다."""
    _check(name)
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        return
    except KeyringError as e:
        raise _wrap("지우지", e) from e


def has_secret(name: str) -> bool:
    return get_secret(name) is not None
