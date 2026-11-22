"""안전한 zip 풀기(docs/event-import-design.md 2-3).

`bundles/store.py`의 `import_zip`과 같은 검사를 일반화했다(묶음 코드는 건드리지 않는다 — 나중에 묶음이 이 함수를 쓰게 합친다).
- 앞 4바이트 PK\\x03\\x04, 깨진 zip, 경로 탈출(절대·역슬래시·콜론·..·NUL), 심볼릭 링크 → ZipRejected(422)
- 항목 수·푼 합계·크기 거짓말(헤더보다 많이 읽힘) → ZipSkipped(그 zip만 건너뜀)
- 파일 하나가 FILE_LIMIT를 넘거나 zip 안 zip이면 그 항목만 건너뛴다(skipped 목록)
- UTF-8 표시(flag_bits & 0x800)가 없는 이름은 cp437 → cp949로 되살려 본다(한글 윈도우 압축)
- 최상위 폴더가 하나뿐이면 벗긴다
"""
from __future__ import annotations

import io
import re
import stat
import zipfile
import zlib
from dataclasses import dataclass, field

from app.importer import limits

ZIP_CORRUPT = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError)
JUNK = re.compile(r"(^|/)(__MACOSX/|\.DS_Store$|Thumbs\.db$|desktop\.ini$)", re.I)


class ZipRejected(Exception):
    """요청 전체를 422로 막는 zip(깨짐·경로 탈출·링크). 메시지는 화면 문구."""


class ZipSkipped(Exception):
    """그 zip만 건너뛴다(한도 초과·크기 거짓말). 메시지는 ImportSource.reason."""


@dataclass
class ZipContent:
    files: list[tuple[str, bytes]] = field(default_factory=list)      # (zip 안 상대 경로, 바이트)
    skipped: list[tuple[str, str]] = field(default_factory=list)      # (zip 안 상대 경로, 이유)


def entry_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("cp949")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name


def _bad_path(name: str) -> bool:
    return (name.startswith(("/", "\\")) or "\\" in name or ":" in name
            or ".." in name.split("/") or "\0" in name)


def extract(data: bytes) -> ZipContent:
    if len(data) > limits.ZIP_LIMIT:
        raise ZipSkipped("압축 파일이 50MB를 넘어 가져오지 않았습니다 — 나눠서 넣어 주세요")
    if data[:4] != b"PK\x03\x04":
        raise ZipRejected("zip 파일이 아니거나 손상되었습니다.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except ZIP_CORRUPT as e:
        raise ZipRejected("zip 파일이 손상되었습니다.") from e
    if len(infos) > limits.ZIP_ENTRIES:
        raise ZipSkipped(f"압축 파일 안 파일이 {limits.ZIP_ENTRIES}개를 넘어 가져오지 않았습니다 — 나눠서 넣어 주세요")
    out = ZipContent()
    entries: list[tuple[str, zipfile.ZipInfo]] = []
    total = 0
    for info in infos:
        name = entry_name(info)
        if _bad_path(name):
            raise ZipRejected(f"zip 안 경로가 바깥을 가리킵니다: {name[:80]}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise ZipRejected(f"zip 안에 링크 파일이 있어 가져오지 않았습니다: {name[:80]}")
        if info.is_dir() or JUNK.search(name):
            continue
        total += info.file_size
        if total > limits.ZIP_TOTAL:
            raise ZipSkipped("압축을 풀면 150MB를 넘어 가져오지 않았습니다 — 나눠서 넣어 주세요")
        entries.append((name, info))
    tops = {n.split("/", 1)[0] for n, _ in entries}
    if len(tops) == 1 and all("/" in n for n, _ in entries):
        prefix = next(iter(tops)) + "/"
        entries = [(n[len(prefix):], i) for n, i in entries]
    for name, info in entries:
        if name.lower().endswith(".zip"):
            out.skipped.append((name, "압축 파일 안의 압축 파일은 풀지 않습니다"))
            continue
        if info.file_size > limits.FILE_LIMIT:
            out.skipped.append((name, "파일이 너무 큽니다(30MB 넘음)"))
            continue
        try:
            with zf.open(info) as f:
                body = f.read(info.file_size + 1)
        except ZIP_CORRUPT as e:
            raise ZipRejected(f"zip 파일이 손상되었습니다: {name[:80]}") from e
        if len(body) > info.file_size:
            raise ZipSkipped("압축 파일 안 크기가 맞지 않아 가져오지 않았습니다")
        out.files.append((name, body))
    return out
