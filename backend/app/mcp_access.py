"""MCP 커넥터용 범위 제한 토큰(docs/mcp-design.md 5-5·8-2).

브라우저 토큰(session.json `token`)과 따로, 데스크톱·Claude Code의 다리(`mcp_bridge`)만 쓰는 토큰을 하나 더 둔다.
- 토큰은 앱을 켤 때마다 새로 만들고 session.json(0600)에 `mcp_token`·`mcp_level`로 함께 쓴다. 다리는 호출마다
  session.json을 다시 읽으므로 토큰이 바뀌어도 그대로 이어 쓴다.
- 수준(level)은 설정 폴더의 `mcp_access.json`(0600)에 남긴다(앱을 다시 켜도 유지). 설정 화면이
  PUT /api/mcp/access로 바꾸며, 바꿀 때 토큰도 새로 발급한다(옛 토큰은 바로 못 쓴다).
    - off   : MCP 토큰 없음(모든 MCP 요청 403)
    - read  : 행사 찾기·개요·문서 읽기(표식 원고 보기)·작업 조회. 기본값
    - brief : read + 작성 지침(/brief)·저장 없는 검사(/check)
    - write : brief + 초안 저장(/drafts) — 생성본으로만 저장한다(현재본은 첫 생성만)
- `_guard`(main.py)는 이 토큰이면 허용 목록(메서드 + 경로 꼴 + 수준)만 통과시키고 나머지는 403이다.
  헤더(X-Session-Token)로만 받는다. 쿠키로는 받지 않는다(브라우저가 이 토큰을 가질 일이 없다).
"""
from __future__ import annotations

import json
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app import settings as settings_mod

ACCESS_FILE = "mcp_access.json"
Level = Literal["off", "read", "brief", "write"]
LEVELS: tuple[str, ...] = ("off", "read", "brief", "write")
DEFAULT_LEVEL: Level = "read"
_RANK = {lv: i for i, lv in enumerate(LEVELS)}

# 바깥 초안을 받는 모듈(1차, docs/mcp-design.md 11장). 다리 쪽 허용 목록과 이중 장치다
EXTERNAL_MODULES: frozenset[str] = frozenset({"plan", "coop_letter"})

_SEG = r"[^/]+"
# (메서드, 경로 꼴, 필요한 수준, 꼭 있어야 하는 질의 값). 경로 꼴은 /api 아래 전체와 맞아야 한다
_RULES: list[tuple[str, re.Pattern[str], str, dict[str, str]]] = [
    ("GET", re.compile(r"/api/events"), "read", {}),
    ("GET", re.compile(r"/api/modules"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/schedule"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/artifacts"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/jobs"), "read", {}),
    ("GET", re.compile(rf"/api/jobs/{_SEG}"), "read", {}),
    # 문서 읽기는 표식 원고 보기(view=markers)만 — 블록 안 실명이 든 원문 DocView는 내주지 않는다
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}"), "read", {"view": "markers"}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/generations/{_SEG}"), "read", {"view": "markers"}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/drafts/{_SEG}"), "read", {}),
    ("GET", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/brief"), "brief", {}),
    ("POST", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/check"), "brief", {}),
    ("POST", re.compile(rf"/api/events/{_SEG}/docs/{_SEG}/drafts"), "write", {}),
]


def allowed(level: str, method: str, path: str, query: dict[str, str]) -> bool:
    """MCP 토큰(level)으로 이 요청을 받아도 되는가."""
    if level not in _RANK or level == "off":
        return False
    method = "GET" if method == "HEAD" else method
    for m, pat, need, q in _RULES:
        if m != method or not pat.fullmatch(path):
            continue
        if _RANK[level] < _RANK[need]:
            continue
        if all(query.get(k) == v for k, v in q.items()):
            return True
    return False


class AccessFile(BaseModel):
    level: Level = DEFAULT_LEVEL
    updated_at: datetime | None = None


class AccessView(BaseModel):
    """설정 화면용(GET·PUT /api/mcp/access). 토큰 값은 내주지 않는다(다리는 session.json에서 읽는다)."""
    level: Level
    enabled: bool
    issued_at: datetime | None = None
    session_file: str | None = None          # 다리가 읽는 session.json 위치(앱을 run()으로 켰을 때)
    levels: list[str] = Field(default_factory=lambda: list(LEVELS))
    external_modules: list[str] = Field(default_factory=lambda: sorted(EXTERNAL_MODULES))


class AccessUpdate(BaseModel):
    level: Level


def access_path(config_dir: Path) -> Path:
    return Path(config_dir) / ACCESS_FILE


def load_level(config_dir: Path) -> Level:
    """설정 폴더의 수준. 파일이 없거나 깨졌으면 기본(read)."""
    try:
        return AccessFile.model_validate_json(access_path(config_dir).read_text(encoding="utf-8")).level
    except (OSError, ValueError):
        return DEFAULT_LEVEL


def save_level(config_dir: Path, level: Level) -> None:
    from app.events.store import now_kst
    path = access_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings_mod.write_atomic(path, AccessFile(level=level, updated_at=now_kst()).model_dump_json(indent=2),
                              mode=0o600)


def new_token() -> str:
    return "mcp_" + secrets.token_urlsafe(32)


@dataclass
class McpAccess:
    """앱(app.state.mcp)이 쥐는 지금 수준·토큰. level 'off'면 token은 None."""
    level: Level
    token: str | None
    issued_at: datetime | None = None

    def __post_init__(self) -> None:
        self._lock = threading.Lock()

    @classmethod
    def start(cls, config_dir: Path, token: str | None = None) -> "McpAccess":
        from app.events.store import now_kst
        level = load_level(config_dir)
        if level == "off":
            return cls(level=level, token=None)
        return cls(level=level, token=token or new_token(), issued_at=now_kst())

    def reissue(self, level: Level) -> None:
        from app.events.store import now_kst
        with self._lock:
            self.level = level
            self.token = None if level == "off" else new_token()
            self.issued_at = None if level == "off" else now_kst()

    def session_fields(self) -> dict:
        return {"mcp_token": self.token, "mcp_level": self.level}


def write_session_file(path: Path, port: int, token: str, pid: int, mcp: McpAccess | None) -> None:
    """session.json — 브라우저 토큰과 MCP 토큰을 함께 쓴다(0600). main.run과 설정 변경이 부른다."""
    data = {"port": port, "token": token, "pid": pid}
    if mcp is not None:
        data.update(mcp.session_fields())
    path.parent.mkdir(parents=True, exist_ok=True)
    settings_mod.write_atomic(path, json.dumps(data, ensure_ascii=False), mode=0o600)
