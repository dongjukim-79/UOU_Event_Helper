"""기능 요청 데이터 폴더와 원자 쓰기(docs/stage7-design.md 2-6·3-3-1, S16).

- 동료 PC: 설정 폴더 `feature_requests/` — `sent.json`(보낸 요청 사본).
- 관리자 PC: 설정 폴더 `feature_inbox/` — `requests.jsonl`(원문)·`analysis.json`·`groups.json`·`items.json`(이슈 번호 등)·
  `colleagues.json`(동료 이름 ↔ 라벨 — 여기에만 있다)·`state.json`(가져오기 커서).

행사 폴더 규칙(결정 5) 밖이다 — 요청은 행사에 속하지 않는다. 앱은 한 프로세스라 폴더마다 스레드 잠금 하나로 줄 세운다.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from app.settings import write_atomic

SENT_DIR = "feature_requests"
INBOX_DIR = "feature_inbox"

_locks: dict[str, threading.RLock] = {}
_guard = threading.Lock()


def sent_dir(config_dir: Path) -> Path:
    return Path(config_dir) / SENT_DIR


def inbox_dir(config_dir: Path) -> Path:
    return Path(config_dir) / INBOX_DIR


def lock_for(path: Path) -> threading.RLock:
    key = str(Path(path).resolve())
    with _guard:
        lk = _locks.get(key)
        if lk is None:
            lk = _locks[key] = threading.RLock()
        return lk


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, text, mode=0o600)


def write_json(path: Path, data: Any) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2, default=str))


def read_json(path: Path, default: Any) -> Any:
    """없으면 default. 깨졌으면 ValueError(덮어쓰지 않는다 — 사람이 볼 기회를 남김)."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(raw)
    except ValueError as e:
        raise ValueError(f"{path.name} 파일이 깨져 읽지 못했습니다. 파일을 옮기거나 지운 뒤 다시 하세요.") from e
