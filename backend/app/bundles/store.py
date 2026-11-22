"""양식 묶음 저장소(docs/stage2-design.md 4장).

- 사용자 묶음은 설정 폴더 `<config>/bundles/<id>/`에 둔다(결정 18: 실제 결재 문서 견본은 각자 PC에만).
- 내장 예시 묶음(`example-default`)은 이 패키지의 `builtin/`에 있고 읽기 전용이다. 복제만 된다.
- 견본은 정제본만 저장한다. 원본은 디스크에 남기지 않는다(.hwp 변환도 임시 폴더에서 하고 지운다).
- 동료와는 zip 내보내기·가져오기로 주고받는다. 가져올 때 경로 탈출·크기·확장자를 검사하고 견본을 다시 정제한다.

폴더 구성:
    bundle.json          TemplateBundle(options 포함)
    official.json        OfficialHead(미리보기 두문만)
    kinds/<모듈>.hwpx    정제한 견본
    roles/<모듈>.json    kordoc pack build 역할 표(kinds.report 항목)
    skeleton/<모듈>.md   골격 덮어쓰기(절 제목·순서만)
    guide/<모듈>.md      추가 지침(덧붙임)
    assets/logo.svg      로고(선택)
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from app.bundles import kordoc_adapter, sanitize, skeleton
from app.bundles.models import BundleUpdate
from app.contracts import BundleOptions, BundleView, OfficialHead, TemplateBundle

BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
BUILTIN_ID = "example-default"

TEMPLATE_MAX_BYTES = 20 * 1024 * 1024      # 견본 20MB (5-3)
ZIP_MAX_BYTES = 50 * 1024 * 1024           # 묶음 zip 50MB (5-3)
ZIP_MAX_ENTRIES = 200
ZIP_MAX_TOTAL = 120 * 1024 * 1024          # 풀었을 때 합계
GUIDE_MAX_CHARS = 4000
LOGO_MAX_BYTES = 512 * 1024

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_BUNDLE_FILE = re.compile(
    r"^(?:bundle\.json|options\.json|official\.json|assets/logo\.svg"
    r"|kinds/(?P<k>[a-z_]{1,30})\.hwpx|roles/(?P<r>[a-z_]{1,30})\.json"
    r"|skeleton/(?P<s>[a-z_]{1,30})\.md|guide/(?P<g>[a-z_]{1,30})\.md)$"
)
_JUNK = re.compile(r"(^|/)(__MACOSX/|\.DS_Store$|Thumbs\.db$|desktop\.ini$)")

# kordoc pack 역할 → 화면 이름
ROLE_NAMES = {
    "title": "제목표", "subtitle": "부제", "contact": "담당 칸", "summary": "요약 상자", "chapter": "장 띠",
    "band": "참고 띠", "table": "표", "body": "본문 문단", "ref": "※ 참고",
    "L0": "□ 1단계", "L1": "ㅇ 2단계", "L2": "- 3단계", "L3": "· 4단계",
}

# 역할 표(roles/<모듈>.json)에 남기는 키. roles·missing은 알려진 역할 이름 목록만 받는다
_ROLE_KEYS = ("roles", "missing", "images", "bandItem", "contactInTitle", "headBox", "bareSyms")
_ZIP_CORRUPT = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError)

# 기안문(공문) 꼴 견본 판정용 글 조각 — 이런 견본은 --template로 쓸 수 없다(4-3, 실측)
_OFFICIAL_SIGNS = ("수신", "제목", "기안자", "검토자", "결재권자", "시행", "접수", "생산등록번호", "결재일", "공개구분")


def doc_modules() -> list[str]:
    """견본·지침·골격을 둘 수 있는 모듈(글 문서 6종). 7단계: AI part가 둘인 모듈의 main 밖 part 지침 열쇠
    (결과보고 1장 요약 'report_summary' — pipeline.context.prompt_key)도 골격·지침을 둘 수 있다(3-1-5 구현 차이)."""
    from app.docs.store import AI_PARTS
    from app.modules.registry import MODULES
    ids = [m.id for m in MODULES if m.doc_kind]
    return ids + [f"{mid}_{p}" for mid, parts in AI_PARTS.items() if mid in ids for p in parts if p != "main"]


class BundleError(Exception):
    """API 오류로 나가는 묶음 오류. 메시지는 화면에 그대로 보여줄 한국어."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class KindResult:
    module_id: str
    missing_roles: list[str]
    warnings: list[str] = field(default_factory=list)
    dropped_files: list[str] = field(default_factory=list)
    removed_elements: dict[str, int] = field(default_factory=dict)


@dataclass
class ResolvedBundle:
    """생성·내보내기가 쓰는 묶음. 요청한 묶음이 이 PC에 없으면 내장 묶음으로 대신한다(4-2)."""
    id: str
    path: Path
    builtin: bool
    bundle: TemplateBundle
    sha256: str
    requested: str
    fallback: bool = False

    @property
    def fallback_message(self) -> str | None:
        if not self.fallback:
            return None
        return f"묶음 '{self.requested}' 없음, 기본 묶음으로 만듦"

    def template_path(self, module: str) -> Path | None:
        p = self.path / "kinds" / f"{module}.hwpx"
        return p if p.is_file() else None

    def guide(self, module: str) -> str:
        return _read_text(self.path / "guide" / f"{module}.md")

    def skeleton(self, module: str) -> str | None:
        """덮어쓴 골격. 없으면 None(기본 골격을 쓴다)."""
        p = self.path / "skeleton" / f"{module}.md"
        return p.read_text(encoding="utf-8") if p.is_file() else None

    def official(self) -> OfficialHead | None:
        return _read_official(self.path)

    @property
    def options(self) -> BundleOptions:
        return self.bundle.options


# ---- 파일 도우미 -------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _write_bytes(path: Path, data: bytes) -> None:
    """같은 폴더 임시 파일에 쓰고 바꿔치기.

    하위 폴더(kinds/ 등) 하나만 만든다. 묶음 폴더 자체는 만들지 않는다 — 지운 묶음이 되살아나지 않게.
    """
    path.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_text(path: Path, text: str) -> None:
    _write_bytes(path, text.replace("\r\n", "\n").encode("utf-8"))


def _read_official(path: Path) -> OfficialHead | None:
    p = path / "official.json"
    if not p.is_file():
        return None
    try:
        return OfficialHead.model_validate_json(p.read_text(encoding="utf-8"))
    except (ValidationError, UnicodeDecodeError):
        return None


def tree_sha256(path: Path) -> str:
    """묶음 폴더 전체 해시(파일 경로+내용). 바뀜 판정(양식 묶음 바뀜 항목)에 쓴다."""
    h = hashlib.sha256()
    if path.is_dir():
        files = sorted(p for p in path.rglob("*") if p.is_file() and not p.name.startswith("."))
        for p in files:
            rel = p.relative_to(path).as_posix()
            h.update(rel.encode("utf-8") + b"\0")
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _clean_roles(data: object) -> dict | None:
    """역할 표를 허용한 꼴로 거른다. 쓸 수 없으면 None.

    roles·missing은 알려진 역할 이름(ROLE_NAMES)의 문자열 목록만, 나머지 키는 짧은 값만 남긴다.
    """
    if not isinstance(data, dict):
        return None
    out: dict = {}
    for k in _ROLE_KEYS:
        if k not in data:
            continue
        v = data[k]
        if k in ("roles", "missing"):
            if not isinstance(v, list):
                return None
            out[k] = [r for r in v if isinstance(r, str) and r in ROLE_NAMES][:50]
        elif v is None or isinstance(v, (bool, int, float)):
            out[k] = v
        elif isinstance(v, str) and len(v) <= 80:
            out[k] = v
        elif isinstance(v, list) and len(v) <= 50 and all(
                isinstance(x, (bool, int, float)) or (isinstance(x, str) and len(x) <= 80) for x in v):
            out[k] = v
    return out


def _is_official_form(texts: list[str]) -> bool:
    head = [t.strip() for t in texts[:60]]
    hits = {s for s in _OFFICIAL_SIGNS for t in head if t == s or t.startswith(s + " ") or t.startswith(s + "\t")}
    return len(hits) >= 2


def _detect_hwp(data: bytes, filename: str) -> str:
    """'hwpx' | 'hwp5'. 그 밖은 거부."""
    name = filename.lower()
    if data[:8] == bytes.fromhex("D0CF11E0A1B11AE1"):
        return "hwp5"
    if data[:17] == b"HWP Document File":
        raise BundleError(422, "invalid", "HWP 3.x 파일은 견본으로 쓸 수 없습니다. 한글에서 'HWPX(.hwpx)'로 다시 저장해 올리세요.")
    if data[:4] == b"PK\x03\x04":
        return "hwpx"
    if name.endswith((".hwp", ".hwpx")):
        raise BundleError(422, "invalid", "한글 파일을 읽지 못했습니다. 파일이 손상되었는지 확인하세요.")
    raise BundleError(422, "invalid", "견본은 .hwpx 또는 .hwp 파일만 올릴 수 있습니다.")


def _check_svg(data: bytes) -> None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise BundleError(422, "invalid", "로고(assets/logo.svg)를 읽지 못했습니다.") from e
    low = text.lower()
    if "<svg" not in low:
        raise BundleError(422, "invalid", "로고(assets/logo.svg)가 SVG 파일이 아닙니다.")
    if re.search(r"<script|<foreignobject|javascript:|<!entity|<!doctype|\son[a-z]+\s*=", low):
        raise BundleError(422, "invalid", "로고(assets/logo.svg)에 스크립트나 외부 참조가 있어 가져오지 않았습니다.")


# ---- 저장소 ------------------------------------------------------------------

_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def _lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


@contextmanager
def _guard(path: Path):
    """묶음 잠금을 잡고, 그사이 지워졌으면 404로 끝낸다(지운 묶음 폴더가 되살아나지 않게)."""
    with _lock_for(path):
        if not (path / "bundle.json").is_file():
            raise BundleError(404, "not_found", f"양식 묶음 '{path.name}'을 찾을 수 없습니다.")
        yield


class BundleStore:
    def __init__(self, config_dir: Path, *, builtin_dir: Path | None = None, node_path: str | None = None):
        self.root = Path(config_dir) / "bundles"
        self.builtin_dir = Path(builtin_dir) if builtin_dir else BUILTIN_DIR
        self.node_path = node_path

    # ---- 찾기 ----
    def _builtin_ids(self) -> list[str]:
        if not self.builtin_dir.is_dir():
            return []
        return sorted(p.name for p in self.builtin_dir.iterdir() if (p / "bundle.json").is_file())

    def is_builtin(self, bundle_id: str) -> bool:
        return bundle_id in self._builtin_ids()

    def _path(self, bundle_id: str) -> Path:
        if not _ID.match(bundle_id or ""):
            raise BundleError(404, "not_found", "양식 묶음을 찾을 수 없습니다.")
        if self.is_builtin(bundle_id):
            return self.builtin_dir / bundle_id
        p = self.root / bundle_id
        if not (p / "bundle.json").is_file():
            raise BundleError(404, "not_found", f"양식 묶음 '{bundle_id}'을 찾을 수 없습니다.")
        return p

    def _writable(self, bundle_id: str) -> Path:
        p = self._path(bundle_id)
        if self.is_builtin(bundle_id):
            raise BundleError(403, "forbidden", "내장 묶음은 고치거나 지울 수 없습니다. 복제한 뒤 고치세요.")
        return p

    def _module(self, module: str) -> str:
        if module not in doc_modules():
            raise BundleError(404, "not_found", f"'{module}'은 양식 묶음에 둘 수 있는 문서 종류가 아닙니다.")
        return module

    def _load(self, path: Path) -> TemplateBundle:
        try:
            b = TemplateBundle.model_validate_json((path / "bundle.json").read_text(encoding="utf-8"))
        except (ValidationError, UnicodeDecodeError, OSError) as e:
            raise BundleError(500, "invalid", f"양식 묶음 파일(bundle.json)을 읽지 못했습니다: {path.name}") from e
        builtin = path.parent == self.builtin_dir
        # 폴더 이름과 실제 견본 파일이 기준이다(파일을 손으로 옮겨도 어긋나지 않게)
        kinds = sorted(p.stem for p in (path / "kinds").glob("*.hwpx")) if (path / "kinds").is_dir() else []
        return b.model_copy(update={"id": path.name, "builtin": builtin, "kinds": kinds})

    def get(self, bundle_id: str) -> TemplateBundle:
        return self._load(self._path(bundle_id))

    def official(self, bundle_id: str) -> OfficialHead | None:
        return _read_official(self._path(bundle_id))

    def sha256(self, bundle_id: str) -> str:
        return tree_sha256(self._path(bundle_id))

    def view(self, bundle_id: str) -> BundleView:
        path = self._path(bundle_id)
        b = self._load(path)
        mods = doc_modules()
        guidance = [m for m in mods if _read_text(path / "guide" / f"{m}.md").strip()]
        overrides = [m for m in mods if (path / "skeleton" / f"{m}.md").is_file()]
        missing: dict[str, list[str]] = {}
        for m in b.kinds:
            roles = self._roles(path, m)
            if roles is not None:
                missing[m] = [ROLE_NAMES[r] for r in roles.get("missing", [])]
        return BundleView(id=b.id, name=b.name, builtin=b.builtin, kinds=b.kinds, guidance=guidance,
                          skeleton_overrides=overrides, missing_roles=missing,
                          has_official=(path / "official.json").is_file(), sha256=tree_sha256(path))

    def list(self) -> list[BundleView]:
        out = [self.view(i) for i in self._builtin_ids()]
        if self.root.is_dir():
            for p in sorted(self.root.iterdir(), key=lambda x: x.name):
                if p.is_dir() and _ID.match(p.name) and (p / "bundle.json").is_file() and not self.is_builtin(p.name):
                    try:
                        out.append(self.view(p.name))
                    except (BundleError, ValidationError, ValueError, TypeError, OSError):
                        continue   # 깨진 묶음 하나 때문에 목록 전체가 막히지 않게
        return out

    def resolve(self, bundle_id: str | None) -> ResolvedBundle:
        """생성·내보내기용. 없거나 깨진 묶음이면 내장 묶음으로 대신하고 fallback=True."""
        requested = bundle_id or BUILTIN_ID
        try:
            path = self._path(requested)
            b = self._load(path)
            return ResolvedBundle(id=b.id, path=path, builtin=b.builtin, bundle=b, sha256=tree_sha256(path),
                                  requested=requested)
        except BundleError:
            path = self.builtin_dir / BUILTIN_ID
            b = self._load(path)
            return ResolvedBundle(id=b.id, path=path, builtin=True, bundle=b, sha256=tree_sha256(path),
                                  requested=requested, fallback=requested != BUILTIN_ID)

    # ---- 만들기·고치기·지우기 ----
    def _new_id(self) -> str:
        while True:
            cand = "b-" + secrets.token_hex(4)
            if not (self.root / cand).exists() and not self.is_builtin(cand):
                return cand

    def create(self, name: str, from_id: str | None = None) -> TemplateBundle:
        now = _now()
        new_id = self._new_id()
        dest = self.root / new_id
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".new-", dir=self.root))
        try:
            if from_id:
                src_path = self._path(from_id)
                src = self._load(src_path)
                shutil.copytree(src_path, tmp, dirs_exist_ok=True)
                b = src.model_copy(update={"id": new_id, "name": name.strip(), "builtin": False,
                                           "created_at": now, "updated_at": now})
            else:
                b = TemplateBundle(id=new_id, name=name.strip(), created_at=now, updated_at=now)
            _write_text(tmp / "bundle.json", b.model_dump_json(indent=2))
            os.replace(tmp, dest)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return self._load(dest)

    def _save_bundle(self, path: Path, b: TemplateBundle) -> None:
        b = b.model_copy(update={"builtin": False, "updated_at": _now()})
        _write_text(path / "bundle.json", b.model_dump_json(indent=2))

    def update(self, bundle_id: str, patch: BundleUpdate) -> TemplateBundle:
        path = self._writable(bundle_id)
        with _guard(path):
            b = self._load(path)
            upd = {k: v for k, v in patch.model_dump(exclude_unset=True).items()
                   if k in ("name", "org_label", "dept_label", "funding_label") and v is not None}
            if patch.options is not None:
                upd["options"] = patch.options
            b = b.model_copy(update=upd)
            if patch.clear_official:
                (path / "official.json").unlink(missing_ok=True)
            elif patch.official is not None:
                _write_text(path / "official.json", patch.official.model_dump_json(indent=2))
            self._save_bundle(path, b)
        return self._load(path)

    def delete(self, bundle_id: str) -> None:
        path = self._writable(bundle_id)
        with _guard(path):
            trash = self.root / f".del-{bundle_id}-{secrets.token_hex(3)}"
            os.replace(path, trash)
            shutil.rmtree(trash, ignore_errors=True)

    # ---- 견본 ----
    def _roles(self, path: Path, module: str) -> dict | None:
        p = path / "roles" / f"{module}.json"
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return None
        return _clean_roles(data)

    def prepare_template(self, data: bytes, filename: str = "") -> tuple[sanitize.SanitizeResult, list[str]]:
        """견본 바이트 → 정제본(저장하지 않음). put_kind와 미리보기(올린 견본으로 바로 그리기)가 같이 쓴다."""
        if len(data) > TEMPLATE_MAX_BYTES:
            raise BundleError(413, "too_large", "견본 파일이 20MB를 넘습니다.")
        warnings: list[str] = []
        kind = _detect_hwp(data, filename)
        if kind == "hwp5":
            try:
                data = kordoc_adapter.to_hwpx(data, node_path=self.node_path)
            except kordoc_adapter.KordocUnavailable as e:
                raise BundleError(503, "exporter", f"{e} .hwp 대신 한글에서 HWPX(.hwpx)로 저장해 올려도 됩니다.") from e
            except kordoc_adapter.KordocFailed as e:
                raise BundleError(422, "invalid", str(e)) from e
            warnings.append("HWP를 HWPX로 바꿔 저장했습니다. 미리보기로 서식이 맞는지 확인하세요.")
        try:
            raw_texts = sanitize.visible_texts(data)
            if _is_official_form(raw_texts):
                raise BundleError(422, "official_form",
                                  "기안문(공문) 꼴 견본은 서식 견본으로 쓸 수 없습니다(두문·결문이 사라지고 번호가 바뀜). "
                                  "공문은 '공문 미리보기 두문'(기관명·수신)만 입력하세요.")
            result = sanitize.sanitize_hwpx(data)
        except sanitize.SanitizeError as e:
            raise BundleError(422, "invalid", str(e)) from e
        left = sanitize.leftover_texts(result.data)
        if left:
            # 정제가 덜 됐으면 저장하지 않는다(안전 쪽으로 실패)
            raise BundleError(422, "invalid", "견본에서 본문 글을 모두 지우지 못해 저장하지 않았습니다.")
        return result, warnings

    def put_kind(self, bundle_id: str, module: str, data: bytes, filename: str = "") -> KindResult:
        """견본 올리기: (.hwp면 HWPX로 변환) → 기안문 꼴 판정 → 정제 → 역할 표 → 정제본만 저장."""
        path = self._writable(bundle_id)
        self._module(module)
        result, warnings = self.prepare_template(data, filename)
        del data   # 원본 바이트를 더 들고 있지 않는다
        roles: dict | None = None
        if kordoc_adapter.available(self.node_path):
            try:
                roles = kordoc_adapter.pack_roles(result.data, node_path=self.node_path)
            except (kordoc_adapter.KordocUnavailable, kordoc_adapter.KordocFailed) as e:
                warnings.append(f"서식 역할 표를 만들지 못했습니다: {e}")
        else:
            warnings.append("kordoc이 없어 서식 역할 표(없는 역할 목록)를 만들지 못했습니다.")
        with _guard(path):
            _write_bytes(path / "kinds" / f"{module}.hwpx", result.data)
            roles_path = path / "roles" / f"{module}.json"
            keep = _clean_roles(roles) if roles is not None else None
            if keep is not None:
                _write_text(roles_path, json.dumps(keep, ensure_ascii=False, indent=2))
            else:
                roles_path.unlink(missing_ok=True)
            b = self._load(path)
            ver = kordoc_adapter.version(node_path=self.node_path) if roles is not None else b.kordoc_version
            self._save_bundle(path, b.model_copy(update={"kordoc_version": ver or b.kordoc_version}))
        missing = [ROLE_NAMES[r] for r in (keep or {}).get("missing", [])]
        return KindResult(module_id=module, missing_roles=missing, warnings=warnings,
                          dropped_files=result.dropped, removed_elements=result.removed_elements)

    def delete_kind(self, bundle_id: str, module: str) -> None:
        path = self._writable(bundle_id)
        self._module(module)
        with _guard(path):
            (path / "kinds" / f"{module}.hwpx").unlink(missing_ok=True)
            (path / "roles" / f"{module}.json").unlink(missing_ok=True)
            self._save_bundle(path, self._load(path))

    def template_path(self, bundle_id: str, module: str) -> Path | None:
        p = self._path(bundle_id) / "kinds" / f"{self._module(module)}.hwpx"
        return p if p.is_file() else None

    # ---- 추가 지침 ----
    def get_guide(self, bundle_id: str, module: str) -> str:
        return _read_text(self._path(bundle_id) / "guide" / f"{self._module(module)}.md")

    def put_guide(self, bundle_id: str, module: str, text: str) -> None:
        path = self._writable(bundle_id)
        self._module(module)
        if len(text) > GUIDE_MAX_CHARS:
            raise BundleError(422, "invalid", f"추가 지침은 {GUIDE_MAX_CHARS}자 이하로 써 주세요.")
        with _guard(path):
            p = path / "guide" / f"{module}.md"
            if text.strip():
                _write_text(p, text)
            else:
                p.unlink(missing_ok=True)
            self._save_bundle(path, self._load(path))

    # ---- 골격 ----
    def get_skeleton(self, bundle_id: str, module: str) -> str | None:
        p = self._path(bundle_id) / "skeleton" / f"{self._module(module)}.md"
        return p.read_text(encoding="utf-8") if p.is_file() else None

    def put_skeleton(self, bundle_id: str, module: str, text: str) -> None:
        path = self._writable(bundle_id)
        self._module(module)
        errors = skeleton.check_skeleton(module, text)
        if errors:
            raise BundleError(422, "invalid", "골격을 저장하지 않았습니다 — " + " / ".join(errors[:8]))
        with _guard(path):
            _write_text(path / "skeleton" / f"{module}.md", text)
            self._save_bundle(path, self._load(path))

    def delete_skeleton(self, bundle_id: str, module: str) -> None:
        path = self._writable(bundle_id)
        self._module(module)
        with _guard(path):
            (path / "skeleton" / f"{module}.md").unlink(missing_ok=True)
            self._save_bundle(path, self._load(path))

    # ---- zip 내보내기·가져오기 ----
    def export_zip(self, bundle_id: str) -> bytes:
        path = self._path(bundle_id)
        b = self._load(path)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("bundle.json", b.model_copy(update={"builtin": False}).model_dump_json(indent=2))
            for p in sorted(path.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(path).as_posix()
                if rel == "bundle.json" or not _BUNDLE_FILE.match(rel):
                    continue
                z.writestr(rel, p.read_bytes())
        return buf.getvalue()

    def import_zip(self, data: bytes) -> tuple[TemplateBundle, list[str]]:
        if len(data) > ZIP_MAX_BYTES:
            raise BundleError(413, "too_large", "묶음 zip이 50MB를 넘습니다.")
        if data[:4] != b"PK\x03\x04":
            raise BundleError(422, "invalid", "zip 파일이 아닙니다.")
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
            infos = zf.infolist()
        except _ZIP_CORRUPT as e:
            raise BundleError(422, "invalid", "zip 파일이 손상되었습니다.") from e
        if len(infos) > ZIP_MAX_ENTRIES:
            raise BundleError(422, "invalid", "zip 안 파일이 너무 많습니다.")
        warnings: list[str] = []
        entries: list[tuple[str, zipfile.ZipInfo]] = []
        total = 0
        for info in infos:
            name = info.filename
            # 경로 탈출·절대 경로·윈도우 드라이브·심볼릭 링크 거부
            if (name.startswith(("/", "\\")) or "\\" in name or ":" in name
                    or ".." in name.split("/") or "\0" in name):
                raise BundleError(422, "invalid", f"zip 안 경로가 묶음 폴더 밖을 가리킵니다: {name[:80]}")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise BundleError(422, "invalid", f"zip 안에 링크 파일이 있어 가져오지 않았습니다: {name[:80]}")
            if info.is_dir() or _JUNK.search(name):
                continue
            if info.file_size > TEMPLATE_MAX_BYTES:
                raise BundleError(413, "too_large", f"zip 안 파일이 너무 큽니다: {name[:80]}")
            total += info.file_size
            if total > ZIP_MAX_TOTAL:
                raise BundleError(413, "too_large", "zip을 풀면 너무 큽니다.")
            entries.append((name, info))
        # 폴더째 압축한 zip(최상위 폴더 하나)은 그 폴더를 벗긴다
        tops = {n.split("/", 1)[0] for n, _ in entries}
        if len(tops) == 1 and all("/" in n for n, _ in entries):
            prefix = next(iter(tops)) + "/"
            entries = [(n[len(prefix):], i) for n, i in entries]

        files: dict[str, bytes] = {}
        for name, info in entries:
            if not _BUNDLE_FILE.match(name):
                warnings.append(f"묶음 파일이 아니어서 뺐습니다: {name[:80]}")
                continue
            try:
                with zf.open(info) as f:
                    body = f.read(info.file_size + 1)
            except _ZIP_CORRUPT as e:
                raise BundleError(422, "invalid", f"zip 파일이 손상되었습니다: {name[:80]}") from e
            if len(body) > info.file_size or len(body) > TEMPLATE_MAX_BYTES:
                raise BundleError(422, "invalid", f"zip 안 파일 크기가 맞지 않습니다: {name[:80]}")
            files[name] = body
        if "bundle.json" not in files:
            raise BundleError(422, "invalid", "zip 안에 bundle.json이 없습니다. 이 앱에서 내보낸 묶음 zip인지 확인하세요.")

        mods = set(doc_modules())
        try:
            raw = json.loads(files["bundle.json"].decode("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError
            now = _now().isoformat()
            raw.setdefault("created_at", now)
            raw.setdefault("updated_at", now)
            raw.setdefault("id", "imported")
            raw.setdefault("name", "가져온 묶음")
            b = TemplateBundle.model_validate(raw)
            if "options.json" in files:
                b = b.model_copy(update={"options": BundleOptions.model_validate_json(files["options.json"])})
            official = OfficialHead.model_validate_json(files["official.json"]) if "official.json" in files else None
        except (ValueError, ValidationError, UnicodeDecodeError) as e:
            raise BundleError(422, "invalid", "묶음 설정(bundle.json·options.json·official.json)을 읽지 못했습니다.") from e

        out: dict[str, bytes] = {}
        for name, body in files.items():
            m = _BUNDLE_FILE.match(name)
            module = next((g for g in (m.group("k"), m.group("r"), m.group("s"), m.group("g")) if g), None)
            if module is not None and module not in mods:
                warnings.append(f"모르는 문서 종류라 뺐습니다: {name[:80]}")
                continue
            if name in ("bundle.json", "options.json", "official.json"):
                continue
            if m.group("k"):
                try:
                    if _is_official_form(sanitize.visible_texts(body)):
                        # put_kind와 같은 규칙: 기안문 꼴 견본은 --template로 쓸 수 없다(4-3)
                        warnings.append(f"기안문(공문) 꼴 견본이라 뺐습니다: {name[:80]}")
                        continue
                    result = sanitize.sanitize_hwpx(body)
                except sanitize.SanitizeError as e:
                    raise BundleError(422, "invalid", f"{name}: {e}") from e
                if sanitize.leftover_texts(result.data):
                    raise BundleError(422, "invalid", f"{name}: 견본에서 본문 글을 모두 지우지 못해 가져오지 않았습니다.")
                out[name] = result.data
            elif m.group("r"):
                try:
                    roles = json.loads(body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    roles = None
                roles = _clean_roles(roles)
                if roles is not None:
                    out[name] = json.dumps(roles, ensure_ascii=False, indent=2).encode("utf-8")
                else:
                    warnings.append(f"역할 표를 읽지 못해 뺐습니다: {name[:80]}")
            elif m.group("s"):
                try:
                    text = body.decode("utf-8")
                except UnicodeDecodeError as e:
                    raise BundleError(422, "invalid", f"{name}: 글자 인코딩을 읽지 못했습니다(UTF-8).") from e
                errors = skeleton.check_skeleton(module, text)
                if errors:
                    raise BundleError(422, "invalid", f"{name}: 골격 검사 실패 — " + " / ".join(errors[:5]))
                out[name] = text.encode("utf-8")
            elif m.group("g"):
                try:
                    text = body.decode("utf-8")
                except UnicodeDecodeError as e:
                    raise BundleError(422, "invalid", f"{name}: 글자 인코딩을 읽지 못했습니다(UTF-8).") from e
                if len(text) > GUIDE_MAX_CHARS:
                    raise BundleError(422, "invalid", f"{name}: 추가 지침이 {GUIDE_MAX_CHARS}자를 넘습니다.")
                out[name] = text.encode("utf-8")
            elif name == "assets/logo.svg":
                if len(body) > LOGO_MAX_BYTES:
                    raise BundleError(413, "too_large", "로고가 너무 큽니다.")
                _check_svg(body)
                out[name] = body
        # 역할 표는 견본이 있을 때만
        out = {n: v for n, v in out.items()
               if not n.startswith("roles/") or f"kinds/{Path(n).stem}.hwpx" in out}

        new_id = b.id if _ID.match(b.id) and not self.is_builtin(b.id) and not (self.root / b.id).exists() else self._new_id()
        now_dt = _now()
        b = b.model_copy(update={"id": new_id, "builtin": False, "updated_at": now_dt,
                                 "kinds": sorted(Path(n).stem for n in out if n.startswith("kinds/"))})
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".imp-", dir=self.root))
        try:
            base = tmp.resolve()
            for name, body in out.items():
                target = (tmp / name).resolve()
                if not target.is_relative_to(base):   # 한 번 더 막는다
                    raise BundleError(422, "invalid", f"zip 안 경로가 묶음 폴더 밖을 가리킵니다: {name[:80]}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
            if official is not None:
                _write_text(tmp / "official.json", official.model_dump_json(indent=2))
            # 같은 id가 그사이 생기면(동시 가져오기) rename이 실패한다 — 새 id로 몇 번 다시 해 본다
            for attempt in range(5):
                _write_text(tmp / "bundle.json", b.model_dump_json(indent=2))
                try:
                    os.replace(tmp, self.root / b.id)
                    break
                except OSError:
                    if attempt == 4:
                        raise BundleError(500, "invalid", "묶음을 저장하지 못했습니다. 다시 가져와 보세요.") from None
                    b = b.model_copy(update={"id": self._new_id()})
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        if b.id != raw.get("id"):
            warnings.append(f"같은 이름의 묶음이 있어 새 id({b.id})로 가져왔습니다.")
        return self._load(self.root / b.id), warnings
