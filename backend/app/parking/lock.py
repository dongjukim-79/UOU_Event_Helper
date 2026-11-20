"""PC 전체에서 주차 실행·세션 만들기를 한 번에 하나로(docs/stage3-design.md 4-5 '동시 실행').

작업 관리자의 (행사, 모듈) 충돌 검사만으로는 다른 행사끼리 같은 auth.json·같은 계정을 동시에 쓰는 것을
못 막는다. 그래서 프로세스 전역 잠금 하나를 둔다. 겹치면 API가 409 'parking_busy'.

잠금은 작업을 내기 전에 임시 표(token)로 쥐고, 작업 id가 나오면 그 id로 넘긴다. 작업 본문이 끝나면 풀린다.
본문이 시작되기 전에 작업이 취소돼 본문의 finally가 돌지 않아도 잠금이 남지 않게, 다음 사람이 쥘 때
`is_stale(쥔 사람)`으로 이미 끝난 작업이면 넘겨받는다.
"""
from __future__ import annotations

import secrets
import threading
from collections.abc import Callable


class ParkingBusy(Exception):
    """다른 주차 실행·세션 만들기가 돌고 있다(409 'parking_busy')."""

    def __init__(self, message: str = "다른 주차 등록이나 세션 만들기가 진행 중입니다. 끝난 뒤 다시 하세요.") -> None:
        super().__init__(message)


_guard = threading.Lock()
_holder: str | None = None


# 이 앱이 띄운 래퍼 pid(runner가 넣고 뺀다). 이 밖의 살아 있는 래퍼는 앞선 앱이 남긴 것이다.
OWN_PIDS: set[int] = set()

ORPHAN_MESSAGE = ("앞서 시작한 주차 등록이 아직 끝나지 않았습니다(앱을 다시 켜기 전에 돌던 것). "
                  "그 차량 처리가 끝난 뒤 다시 하세요.")


def orphan_busy() -> bool:
    """앱이 죽은 뒤에도 살아남은 래퍼(start_new_session)가 있는가 — 프로세스 안 잠금만으로는 모른다."""
    from app.parking import engine
    try:
        return engine.orphan_running(frozenset(OWN_PIDS)) is not None
    except Exception:   # noqa: BLE001 — 판정 실패로 실행을 막지 않는다
        return False


def acquire(is_stale: Callable[[str], bool] | None = None) -> str:
    """잠금을 쥐고 표를 돌려준다. 이미 쥔 사람이 있고 끝나지 않았거나, 앞선 앱의 래퍼가 살아 있으면 ParkingBusy."""
    global _holder
    if orphan_busy():
        raise ParkingBusy(ORPHAN_MESSAGE)
    with _guard:
        if _holder is not None:
            stale = False
            if is_stale is not None:
                try:
                    stale = bool(is_stale(_holder))
                except Exception:   # noqa: BLE001 — 판정 실패는 '아직 쥠'으로 본다
                    stale = False
            if not stale:
                raise ParkingBusy()
        _holder = "t_" + secrets.token_hex(8)
        return _holder


def transfer(token: str, owner: str) -> str:
    """표를 작업 id로 바꾼다(작업이 나온 뒤). 그 사이 넘겨받혔으면 그대로 둔다."""
    global _holder
    with _guard:
        if _holder == token:
            _holder = owner
    return owner


def release(owner: str) -> None:
    global _holder
    with _guard:
        if _holder == owner:
            _holder = None


def holder() -> str | None:
    with _guard:
        return _holder


def busy(is_stale: Callable[[str], bool] | None = None) -> bool:
    h = holder()
    if h is None:
        return False
    if is_stale is not None and not h.startswith("t_"):
        try:
            return not is_stale(h)
        except Exception:   # noqa: BLE001
            return True
    return True


def reset() -> None:
    """시험용."""
    global _holder
    with _guard:
        _holder = None
