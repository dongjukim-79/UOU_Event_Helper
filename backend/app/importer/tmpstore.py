"""가져오기 임시 폴더 `<설정 폴더>/import_tmp/<import_id>/`(docs/event-import-design.md 5-1).

- sources.json(ImportSource 목록) · s<n>.md(읽은 글) · s<n>.jpg|png(AI에 보낸 그림) · prior.json(지난 행사 허용 값)
  · result.json(ImportResult). 원본은 변환할 때만 orig/에 잠깐 쓰고 작업 본문 finally에서 지운다.
- 파일 이름은 서버가 정한 것만 쓴다(올린 이름으로 디스크에 쓰지 않는다).
- 폴더 통째로 지우는 때: apply 성공 · DELETE · 앱 시작 · 새 가져오기 때 24시간 넘은 것 · 5개를 넘으면 오래된 것부터.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from app.importer import limits

DIR = "import_tmp"
ID_RE = re.compile(r"^imp_[0-9a-f]{16}$")
SID_RE = re.compile(r"^s\d{1,4}$")


def root(config_dir: Path) -> Path:
    return Path(config_dir) / DIR


def path(config_dir: Path, import_id: str) -> Path:
    if not ID_RE.match(import_id or ""):
        raise ValueError("가져오기 번호가 올바르지 않습니다")
    return root(config_dir) / import_id


def create(config_dir: Path, import_id: str) -> Path:
    p = path(config_dir, import_id)
    p.mkdir(parents=True, exist_ok=False)
    return p


def remove(config_dir: Path, import_id: str) -> None:
    try:
        shutil.rmtree(path(config_dir, import_id), ignore_errors=True)
    except ValueError:
        pass


def clear_all(config_dir: Path) -> None:
    """앱 시작 때 통째로(작업 기록이 메모리에만 있어 재시작 뒤에는 쓸 수 없다)."""
    shutil.rmtree(root(config_dir), ignore_errors=True)


def prune(config_dir: Path, *, keep: int = limits.TMP_KEEP, ttl_s: float = limits.TMP_TTL_S,
          now: float | None = None) -> list[str]:
    """24시간 넘은 것과, keep개를 넘는 오래된 것을 지운다. 지운 import id 목록."""
    r = root(config_dir)
    if not r.is_dir():
        return []
    t = time.time() if now is None else now
    dirs = []
    for d in r.iterdir():
        if d.is_dir() and ID_RE.match(d.name):
            try:
                dirs.append((d.stat().st_mtime, d))
            except OSError:
                continue
    dirs.sort(reverse=True)
    gone = []
    for i, (mtime, d) in enumerate(dirs):
        if t - mtime > ttl_s or i >= keep:
            shutil.rmtree(d, ignore_errors=True)
            gone.append(d.name)
    return gone


def write_json(folder: Path, name: str, data) -> None:
    tmp = folder / (name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(folder / name)


def read_json(folder: Path, name: str):
    return json.loads((folder / name).read_text(encoding="utf-8"))
