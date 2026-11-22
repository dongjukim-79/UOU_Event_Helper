"""행사 폴더 만들기·읽기·쓰기·목록.

행사 1건 = 폴더 1개가 원본이다(decisions.md 5번). 행사는 폴더 이름이 아니라 event.json의 id로 찾는다.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

from app.contracts import ScheduleFile, SkippedFolder
from app.events.errors import NeedsUpdate, NewerSchema, NotFound, RevisionConflict
from app.events.schema import SCHEMA_VERSION, Event, EventInput

# zoneinfo는 윈도우에 tzdata가 없을 수 있어 고정 오프셋을 쓴다(한국은 서머타임 없음).
KST = timezone(timedelta(hours=9))

EVENT_FILE = "event.json"
SCHEDULE_FILE = "schedule.json"
SUBDIRS = ("outputs", "receipts", "private", "log")
MAX_FOLDER_NAME = 60
# 지운 행사를 옮겨 두는 폴더(행사 루트 안). 다시 쓰려면 앱의 [되돌리기] 또는 이 폴더에서 꺼내 행사 루트로 옮긴다
TRASH_DIR = "지운 행사"

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def new_event_id() -> str:
    """'e_' + ULID 형태(밀리초 시각 10자 + 임의 16자). 문자열 정렬 = 시간 순."""
    ms = int(time.time() * 1000)
    ts = "".join(_CROCKFORD[(ms >> (5 * i)) & 31] for i in reversed(range(10)))
    rnd = "".join(secrets.choice(_CROCKFORD) for _ in range(16))
    return f"e_{ts}{rnd}"


def safe_folder_name(start: str, title: str) -> str:
    """'YYYY-MM-DD_행사명' — 윈도우에서도 만들 수 있는 이름으로."""
    clean = _FORBIDDEN.sub("", title)
    clean = " ".join(clean.split())  # 탭·연속 공백 정리
    name = f"{start}_{clean}"[:MAX_FOLDER_NAME].rstrip(" .")
    # 윈도우는 끝 공백·마침표를 지워 버려 다른 이름과 겹칠 수 있다
    if name.endswith("_"):
        name = f"{start}_행사"
    return name


def atomic_write_text(path: Path, text: str) -> None:
    """같은 폴더의 임시 파일에 쓴 뒤 os.replace — 중간에 끊겨도 반쪽 파일이 남지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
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


def _dump_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _migrate_1_to_2(out: dict) -> dict:
    """1 → 2: 예산 항목에 category·basis, 진행 항목에 section·note·affiliation·topic.

    모두 빈 문자열 기본값이라 값을 바꾸지 않고 키만 채운다(모델 기본값과 같다).
    목록이 아닌 이상한 값은 건드리지 않고 검증에 맡긴다.
    """
    budget = out.get("budget")
    if isinstance(budget, dict) and isinstance(budget.get("items"), list):
        budget = dict(budget)
        budget["items"] = [
            {"category": "", "basis": "", **item} if isinstance(item, dict) else item
            for item in budget["items"]
        ]
        out["budget"] = budget
    if isinstance(out.get("program"), list):
        out["program"] = [
            {"section": "", "note": "", "affiliation": "", "topic": "", **item} if isinstance(item, dict) else item
            for item in out["program"]
        ]
    return out


def migrate(raw: dict) -> dict:
    """옛 버전 event.json을 현재 버전(SCHEMA_VERSION)으로 올린다. 파일은 고치지 않는다(다음 저장 때 새 버전으로 쓴다)."""
    out = dict(raw)
    version = out.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("event.json의 schema_version 값이 올바르지 않습니다")
    if version > SCHEMA_VERSION:
        raise NewerSchema(version, SCHEMA_VERSION)
    if version == 1:
        out = _migrate_1_to_2(out)
        version = 2
    out["schema_version"] = SCHEMA_VERSION
    return out


UPDATE_NEEDED = "앱 업데이트 필요"
REIDENTIFY_FAILED = "복사된 행사 폴더에 새 id를 쓸 수 없습니다(폴더가 읽기 전용인지 확인하세요). 원본과 id가 겹쳐 목록에서 뺐습니다"


def skip_reason(e: Exception) -> tuple[str, bool]:
    """읽지 못한 행사 폴더의 (이유, 앱 업데이트 필요 여부). 이유는 화면에 그대로 보인다."""
    if isinstance(e, NewerSchema):
        return f"{UPDATE_NEEDED} — {e}", True
    if isinstance(e, ValidationError):
        first = e.errors()[0] if e.errors() else {}
        loc = ".".join(str(p) for p in first.get("loc", ())) or "event.json"
        return f"event.json 내용이 올바르지 않습니다({loc}: {first.get('msg', '형식 오류')})", False
    if isinstance(e, UnicodeDecodeError):
        return "event.json을 UTF-8로 읽을 수 없습니다", False
    if isinstance(e, json.JSONDecodeError):
        return f"event.json이 손상됐습니다(JSON {e.lineno}행 {e.colno}열)", False
    if isinstance(e, OSError):
        return f"event.json을 열 수 없습니다({type(e).__name__})", False
    return str(e) or "event.json을 읽을 수 없습니다", False


def _with_tz(dt: datetime | None) -> datetime | None:
    # 시간대가 없으면 한국 시각으로 보고, 있으면 한국 시각으로 바꾼다 — 행사일·폴더 이름이 KST 기준이라.
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _kst_event(ev: Event) -> Event:
    """손으로 고친 event.json의 다른 시간대 값도 읽을 때 KST로 맞춘다(파일은 그대로)."""
    return ev.model_copy(update={"starts_at": _with_tz(ev.starts_at), "ends_at": _with_tz(ev.ends_at)})


def _input_fields(data: EventInput) -> dict:
    fields = data.model_dump()
    fields["starts_at"] = _with_tz(data.starts_at)
    fields["ends_at"] = _with_tz(data.ends_at)
    return fields


class EventStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._cache: dict[str, str] = {}  # id → 폴더 이름 (힌트일 뿐, 읽을 때마다 확인)
        self._newer: dict[str, tuple[str, NewerSchema]] = {}  # 더 새 스키마라 못 읽은 행사 id → (폴더, 오류)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # ---- 읽기 ----------------------------------------------------------------

    def _read_event(self, folder: Path) -> Event:
        raw = json.loads((folder / EVENT_FILE).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("event.json 형식이 올바르지 않습니다")
        try:
            data = migrate(raw)
        except NewerSchema as e:
            eid = raw.get("id")
            e.event_id = eid if isinstance(eid, str) else None
            raise
        return _kst_event(Event.model_validate(data))

    def _scan(self, skipped: list[SkippedFolder] | None = None) -> list[tuple[Event, str]]:
        """행사 폴더를 훑는다. 읽지 못한 폴더는 목록에서 빼고, skipped를 주면 이유와 함께 담는다."""
        if not self.root.is_dir():
            self._newer = {}
            return []
        found: list[tuple[Event, str]] = []
        newer: dict[str, tuple[str, NewerSchema]] = {}
        for child in self.root.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            if not (child / EVENT_FILE).is_file():
                continue
            try:
                ev = self._read_event(child)
            except (OSError, ValueError, ValidationError) as e:
                if isinstance(e, NewerSchema) and e.event_id:
                    newer.setdefault(e.event_id, (child.name, e))
                if skipped is not None:
                    reason, needs_update = skip_reason(e)
                    skipped.append(SkippedFolder(folder=child.name, reason=reason, needs_update=needs_update))
                continue
            found.append((ev, child.name))
        found = self._dedupe(found, skipped)
        self._cache = {ev.id: name for ev, name in found}
        self._newer = newer
        return found

    def _dedupe(self, found: list[tuple[Event, str]],
                skipped: list[SkippedFolder] | None = None) -> list[tuple[Event, str]]:
        """폴더를 복사해 id가 겹치면 원본 하나만 그 id를 갖고, 복사본에는 새 id를 준다.

        원본은 폴더 이름이 가장 짧은 것(복사본은 ' - 복사본'·' copy'가 붙는다), 같으면 이름 순.
        디렉터리 순서와 무관하게 늘 같은 폴더를 고르려는 것이다.
        새 id를 쓰지 못한 복사본(읽기 전용 등)은 목록에서 빼되, skipped를 주면 이유와 함께 담는다.
        """
        by_id: dict[str, list[tuple[Event, str]]] = {}
        for item in found:
            by_id.setdefault(item[0].id, []).append(item)
        out: list[tuple[Event, str]] = []
        for items in by_id.values():
            items.sort(key=lambda p: (len(p[1]), p[1]))
            out.append(items[0])
            for ev, name in items[1:]:
                renewed = self._reidentify(ev, name)
                if renewed is not None:
                    out.append((renewed, name))
                elif skipped is not None:
                    skipped.append(SkippedFolder(folder=name, reason=REIDENTIFY_FAILED))
        return out

    def _reidentify(self, ev: Event, name: str) -> Event | None:
        now = now_kst()
        fresh = ev.model_copy(update={"id": new_event_id(), "revision": 1,
                                      "created_at": now, "updated_at": now})
        try:
            self._write_event(self.root / name, fresh)
        except OSError:
            return None
        return fresh

    def list(self) -> list[tuple[Event, str]]:
        return self.list_with_skipped()[0]

    def list_with_skipped(self) -> tuple[list[tuple[Event, str]], list[SkippedFolder]]:
        """(행사 목록, 읽지 못한 폴더). 읽지 못한 폴더는 폴더 이름 순."""
        skipped: list[SkippedFolder] = []
        rows = sorted(self._scan(skipped), key=lambda p: (p[0].starts_at, p[1]))
        return rows, sorted(skipped, key=lambda s: s.folder)

    def _locate(self, event_id: str) -> tuple[Event, str]:
        name = self._cache.get(event_id)
        if name is not None:
            try:
                ev = self._read_event(self.root / name)
                if ev.id == event_id:
                    return ev, name
            except (OSError, ValueError, ValidationError):
                pass
        for ev, name in self._scan():
            if ev.id == event_id:
                return ev, name
        if event_id in self._newer:
            # 더 새 앱이 저장한 행사 — 없는 행사처럼 보이지 않게 알린다(파일은 건드리지 않는다)
            folder, cause = self._newer[event_id]
            raise NeedsUpdate(cause, folder)
        raise NotFound()

    def get(self, event_id: str) -> tuple[Event, str]:
        return self._locate(event_id)

    def folder(self, event_id: str) -> Path:
        return self.root / self._locate(event_id)[1]

    @contextmanager
    def schedule_lock(self, event_id: str):
        """같은 행사의 schedule.json 읽고-고치고-쓰기를 한 프로세스 안에서 차례로 한다."""
        with self._locks_guard:
            lock = self._locks.setdefault(event_id, threading.Lock())
        with lock:
            yield

    # ---- 쓰기 ----------------------------------------------------------------

    def _write_event(self, folder: Path, event: Event) -> None:
        atomic_write_text(folder / EVENT_FILE, _dump_json(event.model_dump(mode="json")))

    def _make_folder(self, event: Event) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        base = safe_folder_name(event.start_date.isoformat(), event.title)
        n = 1
        while True:
            suffix = "" if n == 1 else f"-{n}"
            name = base[: MAX_FOLDER_NAME - len(suffix)].rstrip(" .") + suffix
            path = self.root / name
            try:
                path.mkdir()  # exist_ok=False — 동시에 만들어도 겹치지 않는다
                return path
            except FileExistsError:
                n += 1

    def create(self, data: EventInput) -> tuple[Event, str]:
        now = now_kst()
        event = Event(
            schema_version=SCHEMA_VERSION,
            id=new_event_id(),
            revision=1,
            created_at=now,
            updated_at=now,
            **_input_fields(data),
        )
        folder = self._make_folder(event)
        for sub in SUBDIRS:
            (folder / sub).mkdir(exist_ok=True)
        self._write_event(folder, event)
        self._cache[event.id] = folder.name
        return event, folder.name

    def update(self, event_id: str, data: EventInput, expected_revision: int) -> Event:
        current, name = self._locate(event_id)
        if current.revision != expected_revision:
            raise RevisionConflict()
        event = Event(
            schema_version=SCHEMA_VERSION,
            id=current.id,
            revision=current.revision + 1,
            created_at=current.created_at,
            updated_at=now_kst(),
            **_input_fields(data),
        )
        # 제목·날짜가 바뀌어도 폴더 이름은 그대로 — 공유 폴더 경로가 흔들리지 않게
        self._write_event(self.root / name, event)
        return event

    # ---- 지운 행사(되돌릴 수 있게 옮겨 두기) ---------------------------------------

    @property
    def trash_dir(self) -> Path:
        return self.root / TRASH_DIR

    def _free_name(self, parent: Path, name: str) -> Path:
        n = 1
        while True:
            suffix = "" if n == 1 else f"-{n}"
            path = parent / (name[: MAX_FOLDER_NAME - len(suffix)].rstrip(" .") + suffix)
            if not path.exists():
                return path
            n += 1

    def trash(self, event_id: str) -> str:
        """행사 폴더를 행사 루트 안 '지운 행사' 폴더로 옮긴다(지우지 않는다). 옮긴 폴더 이름을 돌려준다.
        '지운 행사' 폴더에는 event.json이 바로 없으므로 목록에 나오지 않는다(_scan은 한 단계만 본다)."""
        _, name = self._locate(event_id)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        dest = self._free_name(self.trash_dir, name)
        os.replace(self.root / name, dest)
        self._cache.pop(event_id, None)
        return dest.name

    def list_trash(self) -> list[tuple[str, Event | None]]:
        """(지운 행사 폴더 이름, 읽은 행사 또는 None). 이름 순."""
        if not self.trash_dir.is_dir():
            return []
        out: list[tuple[str, Event | None]] = []
        for child in sorted(self.trash_dir.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or not (child / EVENT_FILE).is_file():
                continue
            try:
                ev: Event | None = self._read_event(child)
            except (OSError, ValueError, ValidationError):
                ev = None
            out.append((child.name, ev))
        return out

    def restore(self, trash_name: str) -> str:
        """'지운 행사'의 폴더를 행사 루트로 되돌린다. 되돌린 폴더 이름을 돌려준다."""
        if not trash_name or "/" in trash_name or "\\" in trash_name or trash_name in (".", ".."):
            raise NotFound("지운 행사를 찾을 수 없습니다.")
        src = self.trash_dir / trash_name
        if not (src.is_dir() and (src / EVENT_FILE).is_file()):
            raise NotFound("지운 행사를 찾을 수 없습니다.")
        dest = self._free_name(self.root, trash_name)
        os.replace(src, dest)
        return dest.name

    # ---- 일정 상태 -------------------------------------------------------------

    def read_schedule(self, event_id: str, folder: str | None = None) -> ScheduleFile:
        """folder(폴더 이름)를 주면 다시 찾지 않는다 — 목록에서 이미 찾은 경우."""
        path = (self.root / folder if folder else self.folder(event_id)) / SCHEDULE_FILE
        if not path.is_file():
            return ScheduleFile()
        try:
            return ScheduleFile.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValidationError, UnicodeDecodeError) as e:
            raise ValueError("schedule.json을 읽을 수 없습니다. 파일이 손상되었는지 확인해 주세요") from e

    def write_schedule(self, event_id: str, sf: ScheduleFile) -> None:
        path = self.folder(event_id) / SCHEDULE_FILE
        atomic_write_text(path, _dump_json(sf.model_dump(mode="json")))
