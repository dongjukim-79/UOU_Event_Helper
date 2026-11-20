"""라우터들이 같이 쓰는 것: 오류 형식, 설정 읽기, 행사 저장소, 오늘 날짜."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import Request

from app import settings as settings_mod
from app.contracts import Settings


class ApiError(Exception):
    """ErrorBody로 나가는 오류."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _seoul_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Seoul")
    except Exception:
        # 윈도우에 tzdata가 없을 수 있다. 한국은 일광절약시간이 없어 고정 +9로 같다.
        return timezone(timedelta(hours=9))


SEOUL = _seoul_tz()


def today_seoul() -> date:
    return datetime.now(SEOUL).date()


def today(request: Request) -> date:
    fn = getattr(request.app.state, "today", None) or today_seoul
    return fn()


def config_dir(request: Request) -> Path:
    return request.app.state.config_dir


def load_settings(request: Request) -> Settings:
    try:
        return settings_mod.load(config_dir(request))
    except settings_mod.SettingsError as e:
        raise ApiError(500, "settings", str(e)) from e


def events_root(s: Settings) -> Path:
    if not s.events_root:
        raise ApiError(412, "needs_setup", "행사 폴더가 아직 정해지지 않았습니다. 설정에서 행사 폴더를 먼저 고르세요.")
    root = Path(s.events_root)
    if not root.is_dir():
        raise ApiError(412, "needs_setup", f"행사 폴더를 찾을 수 없습니다: {root}. 폴더가 옮겨졌거나 공유 폴더가 끊겼는지 확인하세요.")
    return root
