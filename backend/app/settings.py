"""사용자 설정(settings.json) 읽기·쓰기. 비밀값은 여기 두지 않는다(secrets.py)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import platformdirs
from pydantic import ValidationError

from app.contracts import Settings

APP_NAME = "UOU_Event_Helper"
ENV_CONFIG_DIR = "UOU_EVENT_HELPER_CONFIG_DIR"
SETTINGS_FILE = "settings.json"


class SettingsError(Exception):
    """설정 파일이 깨졌을 때. 한국어 메시지를 담는다."""


def config_dir() -> Path:
    env = os.environ.get(ENV_CONFIG_DIR)
    if env:
        return Path(env).expanduser()
    return Path(platformdirs.user_config_dir(APP_NAME, appauthor=False))


def settings_path(directory: Path | None = None) -> Path:
    return (directory or config_dir()) / SETTINGS_FILE


def load(directory: Path | None = None) -> Settings:
    path = settings_path(directory)
    if not path.exists():
        return Settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Settings.model_validate(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as e:
        # 덮어쓰면 사용자가 고칠 기회를 잃으므로 그대로 두고 알린다.
        raise SettingsError(f"설정 파일을 읽지 못했습니다({path}). 파일을 고치거나 지운 뒤 다시 실행하세요: {e}") from e


def save(s: Settings, directory: Path | None = None) -> None:
    path = settings_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, s.model_dump_json(indent=2))
    # 7단계 '미리 써 보기 모듈'(docs/stage7-design.md 9-4) — 등록부는 설정 파일을 읽지 않으므로 저장 때 알린다
    from app.modules import registry
    registry.set_preview_modules(s.preview_modules)


def write_atomic(path: Path, text: str, mode: int | None = None) -> None:
    """같은 폴더의 임시 파일에 쓴 뒤 바꿔치기 — 쓰다 멈춰도 원래 파일이 남는다."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass  # 윈도우는 권한 비트가 제한적
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
