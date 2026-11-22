"""가져오기 받기(docs/event-import-design.md 2-3·2-4·2-5·5-1).

- multipart 읽기: `receipts_api._read_uploads` 방식(Content-Length 선검사, 스트림 누적 상한, 파일 수 상한).
- `paths`는 `files`와 같은 순서·같은 개수. `\\`는 `/`로 바꾸고 `..`·절대 경로·드라이브·NUL은 422.
- zip은 여기서 푼다(ziputil). 그 뒤로는 폴더 업로드와 똑같이 다룬다.
- 이전 행사 폴더(`<폴더>/event.json` + outputs/·schedule.json·private/ 또는 Event 모양)는 **서버 허용 목록**만 남기고
  나머지 바이트는 메모리에서 바로 버린다(명단·영수증·내보낸 파일이 디스크·AI·결과에 들어갈 길이 없다).
- 이전 행사 폴더 밖이라도 `private/`·`receipts/`·`지운 행사/` 아래 파일은 읽지 않는다(브라우저 거르기를 믿지 않는다).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.importer import limits, ziputil

# 확장자 → 읽기 갈래. pdf는 글이 있는지 보고 pdf_text/pdf_scan으로 나눈다(convert)
EXT_KIND: dict[str, str] = {
    ".hwp": "hwp", ".hwpx": "hwpx", ".docx": "docx", ".xlsx": "xlsx", ".xls": "xls", ".pptx": "pptx",
    ".pdf": "pdf", ".jpg": "image", ".jpeg": "image", ".png": "image", ".webp": "image",
    ".heic": "image", ".heif": "image", ".txt": "text", ".md": "text", ".csv": "text",
}
PRIVATE_DIRS = ("private", "receipts", "exports", "generations", "log", "지운 행사")
PRIOR_MARKERS = ("outputs", "schedule.json", "private")

# 이전 행사 폴더 안에서 쓰는 파일(2-4 허용 목록). 그 밖은 버린다
_PRIOR_ALLOWED = re.compile(r"^(event\.json|schedule\.json|outputs/[a-z_]+/(inputs\.json|document\.md))$")
_DRIVE = re.compile(r"^[A-Za-z]:")


class IntakeError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class Upload:
    path: str                       # 정규화한 상대 경로
    name: str                       # 파일 이름(경로 끝)
    data: bytes = b""
    too_large: bool = False


@dataclass
class Item:
    """읽을 차례인 파일 하나(문서 자료). kind None이면 읽을 수 없는 형식."""
    path: str
    name: str
    kind: str | None
    data: bytes = b""
    skip_reason: str = ""


@dataclass
class PriorFolder:
    root: str                       # 상대 경로의 폴더 앞부분('2026 공유회' 또는 '')
    files: dict[str, bytes] = field(default_factory=dict)   # 폴더 안 상대 경로 → 바이트(허용 목록만)
    dropped: int = 0


@dataclass
class Intake:
    items: list[Item] = field(default_factory=list)
    prior: PriorFolder | None = None


def normalize_path(raw: str, fallback: str) -> str:
    p = (raw or "").replace("\\", "/").strip()
    if not p:
        p = fallback
    if "\0" in p or p.startswith("/") or _DRIVE.match(p):
        raise IntakeError(422, "invalid", "파일 위치가 올바르지 않습니다(절대 경로는 받지 않습니다).")
    parts = [s for s in p.split("/") if s not in ("", ".")]
    if any(s == ".." for s in parts) or not parts:
        raise IntakeError(422, "invalid", "파일 위치가 올바르지 않습니다(상위 폴더 경로는 받지 않습니다).")
    return "/".join(parts)


def kind_of(name: str) -> str | None:
    if name.lower().endswith(".zip"):
        return "zip"
    return EXT_KIND.get(PurePosixPath(name.lower()).suffix)


def is_junk(path: str) -> bool:
    return bool(ziputil.JUNK.search(path)) or any(s.startswith(".") for s in path.split("/"))


def in_private_dir(path: str) -> bool:
    return any(s in PRIVATE_DIRS for s in path.split("/")[:-1])


# ---- multipart -----------------------------------------------------------------------------

async def read_uploads(request) -> list[Upload]:
    """요청 본문을 읽어 Upload 목록. 413(너무 큼·너무 많음)·422(모양 틀림)는 IntakeError."""
    from starlette.datastructures import UploadFile
    from starlette.requests import Request

    cap = limits.REQUEST_LIMIT + limits.MULTIPART_OVERHEAD
    too_big = IntakeError(413, "too_large", "한 번에 넣는 자료가 너무 큽니다(100MB 넘음) — 나눠서 넣어 주세요.")
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > cap:
        raise too_big
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise IntakeError(422, "invalid", "multipart/form-data로 보내야 합니다.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > cap:
            raise too_big
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": bytes(body), "more_body": False}

    sub = Request(request.scope, receive)
    try:
        form = await sub.form(max_files=limits.MAX_FILES * 2 + 1, max_fields=limits.MAX_FILES * 2 + 8)
    except Exception as e:
        raise IntakeError(422, "invalid", "올린 내용을 읽지 못했습니다(파일 수가 너무 많거나 형식이 다릅니다).") from e
    files: list[tuple[str, bytes, bool]] = []
    paths: list[str] = []
    try:
        for key, value in form.multi_items():
            if key == "files" and isinstance(value, UploadFile):
                if len(files) >= limits.MAX_FILES:
                    raise IntakeError(413, "too_large",
                                      "한 번에 넣는 파일이 너무 많습니다 — 폴더를 나눠 넣으세요.")
                name = value.filename or ""
                cap_one = limits.ZIP_LIMIT if name.lower().endswith(".zip") else limits.FILE_LIMIT
                data = await value.read(cap_one + 1)
                files.append((name, b"" if len(data) > cap_one else data, len(data) > cap_one))
            elif key == "paths" and isinstance(value, str):
                paths.append(value)
            elif key in ("files", "paths"):
                raise IntakeError(422, "invalid", "files는 파일, paths는 글로 보내야 합니다.")
    finally:
        await form.close()
    if not files:
        raise IntakeError(422, "invalid", "가져올 파일이 없습니다.")
    if len(paths) != len(files):
        raise IntakeError(422, "invalid", "파일과 파일 위치(paths)의 개수가 다릅니다.")
    out: list[Upload] = []
    for (name, data, big), raw_path in zip(files, paths):
        base = PurePosixPath((name or "").replace("\\", "/")).name or "이름 없음"
        path = normalize_path(raw_path, base)
        out.append(Upload(path=path, name=PurePosixPath(path).name, data=data, too_large=big))
    return out


# ---- 펼치기·나누기 ---------------------------------------------------------------------------

def expand(uploads: list[Upload]) -> list[Item]:
    """zip을 풀어 파일 목록으로. ZipRejected는 IntakeError(422)로 올린다."""
    out: list[Item] = []
    for up in uploads:
        if is_junk(up.path):
            continue
        k = kind_of(up.name)
        if up.too_large:
            out.append(Item(up.path, up.name, None if k == "zip" else k,
                            skip_reason="파일이 너무 큽니다" + ("(50MB 넘음)" if k == "zip" else "(30MB 넘음)")))
            continue
        if k != "zip":
            out.append(Item(up.path, up.name, k, up.data))
            continue
        try:
            content = ziputil.extract(up.data)
        except ziputil.ZipRejected as e:
            raise IntakeError(422, "invalid", f"{up.name}: {e}") from e
        except ziputil.ZipSkipped as e:
            out.append(Item(up.path, up.name, None, skip_reason=str(e)))
            continue
        for rel, data in content.files:
            path = f"{up.path}/{rel}"
            if is_junk(path):
                continue
            name = PurePosixPath(rel).name
            out.append(Item(path, name, kind_of(name), data))
        for rel, reason in content.skipped:
            out.append(Item(f"{up.path}/{rel}", PurePosixPath(rel).name, None, skip_reason=reason))
    if len(out) > limits.MAX_FILES * 3:
        raise IntakeError(413, "too_large", "한 번에 넣는 파일이 너무 많습니다 — 폴더를 나눠 넣으세요.")
    return out


def _looks_like_event(data: bytes) -> bool:
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(raw, dict) and {"id", "title", "starts_at"} <= set(raw)


def find_prior_roots(items: list[Item]) -> list[str]:
    """이전 행사 폴더 루트(상대 경로 앞부분). 깊이는 event.json 위 폴더 2단계까지."""
    paths = {it.path for it in items}
    roots: list[str] = []
    for it in items:
        parts = it.path.split("/")
        if parts[-1] != "event.json" or len(parts) - 1 > 2:
            continue
        root = "/".join(parts[:-1])
        prefix = root + "/" if root else ""
        marked = any(p.startswith(prefix + m + "/") or p == prefix + m for p in paths for m in PRIOR_MARKERS)
        if marked or _looks_like_event(it.data):
            roots.append(root)
    return sorted(set(roots))


def split(items: list[Item]) -> Intake:
    """이전 행사 폴더 허용 목록과 문서 자료로 나눈다. 이전 행사 폴더가 둘 이상이면 422."""
    roots = find_prior_roots(items)
    if len(roots) > 1:
        raise IntakeError(422, "invalid", "지난 행사는 한 번에 하나만 넣어 주세요.")
    out = Intake()
    root = roots[0] if roots else None
    if root is not None:
        out.prior = PriorFolder(root=root)
    prefix = None if root is None else (root + "/" if root else "")
    for it in items:
        # 루트가 ''(낱개 event.json)이면 허용 목록 경로만 그 폴더로 보고, 다른 낱개 파일은 문서 자료로 둔다
        inside = prefix is not None and it.path.startswith(prefix) and (
            prefix != "" or bool(_PRIOR_ALLOWED.match(it.path)) or it.path.split("/")[0] in PRIOR_MARKERS)
        if inside:
            rel = it.path[len(prefix):]
            if _PRIOR_ALLOWED.match(rel):
                out.prior.files[rel] = it.data      # type: ignore[union-attr]
            else:
                out.prior.dropped += 1              # type: ignore[union-attr]
            continue
        if in_private_dir(it.path):
            out.items.append(Item(it.path, it.name, None, skip_reason="명단·영수증 폴더라 가져오지 않았습니다"))
            continue
        if it.kind is None and not it.skip_reason:
            it.skip_reason = "읽을 수 없는 형식입니다"
        out.items.append(it)
    return out
