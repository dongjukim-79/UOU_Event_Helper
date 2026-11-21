"""글 문서 산출물 저장소(docs/stage2-design.md 1-3, 2-6, 7-1).

행사 폴더 안 배치:

    outputs/<모듈>/
      document.md                 현재본(사용자가 고치는 원고)
      approval_body.md            계획서의 내부결재 기안 본문(부속 산출물, part 'approval_body')
      generations/<gen>.md        AI 생성본(고정 블록을 끼운 뒤). 한 번 쓰면 바꾸지 않는다
      generations/<gen>.<part>.md 부속 산출물 생성본
      generations/<gen>.json      생성 당시 해시·검사 결과 — 나중에 채택할 때 meta로 옮긴다
      inputs.json                 문서별 입력(contracts.DOC_INPUTS)
      exports/                    내보낸 파일(HWPX·PDF·평문)
      meta.json                   ArtifactMeta(+ 이 저장소가 쓰는 보조 필드)
    private/names.json            내빈·사회자 이름, 행사별 이름 사전(AI에게 보내지 않는다)

사용자 수정본 보호(2-6):
- meta에는 마지막으로 채택한 생성본 해시(generated_sha256)만 둔다. 현재본 해시는 저장하지 않고
  읽을 때마다 디스크에서 계산한다. user_edited = sha(document.md) ≠ generated_sha256.
- 저장은 읽을 때 받은 base_sha256과 디스크 해시를 비교해 다르면 DocConflict(409 doc_conflict).
- 생성본 채택 여부는 작업 시작 때가 아니라 쓰기 직전에 디스크 해시를 다시 읽어 판정한다(CAS).
- 쓰기 순서: 원고 파일을 원자적으로 바꾼 뒤 meta를 쓴다. 중간에 끊기면 디스크 원고가 기준이다.
- 잠금(artifact_lock)은 최종 쓰기 구간(디스크 해시 재확인 → 원고·meta 교체)에만 쥔다.
  AI 호출 중에는 쥐지 않는다. async 쪽은 commit_generation_async(= asyncio.to_thread)로 부른다.
  잠금은 프로세스 안에서만 유효하고, PC 사이는 해시 비교(CAS·409)로만 막는다.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import threading
from collections.abc import Callable, Collection
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.contracts import (
    DOC_INPUTS, ArtifactMeta, ArtifactPartState, BundleOptions, CheckOptions, ExportRecord, Finding, GenerationRecord, PlanFacts,
    PrivateNames, ReviewNote,
    SchedulePatch, TaskState,
)
from app.docs.blocks import strip_block_comments
from app.events.artifacts import META_FILE, _hash_value, hash_fields
from app.events.schema import Event
from app.events.store import EventStore, atomic_write_text, now_kst
from app.modules import registry
from app.modules.manifest import ModuleManifest

log = logging.getLogger(__name__)

DOCUMENT_FILE = "document.md"
APPROVAL_FILE = "approval_body.md"
GENERATIONS_DIR = "generations"
INPUTS_FILE = "inputs.json"
EXPORTS_DIR = "exports"
PRIVATE_DIR = "private"
NAMES_FILE = "names.json"

MAIN = "main"
# part → 파일 이름. 'main'이 현재본, 나머지는 부속 산출물.
# 7단계: summary = 결과보고 1장 요약(AI가 쓰는 두 번째 part, docs/stage7-design.md 1-3·6-1)
SUMMARY_FILE = "summary.md"
PART_FILES: dict[str, str] = {MAIN: DOCUMENT_FILE, "approval_body": APPROVAL_FILE, "summary": SUMMARY_FILE}
# 부속 산출물을 갖는 모듈(3-1: 계획서의 내부결재 기안 본문, 7단계: 결과보고 1장 요약·결과보고 기안 본문).
# 결과보고 기안 본문은 계획서와 달리 AI 전문이 없고 사실 묶음에서 코드가 짓는다 — 생성기는 모듈 전용 패키지가
# pipeline.ext.CODE_PARTS[("report", "approval_body")]에 등록한다(P-10). 계획서 생성기(blocks.approval_body)는
# 계획서에만 쓴다(generate.run·refill.plan_approval이 모듈로 가른다)
PART_MODULES: dict[str, set[str]] = {"approval_body": {"plan", "report"}, "summary": {"report"}}
# AI가 쓰는 part(차례대로, 질문 7-1). 여기 든 main 밖 part는 part 단위로 생성·채택하고 바뀜 판정 근거·고정 블록
# 해시·검토 기록을 meta.parts[part]에 따로 둔다(own_meta). 여기 없는 모듈은 main 하나다
AI_PARTS: dict[str, tuple[str, ...]] = {"report": ("main", "summary")}


def ai_parts(module_id: str) -> tuple[str, ...]:
    """모듈의 AI part 차례. 1~6단계 글 문서는 ('main',)."""
    return AI_PARTS.get(module_id, (MAIN,))


def has_own_meta(module_id: str, part: str) -> bool:
    """part가 자기 meta(바뀜 판정 근거·블록 해시·검토 기록)를 따로 갖는가 — main 밖 AI part(결과보고 요약)."""
    return part != MAIN and part in AI_PARTS.get(module_id, ())

INPUTS_KEY = "@inputs"          # field_hashes 안에서 이 문서 inputs.json의 해시 키
INPUTS_OF = "@inputs:"          # + 모듈 id — reads_inputs 모듈 inputs.json의 해시 키

USER_PREFIX = "u_"              # 채택 때 보존한 사용자판 생성 기록 id 머리


# ---- 오류 -------------------------------------------------------------------

class DocNotFound(Exception):
    """글 문서 모듈이 아니거나 없는 생성본·파일."""

    def __init__(self, message: str = "문서를 찾을 수 없습니다.") -> None:
        super().__init__(message)


class DocConflict(Exception):
    """읽은 뒤에 다른 곳(다른 PC·편집기·생성 작업)에서 원고가 바뀜 — 덮어쓰지 않는다(409 doc_conflict)."""

    def __init__(self, message: str = "다른 곳에서 문서가 먼저 바뀌었습니다. 다시 불러온 뒤 저장하거나, "
                                      "내 내용을 복사해 두고 다시 불러오세요.") -> None:
        super().__init__(message)


# ---- 보조 모델 ----------------------------------------------------------------

# 부속 산출물 상태는 계약(ArtifactPartState)으로 올라갔다. 옛 이름을 그대로 쓴다.
PartState = ArtifactPartState


class DocMeta(ArtifactMeta):
    """meta.json — 저장소 보조 필드(latest_generation·parts·check_fingerprint 등)는 이제 계약 ArtifactMeta에 있다.

    옛 호출과의 호환을 위해 이름만 남긴다. 1단계 write_meta로 써도 보조 필드가 사라지지 않는다.
    """


class PartMeta(BaseModel):
    """main 밖 AI part(결과보고 요약)의 생성 당시 기록 — 채택하면 meta.parts[part]로 옮긴다(7단계 P-10)."""
    field_hashes: dict[str, str] = Field(default_factory=dict)
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    prose_hashes: dict[str, str] = Field(default_factory=dict)
    block_hashes: dict[str, str] = Field(default_factory=dict)
    review: list[ReviewNote] = Field(default_factory=list)
    review_failed: bool = False
    rewrite_rounds: int = 0
    rejected_rewrite: bool = False


class PartSnap(BaseModel):
    file: str
    sha256: str
    findings: list[Finding] = Field(default_factory=list)
    checked_sha256: str | None = None
    check_fingerprint: str | None = None
    own: PartMeta | None = None          # 7단계: main 밖 AI part의 기록(없으면 main 값을 쓰는 코드 part)


class GenSnapshot(BaseModel):
    """generations/<id>.json — 생성 당시 바뀜 판정 근거와 검사 결과. 채택할 때 meta로 옮긴다."""
    field_hashes: dict[str, str] = Field(default_factory=dict)
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    prose_hashes: dict[str, str] = Field(default_factory=dict)
    block_hashes: dict[str, str] = Field(default_factory=dict)
    findings: list[Finding] = Field(default_factory=list)
    checked_sha256: str | None = None
    check_fingerprint: str | None = None
    parts: dict[str, PartSnap] = Field(default_factory=dict)
    # 사용자판(u_)만: 보존할 때의 채택 생성본 해시. 사용자판을 다시 채택해도 '사용자 수정'으로 남게 한다
    generated_sha256: str | None = None
    part_generated: dict[str, str | None] = Field(default_factory=dict)
    # 7단계: False면 main 없이 부속 part만 만든 생성본(결과보고 요약만 다시 만들기·상세를 끈 프로필). 채택해도 main 그대로
    main_included: bool = True


class Snapshot(BaseModel):
    """생성 작업이 입력을 읽을 때 찍어 두는 해시(take_snapshot). 커밋 때 meta·생성 기록에 들어간다."""
    field_hashes: dict[str, str] = Field(default_factory=dict)
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    # 필드 경로 → AI 서술에 들어가는 부분의 해시(prose_hashes). 표 다시 채우기가 바뀜을 끌 수 있는지 가린다.
    # 문서별 입력도 같은 키('@inputs'·'@inputs:<모듈>')로 들어간다(inputs_prose_hashes)
    prose_hashes: dict[str, str] = Field(default_factory=dict)
    # 검사 입력 지문(check_fingerprint). 생성본의 findings가 이 입력으로 낸 것임을 뜻한다.
    # 비어 있으면 커밋 때의 지문을 쓴다
    check_fingerprint: str | None = None


class GenerationDraft(BaseModel):
    """파이프라인(H)이 저장소에 넘기는 생성 결과."""
    markdown: str                                        # 고정 블록을 끼운 최종 원고(main)
    parts: dict[str, str] = Field(default_factory=dict)  # 'approval_body' → 본문
    findings: list[Finding] = Field(default_factory=list)
    part_findings: dict[str, list[Finding]] = Field(default_factory=dict)
    block_hashes: dict[str, str] = Field(default_factory=dict)   # 고정 블록 표식 → 원천 값 해시(I가 계산)
    snapshot: Snapshot = Field(default_factory=Snapshot)
    # 생성 기록 종류: ai(AI가 씀) / code(AI 없이 코드가 전부 만듦 — 행사 예산표) / external(바깥 Claude가 쓴 원고,
    # docs/mcp-design.md). 사용자판(u_)은 저장소가 user로 둔다
    kind: Literal["ai", "code", "external"] = "ai"
    # GenerationRecord의 나머지 필드(provider_id, model, temperature, rewrite_rounds, rejected_rewrite,
    # review, review_failed, bundle_id, bundle_sha256, elapsed_s, queue_wait_s, llm_s)
    info: dict[str, Any] = Field(default_factory=dict)
    # ---- 7단계 P-10(질문 7-1) ----
    # False = main을 만들지 않은 생성(결과보고 part='summary' 다시 만들기, 상세를 끈 프로필). markdown은 비워 둔다
    include_main: bool = True
    # main 밖 AI part의 생성 기록(has_own_meta인 part만). 바뀜 판정 근거는 PartMeta에 없으면 snapshot 값을 쓴다
    part_meta: dict[str, PartMeta] = Field(default_factory=dict)


@dataclass
class DiskDoc:
    text: str
    sha256: str | None          # None = 파일 없음


@dataclass
class SaveResult:
    meta: DocMeta
    sha256: str
    first_created: bool          # 이 저장으로 산출물이 처음 생김 → 일정 업무 '진행 중' 올리기


@dataclass
class CommitResult:
    generation: GenerationRecord
    adopted: bool                                   # main이 현재본이 됐는지
    adopted_parts: list[str] = field(default_factory=list)
    kept_parts: list[str] = field(default_factory=list)   # 사용자 수정이라 그대로 둔 part
    first_created: bool = False


# ---- 해시 ---------------------------------------------------------------------

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """원고 해시. 저장은 줄바꿈 변환 없이 UTF-8로 쓰므로 파일 바이트 해시와 같다."""
    return sha256_bytes(text.encode("utf-8"))


# ---- 모듈·경로 -----------------------------------------------------------------

def doc_module(module_id: str) -> ModuleManifest:
    """글 문서 모듈(doc_kind가 있는 모듈)만 받는다. 경로 조각으로도 쓰이므로 등록부에 있는 id만 통과."""
    m = registry.get(module_id)
    if m is None or m.doc_kind is None:
        raise DocNotFound(f"글 문서 모듈이 아닙니다: {module_id}")
    return m


def check_part(module_id: str, part: str) -> str:
    if part == MAIN:
        return part
    if part not in PART_FILES or module_id not in PART_MODULES.get(part, set()):
        raise DocNotFound(f"이 문서에는 '{part}' 부분이 없습니다")
    return part


def artifact_dir(folder: Path, module_id: str) -> Path:
    doc_module(module_id)
    return Path(folder) / "outputs" / module_id


def part_path(folder: Path, module_id: str, part: str = MAIN) -> Path:
    check_part(module_id, part)
    return artifact_dir(folder, module_id) / PART_FILES[part]


def names_path(folder: Path) -> Path:
    return Path(folder) / PRIVATE_DIR / NAMES_FILE


def exports_dir(folder: Path, module_id: str) -> Path:
    return artifact_dir(folder, module_id) / EXPORTS_DIR


def new_generation_id(prefix: str = "g") -> str:
    """'g_' + 시각(밀리초) + 임의 2자. 문자열 정렬 = 시간 순."""
    now = datetime.now(now_kst().tzinfo)
    return f"{prefix}_{now.strftime('%Y%m%dT%H%M%S')}{now.microsecond // 1000:03d}{secrets.token_hex(2)}"


# ---- 잠금 ---------------------------------------------------------------------

_locks: dict[tuple[str, str], threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(event_id: str, module_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault((event_id, module_id), threading.Lock())


@contextmanager
def artifact_lock(event_id: str, module_id: str):
    """산출물 단위 잠금 — 최종 쓰기 구간에만 쥔다. AI 호출을 감싸지 않는다."""
    lock = _lock_for(event_id, module_id)
    with lock:
        yield


def is_locked(event_id: str, module_id: str) -> bool:
    """시험·진단용: 지금 이 산출물의 쓰기 구간이 잠겨 있는지."""
    return _lock_for(event_id, module_id).locked()


# ---- 읽기 ---------------------------------------------------------------------

def read_part(folder: Path, module_id: str, part: str = MAIN) -> DiskDoc:
    """디스크의 원고와 그 바이트 해시. 줄바꿈은 바꾸지 않고 그대로 읽는다(해시가 파일과 같게)."""
    path = part_path(folder, module_id, part)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return DiskDoc(text="", sha256=None)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"{PART_FILES[part]}을 UTF-8로 읽을 수 없습니다") from e
    return DiskDoc(text=text, sha256=sha256_bytes(data))


def current_sha(folder: Path, module_id: str, part: str = MAIN) -> str | None:
    """현재본 해시(디스크에서 계산). 파일이 없으면 None."""
    try:
        return sha256_bytes(part_path(folder, module_id, part).read_bytes())
    except FileNotFoundError:
        return None


def has_current(module_id: str) -> bool:
    """현재본 해시를 낼 수 있는 모듈인가 — 글 문서 저장소(doc_kind) 또는 홍보물 저장소(app.promo.store).

    앞선 산출물 바뀜(artifact_hashes)은 이런 모듈만 근거로 적는다(docs/stage4-design.md 1-3 ④⑤). 명단·인쇄·
    아직 저장소가 없는 모듈(결과보고 등)은 False.
    """
    reg = registry.get(module_id)
    if reg is None:
        return False
    if reg.doc_kind is not None:
        return True
    # 6단계(docs/stage6-design.md 1-4 '바뀜 판정'): 메타 전용 산출물(서명부·전자서명·영수증)은
    # accounting.meta 요약의 summary_sha256을 현재본 해시로 쓴다
    if module_id in registry.META_ONLY_ARTIFACTS:
        return True
    from app.promo.store import is_promo   # promo.store가 이 파일을 쓰므로 늦게 부른다
    return is_promo(module_id)


def artifact_sha(folder: Path, module_id: str) -> str | None:
    """앞선 산출물의 현재본 해시(글 문서: document.md, 홍보물: current.html, 메타 전용 산출물: 요약 해시).
    없거나 낼 수 없는 모듈이면 None."""
    if not has_current(module_id):
        return None
    reg = registry.get(module_id)
    if reg is not None and reg.doc_kind is not None:
        return current_sha(folder, module_id)
    if module_id in registry.META_ONLY_ARTIFACTS:
        from app.accounting.meta import summary_sha   # 회계 → 문서 저장소 순환을 피해 늦게 부른다
        return summary_sha(folder, module_id)
    from app.promo import store as promo_store
    return promo_store.current_sha(folder, module_id)


def read_meta(folder: Path, module_id: str, strict: bool = False) -> DocMeta | None:
    """meta.json. 없으면 None. 깨졌으면 strict면 ValueError, 아니면 None(화면은 원고만으로 뜬다)."""
    path = artifact_dir(folder, module_id) / META_FILE
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        if strict:
            raise ValueError("meta.json을 읽을 수 없습니다") from e
        return None
    try:
        return DocMeta.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        if strict:
            raise ValueError("meta.json이 손상됐습니다. 파일을 확인하거나 지운 뒤 다시 저장하세요") from e
        return None


def _write_meta(folder: Path, meta: DocMeta) -> None:
    path = artifact_dir(folder, meta.module_id) / META_FILE
    atomic_write_text(path, meta.model_dump_json(indent=2) + "\n")


def part_generated(meta: DocMeta | None, part: str = MAIN) -> str | None:
    if meta is None:
        return None
    if part == MAIN:
        return meta.generated_sha256
    st = meta.parts.get(part)
    return st.generated_sha256 if st else None


def part_refilled(meta: DocMeta | None, part: str = MAIN) -> str | None:
    """고치지 않은 생성본에 '표 다시 채우기'만 한 원고의 해시."""
    if meta is None:
        return None
    if part == MAIN:
        return meta.refilled_sha256
    st = meta.parts.get(part)
    return st.refilled_sha256 if st else None


def user_edited(meta: DocMeta | None, disk_sha: str | None, part: str = MAIN) -> bool:
    """현재본이 마지막으로 채택한 생성본과 다른가. 생성본 없이 사람이 쓴 원고도 '고친 원고'로 본다.

    고치지 않은 생성본에 표 다시 채우기만 한 원고(refilled_sha256)는 고친 원고가 아니다 — 블록 값은
    코드가 지금 값으로 다시 끼운 것이라 사용자 수정이 아니다(2-6·2-7).
    """
    if disk_sha is None:
        return False
    if disk_sha == part_generated(meta, part):
        return False
    refilled = part_refilled(meta, part)
    return refilled is None or disk_sha != refilled


def has_newer_generation(meta: DocMeta | None, disk_sha: str | None, part: str = MAIN) -> bool:
    """사용자 수정본 보호로 채택하지 않은 새 생성본이 있는가(버리기 전까지)."""
    if meta is None or meta.latest_generation is None or meta.latest_generation in meta.dismissed_generations:
        return False
    latest = meta.latest_part_sha.get(part)
    if latest is None:
        return False
    return latest != part_generated(meta, part) and latest != disk_sha


def part_view(meta: DocMeta | None, part: str = MAIN) -> DocMeta | None:
    """바뀜 판정(docs.stale.compute)용 meta — main 밖 AI part면 그 part의 판정 근거·고정 블록 해시를 main 자리에
    올린 사본. 그 밖 part(계획서 기안 본문 등 코드 part)와 main은 meta 그대로(1~6단계 동작)."""
    if meta is None or not has_own_meta(meta.module_id, part):
        return meta
    st = meta.parts.get(part)
    if st is None or not st.own_meta:
        return meta.model_copy(update={"field_hashes": {}, "artifact_hashes": {}, "prose_hashes": {},
                                       "block_hashes": {}, "generated_sha256": None, "refilled_sha256": None})
    return meta.model_copy(update={
        "field_hashes": dict(st.field_hashes), "artifact_hashes": dict(st.artifact_hashes),
        "prose_hashes": dict(st.prose_hashes), "block_hashes": dict(st.block_hashes),
        "generated_sha256": st.generated_sha256, "refilled_sha256": st.refilled_sha256,
        "findings": list(st.findings), "checked_sha256": st.checked_sha256,
        "check_fingerprint": st.check_fingerprint})


def find_generation(meta: DocMeta, gen_id: str) -> GenerationRecord:
    for rec in meta.generations:
        if rec.id == gen_id:
            return rec
    raise DocNotFound(f"생성본을 찾을 수 없습니다: {gen_id}")


def adopted_generation(meta: DocMeta | None, part: str = MAIN) -> GenerationRecord | None:
    """지금 채택된(main 해시가 generated_sha256과 같은) 생성 기록 중 마지막 것.
    7단계: main 밖 AI part(has_own_meta)는 그 part를 채택한 생성본(meta.parts[part].generation_id)."""
    if meta is not None and has_own_meta(meta.module_id, part):
        st = meta.parts.get(part)
        if st is None or st.generation_id is None or st.generated_sha256 is None:
            return None
        return next((r for r in meta.generations if r.id == st.generation_id), None)
    if meta is None or meta.generated_sha256 is None:
        return None
    for rec in reversed(meta.generations):
        if rec.sha256 == meta.generated_sha256 and not rec.id.startswith(USER_PREFIX):
            return rec
    return None


def _gen_dir(folder: Path, module_id: str) -> Path:
    return artifact_dir(folder, module_id) / GENERATIONS_DIR


def _safe_gen_id(gen_id: str) -> str:
    if not gen_id or any(c in gen_id for c in "/\\.:") or gen_id.startswith("~"):
        raise DocNotFound(f"생성본 id가 올바르지 않습니다: {gen_id}")
    return gen_id


def read_generation(folder: Path, module_id: str, gen_id: str, part: str = MAIN) -> str:
    """생성본 원고(비교 화면용)."""
    check_part(module_id, part)
    _safe_gen_id(gen_id)
    name = f"{gen_id}.md" if part == MAIN else f"{gen_id}.{part}.md"
    try:
        return (_gen_dir(folder, module_id) / name).read_bytes().decode("utf-8")
    except FileNotFoundError as e:
        raise DocNotFound(f"생성본 파일이 없습니다: {name}") from e


def _read_gen_snapshot(folder: Path, module_id: str, gen_id: str) -> GenSnapshot:
    path = _gen_dir(folder, module_id) / f"{_safe_gen_id(gen_id)}.json"
    try:
        return GenSnapshot.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return GenSnapshot()
    except (OSError, ValueError, ValidationError) as e:
        raise ValueError(f"생성 기록 {gen_id}.json을 읽을 수 없습니다") from e


# ---- 문서별 입력 ----------------------------------------------------------------

def inputs_model(module_id: str) -> type[BaseModel] | None:
    return DOC_INPUTS.get(module_id)


def read_inputs(folder: Path, module_id: str, strict: bool = True) -> BaseModel | None:
    """inputs.json을 모듈별 *Inputs로. 파일이 없으면 기본값, 입력이 없는 모듈은 None.

    strict=False면 깨진 파일도 기본값으로 돌려준다(화면이 뜨게).
    """
    model = inputs_model(module_id)
    if model is None:
        return None
    path = artifact_dir(folder, module_id) / INPUTS_FILE
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return model()
    except (OSError, UnicodeDecodeError) as e:
        if strict:
            raise ValueError("inputs.json을 읽을 수 없습니다") from e
        return model()
    try:
        return model.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        if strict:
            raise ValueError("inputs.json이 손상됐습니다. 문서별 입력을 다시 저장하세요") from e
        return model()


def inputs_dict(folder: Path, module_id: str) -> dict:
    """화면·근거 날짜 함수용 dict(깨진 파일은 기본값)."""
    m = read_inputs(folder, module_id, strict=False)
    return m.model_dump(mode="json") if m is not None else {}


def save_inputs(event: Event, folder: Path, module_id: str, data: dict) -> BaseModel:
    """문서별 입력 검증 후 원자적 저장. 검증 실패는 pydantic ValidationError로 올린다."""
    doc_module(module_id)
    model = inputs_model(module_id)
    if model is None:
        raise DocNotFound("이 문서에는 문서별 입력이 없습니다")
    value = model.model_validate(data)
    from app.pipeline import ext
    save_check = ext.lookup(ext.SAVE_CHECK, module_id)
    if save_check is not None:
        problems = list(save_check(event, folder, value))
        if problems:   # 7단계 S6: 사람 입력 칸의 이름·개인정보 형태 — 저장을 막는다(422)
            raise ValueError(" / ".join(problems))
    path = artifact_dir(folder, module_id) / INPUTS_FILE
    with artifact_lock(event.id, module_id):
        atomic_write_text(path, value.model_dump_json(indent=2) + "\n")
    return value


def inputs_hash(folder: Path, module_id: str, data: dict | None = None) -> str:
    """inputs.json의 해시. data를 주면 디스크 대신 그 값(작업이 읽어 둔 입력)으로 잰다."""
    return _hash_value(inputs_dict(folder, module_id) if data is None else data)


# ---- 개인정보(이름) --------------------------------------------------------------

def read_names(folder: Path) -> PrivateNames:
    path = names_path(folder)
    try:
        return PrivateNames.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return PrivateNames()
    except (OSError, ValueError, ValidationError) as e:
        raise ValueError("private/names.json을 읽을 수 없습니다. 파일이 손상되었는지 확인해 주세요") from e


def save_names(event: Event, folder: Path, names: PrivateNames) -> PrivateNames:
    with artifact_lock(event.id, "@private"):
        atomic_write_text(names_path(folder), names.model_dump_json(indent=2) + "\n")
    return names


# ---- 바뀜 판정 근거 --------------------------------------------------------------

def tracked_paths(m: ModuleManifest) -> list[str]:
    return list(dict.fromkeys([*m.requires, *m.uses]))


def take_snapshot(event: Event, folder: Path, module_id: str) -> Snapshot:
    """생성 작업이 입력을 읽을 때 부른다. 커밋 때 이 값이 meta에 들어가 바뀜 판정의 기준이 된다.

    - field_hashes: requires·uses 필드 + '@inputs'(이 문서 inputs.json) + '@inputs:<m>'(reads_inputs)
    - artifact_hashes: reads_artifacts 모듈의 현재본 해시. 그때 없던 문서는 ''(나중에 생기면 바뀜).
      4단계: 글 문서뿐 아니라 홍보물 저장소 모듈도 센다(has_current, docs/stage4-design.md 1-3 ⑤)
    """
    m = doc_module(module_id)
    fh = hash_fields(event, tracked_paths(m))
    if inputs_model(module_id) is not None:
        fh[INPUTS_KEY] = inputs_hash(folder, module_id)
    for other in m.reads_inputs:
        if inputs_model(other) is not None:
            fh[INPUTS_OF + other] = inputs_hash(folder, other)
    if m.roster_fields:   # 3단계: 명단을 읽는 글 문서(시나리오·안내)는 '@roster' HMAC(stage3-design 2-6)
        from app.roster.hashing import module_hashes
        fh.update(module_hashes(folder, module_id))
    ah: dict[str, str] = {}
    for other in m.reads_artifacts:
        if not has_current(other):
            continue   # 현재본 해시를 낼 저장소가 없는 모듈(명단·결과보고 등)
        ah[other] = artifact_sha(folder, other) or ""
    prose = {**prose_hashes(event, module_id), **inputs_prose_hashes(folder, module_id)}
    return Snapshot(field_hashes=fh, artifact_hashes=ah, prose_hashes=prose,
                    check_fingerprint=check_fingerprint(event, folder, module_id))


# ---- AI 서술에 들어가는 부분(표 다시 채우기의 바뀜 해소) ------------------------------------------
#
# 고정 블록(표)은 코드가 만들고 '표 다시 채우기'가 지금 값으로 다시 끼운다. 그러나 같은 필드가 AI 지침의
# '행사 사실'로도 나가 서술(AI 부분)에 쓰였을 수 있다(행사명·일시·예산 합계 등). 그래서 필드마다 "AI에게 나간
# 부분"만 떼어 해시해 두고(prose_hashes), 다시 채울 때 그 부분이 그대로인 필드만 '기본정보 바뀜'을 끈다.
# 지금 지침 값(app.prompting.values.build_values)에서 블록 전용 부분이 분명한 필드만 줄여 보고,
# 나머지는 필드 전체를 서술 부분으로 본다(보수적으로 — 바뀌면 남긴다).
#
#   program: 지침 진행 순서 표는 시각·구획·순서·발표 소속·주제(시나리오만 담당)만 쓴다. 비고(note)는 표에만 나온다
#   budget:  지침은 예산 합계·재원만 쓴다. 항목별 단가·수량·비목·산출근거는 예산 표에만 나온다
#   예산표 문서(budget_table)는 서술이 없다 — 제목 줄의 행사명만 표 밖에 있다

_PROGRAM_PROSE = ("start", "end", "section", "title", "affiliation", "topic")
_NO_PROSE = {"budget_table": {"budget", "audience.capacity"}}


def _prose_value(event: Event, module_id: str, path: str):
    from app.events.schema import get_field

    if path in _NO_PROSE.get(module_id, set()):
        return None
    if path == "program":
        keys = _PROGRAM_PROSE + (("owner",) if module_id == "scenario" else ())
        return [{k: getattr(p, k) for k in keys} for p in event.program]
    if path == "budget":
        return {"total": event.budget.total if event.budget.items else None, "source": event.budget.source}
    return get_field(event, path)


def prose_hashes(event: Event, module_id: str, paths: list[str] | None = None) -> dict[str, str]:
    """필드 경로 → AI 서술에 들어가는 부분의 해시."""
    m = registry.get(module_id)
    if paths is None:
        paths = tracked_paths(m) if m else []
    return {p: _hash_value(_prose_value(event, module_id, p)) for p in paths}


# 문서별 입력('@inputs'·'@inputs:<모듈>')도 같은 방식으로 가린다. 근거는 AI 지침에 나가는 값
# (app.prompting.values.build_values·select_sections, 장소 규칙 venue_rule)과 코드 블록(app.blocks.generators):
#
#   plan:         operation_period·main_content는 내부결재 기안 본문(approval_body, 코드가 만드는 줄)에만 나온다.
#                 표 다시 채우기가 기안 본문을 다시 만든다. 나머지(붙임·추가 구획·시상)는 지침에 나간다
#   budget_table: 문서에 AI 서술이 없다(funding_detail은 계획서 기안 본문만 쓴다)
#   coop_letter ← venue: 장소 확보 입력 중 장비 요청(equipment)만 지침의 협조 요청 표·수신에 나간다
#   그 밖(coop_letter·venue·scenario·press 자신의 입력 전체)은 모두 지침에 나간다 — 바뀌면 남긴다.
# 여기 없는 조합은 입력 전체를 서술 부분으로 본다(보수적으로).
_INPUTS_NO_PROSE: dict[tuple[str, str], set[str] | None] = {
    ("plan", "plan"): {"operation_period", "main_content"},   # 뺄 키
    ("budget_table", "budget_table"): None,                   # None = 서술 부분 없음
}
_INPUTS_PROSE_ONLY: dict[tuple[str, str], set[str]] = {
    ("coop_letter", "venue"): {"equipment"},                  # 이 키만 서술 부분
}


def inputs_key(module_id: str, other: str) -> str:
    """field_hashes 안에서 문서별 입력 해시의 키('@inputs' 또는 '@inputs:<모듈>')."""
    return INPUTS_KEY if other == module_id else INPUTS_OF + other


def _inputs_prose_value(folder: Path, module_id: str, other: str, data: dict | None = None):
    if data is None:
        data = inputs_dict(folder, other)
    pair = (module_id, other)
    if pair in _INPUTS_PROSE_ONLY:
        return {k: v for k, v in data.items() if k in _INPUTS_PROSE_ONLY[pair]}
    if pair in _INPUTS_NO_PROSE:
        drop = _INPUTS_NO_PROSE[pair]
        return None if drop is None else {k: v for k, v in data.items() if k not in drop}
    return data


def inputs_prose_hashes(folder: Path, module_id: str, data: dict[str, dict] | None = None) -> dict[str, str]:
    """'@inputs'·'@inputs:<모듈>' → 그 문서별 입력 중 AI 서술에 들어가는 부분의 해시(take_snapshot과 같은 키).

    data(모듈 id → 입력 dict)를 주면 그 모듈은 디스크 대신 그 값으로 잰다(작업이 읽어 둔 입력과 맞추려고).
    """
    m = registry.get(module_id)
    others = ([module_id] if inputs_model(module_id) is not None else []) + \
        [o for o in (m.reads_inputs if m else []) if inputs_model(o) is not None]
    data = data or {}
    return {inputs_key(module_id, o): _hash_value(_inputs_prose_value(folder, module_id, o, data.get(o)))
            for o in others}


# ---- 검사 ---------------------------------------------------------------------

# (행사, 행사 폴더, 모듈 id, part, 원고) → 대조 결과
Checker = Callable[[Event, Path, str, str, str], list[Finding]]


def normalize_for_check(markdown: str) -> str:
    """검사 앞 정규화(2-2·2-4): 경계 주석 벗기기(줄 번호 유지), 사용자가 써 넣은 날짜 이스케이프 풀기."""
    text = strip_block_comments(markdown, keep_lines=True)
    return text.replace("\\.", ".").replace("\\~", "~")


def check_options(module_id: str, part: str = MAIN) -> CheckOptions:
    m = doc_module(module_id)
    if part != MAIN and part in m.sub_checks:
        return m.sub_checks[part]
    return m.check or CheckOptions()


_FP_EXCLUDE = {"revision", "created_at", "updated_at"}


# 묶음 서식 설정 공급 훅 — 통합(H)이 등록한다: event → 그 행사의 양식 묶음 options(없으면 None = 기본값).
# 사용자 저장 검사도 생성 검사와 같은 규칙(app.checks.module_check)으로 돌게 하려는 것이다.
BUNDLE_OPTIONS: Callable[[Event], BundleOptions | None] | None = None


# 근거 날짜 공급 훅 — 통합(H)이 등록한다: (행사, 행사 폴더, 모듈 id) → 모듈 FACT_DATES로는 알 수 없는 날짜.
# 지금은 일정표에서 사용자가 직접 옮긴 날짜(schedule.json manual_date). 계획서 행정사항 날짜가 그 날짜를 쓴다.
EXTRA_DATES: Callable[[Event, Path, str], list[date]] | None = None


def _extra_dates(event: Event, folder: Path, module_id: str) -> list[date]:
    out: list[date] = []
    if EXTRA_DATES is not None:
        try:
            out = list(EXTRA_DATES(event, folder, module_id))
        except Exception:   # 일정 파일이 깨져도 검사는 돈다(근거 날짜만 빠짐)
            out = []
    return out + ext_dates(event, folder, module_id)


def ext_dates(event: Event, folder: Path, module_id: str) -> list[date]:
    """7단계: 모듈 전용 패키지가 폴더에서 읽는 근거 날짜(pipeline.ext.EXTRA_DATES — 결과보고의 만족도
    마감·보고일·사진 촬영일). 등록이 없거나 실패하면 빈 목록."""
    from app.pipeline import ext

    fn = ext.lookup(ext.EXTRA_DATES, module_id)
    if fn is None:
        return []
    try:
        return sorted(set(fn(event, folder)))
    except Exception:
        return []


# 7단계 P-10(docs/stage7-design.md 1-3 '검사 이음매', 5-1): 허용 인원·금액 공급 훅.
# (행사, 행사 폴더, 모듈 id) → 정원·예산 밖에서 문서에 나와도 되는 인원·금액(결과보고의 신청·출석·응답 수, 확정 영수증 합계·
# 예산). EXTRA_DATES와 같은 꼴. 훅이 None이면 모듈 전용 패키지가 등록한 pipeline.ext.EXTRA_PEOPLE·EXTRA_AMOUNTS
# [모듈](event, folder)를 쓴다(앱 없이 부르는 시험·견본도 같은 값). 결과가 비지 않으면 검사 지문에 든다
EXTRA_PEOPLE: Callable[[Event, Path, str], list[int]] | None = None
EXTRA_AMOUNTS: Callable[[Event, Path, str], list[int]] | None = None


def _extra_ints(hook, table_name: str, event: Event, folder: Path, module_id: str) -> list[int]:
    from app.pipeline import ext

    try:
        if hook is not None:
            got = hook(event, folder, module_id)
        else:
            fn = ext.lookup(getattr(ext, table_name), module_id)
            got = fn(event, folder) if fn is not None else []
        return sorted({int(n) for n in got if n is not None})
    except Exception:   # 산출물 메타가 깨져도 검사는 돈다(허용 값만 빠짐 — 주의가 더 날 뿐)
        return []


def extra_people(event: Event, folder: Path, module_id: str) -> list[int]:
    """검사 허용 인원(EXTRA_PEOPLE 훅 또는 pipeline.ext.EXTRA_PEOPLE). 없거나 실패하면 빈 목록."""
    return _extra_ints(EXTRA_PEOPLE, "EXTRA_PEOPLE", event, folder, module_id)


def extra_amounts(event: Event, folder: Path, module_id: str) -> list[int]:
    """검사 허용 금액(EXTRA_AMOUNTS 훅 또는 pipeline.ext.EXTRA_AMOUNTS). 없거나 실패하면 빈 목록."""
    return _extra_ints(EXTRA_AMOUNTS, "EXTRA_AMOUNTS", event, folder, module_id)


def _bundle_options(event: Event) -> BundleOptions | None:
    if BUNDLE_OPTIONS is None:
        return None
    try:
        return BUNDLE_OPTIONS(event)
    except Exception:   # 묶음을 읽지 못하면 기본값으로 검사한다(묶음 바뀜은 stale이 따로 알린다)
        return None


# 검사만 읽는 다른 문서 inputs — 지침·바뀜 판정(reads_inputs)에는 쓰지 않고 검사 예외에만 쓴다.
#   press ← plan: 보도자료 금액 검사에서 계획서 시상 내역의 시상금은 공개하는 금액이라 뺀다
#                 (module_check.extra_amounts_for). 보도자료 지침은 계획서 inputs를 읽지 않으므로
#                 reads_inputs로 두면 계획서 운영기간만 바꿔도 보도자료에 '문서별 입력 바뀜'이 뜬다.
CHECK_READS_INPUTS: dict[str, tuple[str, ...]] = {"press": ("plan",)}


def check_related_inputs(folder: Path, module_id: str) -> dict[str, dict]:
    """검사만 읽는 다른 문서 inputs(CHECK_READS_INPUTS)."""
    return {mid: inputs_dict(folder, mid) for mid in CHECK_READS_INPUTS.get(module_id, ())}


def related_inputs(folder: Path, module_id: str) -> dict[str, dict]:
    """검사가 읽는 다른 문서 inputs — 모듈 선언 reads_inputs(협조 공문 → 장소 확보 장비 요청)와
    검사만 읽는 것(CHECK_READS_INPUTS, 보도자료 → 계획서 시상 내역)."""
    m = registry.get(module_id)
    out = check_related_inputs(folder, module_id)
    out.update({mid: inputs_dict(folder, mid) for mid in (m.reads_inputs if m else [])})
    return out


def check_fingerprint(event: Event, folder: Path, module_id: str) -> str:
    """검사 입력의 지문 — 원고 밖에서 검사 결과를 바꿀 수 있는 것(행사 기본정보 전체, 이 문서와 reads_inputs의
    inputs, 근거 날짜 함수의 결과, 묶음 서식 설정)과 검사 규칙 판(app.checks.version.CHECKS_VERSION)의 해시.
    저장된 대조 결과는 원고 해시와 이 지문이 모두 같을 때만 다시 쓴다. 검사 규칙을 고쳐 판을 올리면 지문이
    달라져 저장된 결과 대신 다시 검사한다."""
    from app.checks import version as checks_version   # 호출 때 읽는다(판을 올리면 바로 반영)

    data = event.model_dump(mode="json", exclude=_FP_EXCLUDE)
    inputs = inputs_dict(folder, module_id)
    fn = registry.FACT_DATES.get(module_id)
    try:
        dates = sorted(str(d) for d in fn(event, inputs)) if fn else []
    except Exception:   # 근거 날짜 함수 오류는 검사 때 다시 드러난다. 지문은 '다름'으로만 남긴다
        dates = ["!오류"]
    dates += sorted(str(d) for d in _extra_dates(event, folder, module_id))
    opts = _bundle_options(event)
    value = {"event": data, "inputs": inputs, "dates": dates,
             "related": related_inputs(folder, module_id),
             "bundle": opts.model_dump(mode="json") if opts is not None else None,
             "checks_version": checks_version.CHECKS_VERSION}
    # 7단계: 허용 인원·금액(영수증 확정·출석 반영·만족도 재집계로 바뀜). 빈 목록이면 넣지 않는다 — 1~6단계 문서의
    # 지문이 그대로여서 저장된 대조 결과가 한꺼번에 다시 검사되지 않게
    people, amounts = extra_people(event, folder, module_id), extra_amounts(event, folder, module_id)
    if people:
        value["people"] = people
    if amounts:
        value["amounts"] = amounts
    ext_fp = module_check_fp(event, folder, module_id)
    if ext_fp is not None:
        value["module"] = ext_fp
    return _hash_value(value)


def module_check_fp(event: Event, folder: Path, module_id: str):
    """7단계: 모듈 전용 검사(pipeline.ext.CHECKS)가 읽는 폴더 값의 지문 재료(ext.CHECK_FP). 없으면 None."""
    from app.pipeline import ext
    fn = ext.lookup(ext.CHECK_FP, module_id)
    if fn is None:
        return None
    try:
        return fn(event, folder)
    except Exception:
        return "!오류"


def module_findings(event: Event, folder: Path, module_id: str, part: str, markdown: str,
                    inputs=None) -> list[Finding]:
    """7단계: 모듈 전용 검사(pipeline.ext.CHECKS — 결과보고 5-1). 등록이 없으면 빈 목록. 실패해도 저장·생성은 돈다."""
    from app.pipeline import ext
    fn = ext.lookup(ext.CHECKS, module_id)
    if fn is None:
        return []
    try:
        return list(fn(event, folder, part, markdown, inputs))
    except Exception:   # noqa: BLE001
        log.warning("모듈 전용 검사 실패(%s)", module_id, exc_info=True)
        return []


def default_checker(event: Event, folder: Path, module_id: str, part: str, markdown: str) -> list[Finding]:
    """모듈 선언의 검사 설정 + 근거 날짜 + 묶음 서식 설정으로 검사한다(E 단위 check_module_document).

    생성 파이프라인(H)과 같은 진입점이라 사용자 저장 뒤의 대조 결과가 생성 때와 같은 규칙을 따른다.
    장소 기한 주의(today·venue_deadline)는 여기서 붙이지 않는다 — 날짜에 따라 바뀌어 저장값으로 두지 않는다.
    """
    from app.checks.guests import marker_findings
    from app.checks.module_check import check_module_document

    inputs = inputs_dict(folder, module_id)
    found = check_module_document(
        module_id, normalize_for_check(markdown), event, inputs, _bundle_options(event),
        part=None if part == MAIN else part, related_inputs=related_inputs(folder, module_id),
        extra_dates=_extra_dates(event, folder, module_id),
        extra_people=extra_people(event, folder, module_id), extra_amounts=extra_amounts(event, folder, module_id))
    if part == MAIN:
        # 내빈 역할·'님' 검사는 경계 주석(<!-- block:내빈:n … -->)이 남은 정규화 전 원고로 한다(줄 번호도 원고와 맞다)
        found += marker_findings(module_id, markdown, inputs)
    found += module_findings(event, folder, module_id, part, markdown, inputs)
    return found


def run_check(event: Event, folder: Path, module_id: str, part: str, markdown: str,
              checker: Checker | None = None) -> list[Finding]:
    return (checker or default_checker)(event, folder, module_id, part, markdown)


# ---- 쓰기: 사용자 저장 ----------------------------------------------------------

def _new_meta(event: Event, folder: Path, module_id: str) -> DocMeta:
    snap = take_snapshot(event, folder, module_id)
    return DocMeta(module_id=module_id, created_at=now_kst(), files=[],
                   field_hashes=snap.field_hashes, artifact_hashes=snap.artifact_hashes)


def _existing_files(folder: Path, module_id: str) -> list[str]:
    base = artifact_dir(folder, module_id)
    return [name for name in PART_FILES.values() if (base / name).is_file()]


def _set_check(meta: DocMeta, part: str, findings: list[Finding], sha: str | None, fingerprint: str | None) -> None:
    if part == MAIN:
        meta.findings = list(findings)
        meta.checked_sha256 = sha
        meta.check_fingerprint = fingerprint
    else:
        st = meta.parts.setdefault(part, PartState())
        st.findings = list(findings)
        st.checked_sha256 = sha
        st.check_fingerprint = fingerprint


def stored_check(meta: DocMeta | None, part: str = MAIN) -> tuple[list[Finding], str | None, str | None]:
    """저장된 (대조 결과, 검사한 원고 해시, 검사 입력 지문)."""
    if meta is None:
        return [], None, None
    if part == MAIN:
        return list(meta.findings), meta.checked_sha256, meta.check_fingerprint
    st = meta.parts.get(part)
    if st is None:
        return [], None, None
    return list(st.findings), st.checked_sha256, st.check_fingerprint


def save_doc(event: Event, folder: Path, module_id: str, markdown: str, base_sha256: str | None,
             part: str = MAIN, checker: Checker | None = None) -> SaveResult:
    """사용자 저장(PUT). base_sha256은 읽을 때 받은 해시('' 또는 None = 아직 원고 없음).

    디스크 해시가 base와 다르면 DocConflict. 검사는 잠금 밖에서 먼저 돌리고, 잠금 안에서는
    해시 재확인 → 원고 교체 → meta 쓰기만 한다.
    """
    doc_module(module_id)
    check_part(module_id, part)
    fingerprint = check_fingerprint(event, folder, module_id)
    findings = run_check(event, folder, module_id, part, markdown, checker)
    new_sha = sha256_text(markdown)
    with artifact_lock(event.id, module_id):
        disk = current_sha(folder, module_id, part)
        if (disk or "") != (base_sha256 or ""):
            raise DocConflict()
        meta = read_meta(folder, module_id, strict=True)
        # '처음 생김' = 원고 파일이 하나도 없었다(meta 유무가 아니라 — 보관만 된 생성본·내보내기 기록이 있어도)
        first = not _existing_files(folder, module_id)
        if meta is None:
            meta = _new_meta(event, folder, module_id)
        atomic_write_text(part_path(folder, module_id, part), markdown)
        _set_check(meta, part, findings, new_sha, fingerprint)
        meta.files = _existing_files(folder, module_id)
        _write_meta(folder, meta)
    return SaveResult(meta=meta, sha256=new_sha, first_created=first)


# ---- 쓰기: 생성본 ---------------------------------------------------------------

_RECORD_KEYS = set(GenerationRecord.model_fields) - {"id", "created_at", "file", "sha256", "kind"}


def _validate_draft(module_id: str, draft: GenerationDraft) -> None:
    """파일을 쓰기 전에 검사한다 — 실패해도 generations/에 기록 없는 고아 파일이 남지 않게."""
    unknown = set(draft.info) - _RECORD_KEYS
    if unknown:
        raise ValueError(f"생성 기록에 없는 항목: {sorted(unknown)}")
    for part in draft.parts:
        if part == MAIN:
            raise ValueError("parts에 'main'을 넣지 않는다 — markdown이 main이다")
        check_part(module_id, part)
    for part in draft.part_findings:
        if part != MAIN and part not in draft.parts:
            raise ValueError(f"part_findings에 원고 없는 부분이 있습니다: {part}")
    for part in draft.part_meta:
        if part not in draft.parts or not has_own_meta(module_id, part):
            raise ValueError(f"part_meta는 원고가 있는 AI part에만 둔다: {part}")
    if not draft.include_main and not draft.parts:
        raise ValueError("main 없이 만든 생성본에는 부속 part가 하나 이상 있어야 합니다")


# part → (검사한 원고 해시, 검사 입력 지문). 대조 결과가 그 원고·입력의 것일 때만 해시를 적는다
CheckStamp = tuple[str | None, str | None]


def _write_generation_files(folder: Path, module_id: str, gen_id: str, draft: GenerationDraft,
                            fingerprint: str | None, extra: dict | None = None,
                            stamps: dict[str, CheckStamp] | None = None) -> tuple[GenerationRecord, GenSnapshot]:
    """생성본 파일·당시 기록을 쓴다. 새 이름이라 잠금 밖에서 써도 된다.

    stamps가 없으면 draft의 findings는 그 원고를 fingerprint 입력으로 검사한 결과로 본다.
    """
    _validate_draft(module_id, draft)
    stamps = stamps or {}
    # main 없는 생성본(7단계)은 sha256을 ''로 둔다 — 채택 판정(adopted_generation)이 main으로 잡지 않게
    main_sha = sha256_text(draft.markdown) if draft.include_main else ""
    rec = GenerationRecord(id=gen_id, created_at=now_kst(), file=f"{GENERATIONS_DIR}/{gen_id}.md",
                           kind="user" if gen_id.startswith(USER_PREFIX) else draft.kind,
                           sha256=main_sha, **draft.info)
    gdir = _gen_dir(folder, module_id)
    parts: dict[str, PartSnap] = {}
    for part, text in draft.parts.items():
        name = f"{gen_id}.{part}.md"
        sha = sha256_text(text)
        checked, fp = stamps.get(part, (sha, fingerprint))
        own = None
        if has_own_meta(module_id, part):
            pm = draft.part_meta.get(part) or PartMeta()
            own = pm.model_copy(update={
                "field_hashes": pm.field_hashes or dict(draft.snapshot.field_hashes),
                "artifact_hashes": pm.artifact_hashes or dict(draft.snapshot.artifact_hashes),
                "prose_hashes": pm.prose_hashes or dict(draft.snapshot.prose_hashes)})
        parts[part] = PartSnap(file=f"{GENERATIONS_DIR}/{name}", sha256=sha,
                               findings=draft.part_findings.get(part, []) if checked else [],
                               checked_sha256=checked, check_fingerprint=fp if checked else None, own=own)
    checked, fp = stamps.get(MAIN, (rec.sha256, fingerprint)) if draft.include_main else (None, None)
    snap = GenSnapshot(
        field_hashes=draft.snapshot.field_hashes, artifact_hashes=draft.snapshot.artifact_hashes,
        prose_hashes=draft.snapshot.prose_hashes, block_hashes=draft.block_hashes, findings=draft.findings if checked else [],
        checked_sha256=checked, check_fingerprint=fp if checked else None, parts=parts,
        main_included=draft.include_main, **(extra or {}),
    )
    if draft.include_main:
        atomic_write_text(gdir / f"{gen_id}.md", draft.markdown)
    for part, text in draft.parts.items():
        atomic_write_text(gdir / f"{gen_id}.{part}.md", text)
    atomic_write_text(gdir / f"{gen_id}.json", snap.model_dump_json(indent=2) + "\n")
    return rec, snap


def _apply_snapshot_main(meta: DocMeta, rec: GenerationRecord, snap: GenSnapshot) -> None:
    meta.generated_sha256 = snap.generated_sha256 if rec.id.startswith(USER_PREFIX) else rec.sha256
    meta.field_hashes = dict(snap.field_hashes) or meta.field_hashes
    meta.artifact_hashes = dict(snap.artifact_hashes)
    meta.prose_hashes = dict(snap.prose_hashes)
    meta.block_hashes = dict(snap.block_hashes)
    meta.refilled_sha256 = None
    meta.findings = list(snap.findings)
    meta.checked_sha256 = snap.checked_sha256
    meta.check_fingerprint = snap.check_fingerprint
    if not rec.id.startswith(USER_PREFIX):
        meta.provider_id = rec.provider_id
        meta.model = rec.model
        meta.created_at = rec.created_at


def _apply_snapshot_part(meta: DocMeta, rec: GenerationRecord, snap: GenSnapshot, part: str) -> None:
    ps = snap.parts[part]
    gen = snap.part_generated.get(part) if rec.id.startswith(USER_PREFIX) else ps.sha256
    st = PartState(generated_sha256=gen, findings=list(ps.findings), checked_sha256=ps.checked_sha256,
                   check_fingerprint=ps.check_fingerprint)
    if ps.own is not None:
        # 7단계: main 밖 AI part — 바뀜 판정 근거·블록 해시·검토 기록을 그 part 자리에(사용자판은 기록 id만 옛 것)
        old = meta.parts.get(part)
        gen_id = (old.generation_id if old is not None else None) if rec.id.startswith(USER_PREFIX) else rec.id
        st = st.model_copy(update={"own_meta": True, "generation_id": gen_id,
                                   **{k: getattr(ps.own, k) for k in PartMeta.model_fields}})
    meta.parts[part] = st


AdoptPolicy = Literal["auto", "never"]


def commit_generation(event: Event, folder: Path, module_id: str, draft: GenerationDraft,
                      replace_current: bool = False, adopt: AdoptPolicy = "auto") -> CommitResult:
    """생성본을 저장하고 현재본으로 채택할지 쓰기 직전에 판정한다(CAS).

    - part마다: 디스크 원고가 마지막 채택 생성본과 같으면(사용자가 안 고침) 새 생성본으로 바꾼다.
      고쳤으면 그대로 두고 has_newer_generation으로 알린다.
    - replace_current면 바로 바꾸되, 사용자가 고친 현재본은 덮기 전에 사용자판(u_)으로 남긴다(adopt와 같은 규칙).
    - adopt="never"(MCP 커넥터의 바깥 초안, docs/mcp-design.md 5-1·12장 1): 현재본을 바꾸지 않고 '새 초안 있음'
      으로만 둔다. 예외는 하나 — 이 문서의 원고 파일이 하나도 없을 때(첫 생성)는 auto와 같이 현재본이 된다.
      replace_current와 함께 쓰지 않는다.
    - 이 함수는 블로킹 I/O다. 생성 작업(async)에서는 commit_generation_async로 부른다.
    - first_created(원고 파일이 하나도 없다가 이번에 생김)면 호출자가 mark_tasks_in_progress를 부른다.
    - 버린 재작성본은 이 커밋 뒤에 archive_generation으로 남긴다(먼저 불러도 동작은 같다).
    """
    doc_module(module_id)
    if adopt not in ("auto", "never"):
        raise ValueError(f"알 수 없는 채택 규칙: {adopt}")
    if adopt == "never" and replace_current:
        raise ValueError("adopt='never'와 replace_current는 함께 쓸 수 없습니다")
    fingerprint = draft.snapshot.check_fingerprint or check_fingerprint(event, folder, module_id)
    gen_id = new_generation_id()
    rec, snap = _write_generation_files(folder, module_id, gen_id, draft, fingerprint)
    adopted_parts: list[str] = []
    kept: list[str] = []
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        first = not _existing_files(folder, module_id)
        if meta is None:
            meta = _new_meta(event, folder, module_id)
        texts = {**({MAIN: draft.markdown} if draft.include_main else {}), **draft.parts}
        if replace_current:
            user_parts = _user_parts_to_preserve(folder, module_id, meta, texts)
            if user_parts:
                _preserve_user_version(event, folder, module_id, meta, user_parts)
        for part, text in texts.items():
            disk = current_sha(folder, module_id, part)       # 쓰기 직전 디스크 해시(CAS)
            if adopt == "never":
                take = first                                  # 첫 생성만 현재본(12장 1)
            else:
                take = replace_current or not user_edited(meta, disk, part)
            if take:
                atomic_write_text(part_path(folder, module_id, part), text)
                if part == MAIN:
                    _apply_snapshot_main(meta, rec, snap)
                    _stamp_plan_facts(meta, event)
                else:
                    _apply_snapshot_part(meta, rec, snap, part)
                adopted_parts.append(part)
            else:
                kept.append(part)
        new_sha = {**({MAIN: rec.sha256} if draft.include_main else {}),
                   **{p: s.sha256 for p, s in snap.parts.items()}}
        if draft.include_main:
            meta.latest_part_sha = new_sha
        else:
            # 7단계: 일부 part만 만든 생성본 — 다른 part의 '새 초안 있음'은 그대로 둔다. 이전 새 초안을 버렸으면
            # (dismissed) 그 표시가 이 생성본 id로 되살아나지 않게 옛 해시를 넘기지 않는다
            prev = meta.latest_generation
            keep = prev is not None and prev not in meta.dismissed_generations
            meta.latest_part_sha = {**(meta.latest_part_sha if keep else {}), **new_sha}
        meta.generations.append(rec)
        meta.latest_generation = gen_id
        meta.files = _existing_files(folder, module_id)
        _write_meta(folder, meta)
    return CommitResult(generation=rec, adopted=MAIN in adopted_parts, adopted_parts=adopted_parts,
                        kept_parts=kept, first_created=first)


async def commit_generation_async(event: Event, folder: Path, module_id: str, draft: GenerationDraft,
                                  replace_current: bool = False, adopt: AdoptPolicy = "auto") -> CommitResult:
    """생성 작업(async)용 — 최종 쓰기 구간을 스레드에서 돌려 이벤트 루프를 막지 않는다."""
    return await asyncio.to_thread(commit_generation, event, folder, module_id, draft, replace_current, adopt)


def archive_generation(event: Event, folder: Path, module_id: str, draft: GenerationDraft) -> GenerationRecord:
    """채택 판정 없이 생성본만 남긴다(더 나빠 버린 재작성본을 사용자가 볼 수 있게, 2-5 규칙 3).

    '새 초안 있음' 표시(latest_generation)는 바꾸지 않는다. commit_generation 뒤에 부르는 것이 순서다.
    먼저 불러 meta만 생겨도 원고 파일이 없으므로 first_created 판정과 모듈 카드에는 영향이 없다.
    """
    doc_module(module_id)
    fingerprint = draft.snapshot.check_fingerprint or check_fingerprint(event, folder, module_id)
    rec, _ = _write_generation_files(folder, module_id, new_generation_id(), draft, fingerprint)
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        if meta is None:
            meta = _new_meta(event, folder, module_id)
        meta.generations.append(rec)
        meta.files = _existing_files(folder, module_id)
        _write_meta(folder, meta)
    return rec


def adopt_generation(event: Event, folder: Path, module_id: str, gen_id: str,
                     base_sha256: str | None = None) -> DocMeta:
    """생성본을 현재본으로 채택한다(7-2 adopt). 사용자가 고친 현재본은 generations/에 사용자판(u_)으로 보존.

    base_sha256을 주면 디스크 해시와 비교해 다르면 DocConflict(그 사이 다른 곳에서 고침).
    """
    doc_module(module_id)
    _safe_gen_id(gen_id)
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        if meta is None:
            raise DocNotFound("아직 만든 문서가 없습니다")
        rec = find_generation(meta, gen_id)
        snap = _read_gen_snapshot(folder, module_id, gen_id)
        disk_main = current_sha(folder, module_id, MAIN)
        if base_sha256 is not None and (disk_main or "") != base_sha256:
            raise DocConflict()
        texts = {MAIN: read_generation(folder, module_id, gen_id)} if snap.main_included else {}
        for part in snap.parts:
            texts[part] = read_generation(folder, module_id, gen_id, part)
        # 고친 현재본(이미 남아 있는 생성본과 다른 것)은 덮기 전에 사용자판으로 남긴다
        user_parts = _user_parts_to_preserve(folder, module_id, meta, texts)
        if user_parts:
            _preserve_user_version(event, folder, module_id, meta, user_parts)
        for part, text in texts.items():
            atomic_write_text(part_path(folder, module_id, part), text)
            if part == MAIN:
                _apply_snapshot_main(meta, rec, snap)
            else:
                _apply_snapshot_part(meta, rec, snap, part)
        if gen_id in meta.dismissed_generations:
            meta.dismissed_generations.remove(gen_id)
        meta.files = _existing_files(folder, module_id)
        _write_meta(folder, meta)
    return meta


def _user_parts_to_preserve(folder: Path, module_id: str, meta: DocMeta, parts) -> dict[str, str]:
    """잠금 안에서 부른다. 곧 덮을 part 중 사용자가 고쳤고, 이미 남아 있는 생성본과도 다른 원고."""
    known_main = {r.sha256 for r in meta.generations}
    out: dict[str, str] = {}
    for part in parts:
        disk = read_part(folder, module_id, part)
        if not user_edited(meta, disk.sha256, part):
            continue
        if part == MAIN and disk.sha256 in known_main:
            continue
        if part != MAIN and disk.sha256 == meta.latest_part_sha.get(part):
            continue
        out[part] = disk.text
    return out


def _preserve_user_version(event: Event, folder: Path, module_id: str, meta: DocMeta,
                           texts: dict[str, str]) -> GenerationRecord:
    """잠금 안에서 부른다. 사용자판을 generations/u_*.md로 남기고 기록에 더한다.

    대조 결과는 그것이 바로 이 원고를 검사한 것일 때만 옮긴다(앱 밖에서 고친 원고에 옛 결과를 붙이지 않게).
    """
    main_text = texts.get(MAIN)
    if main_text is None:
        main_text = read_part(folder, module_id, MAIN).text
    stamps: dict[str, CheckStamp] = {}
    findings: dict[str, list[Finding]] = {}
    for p, text in {MAIN: main_text, **texts}.items():
        got, checked, fp = stored_check(meta, p)
        if checked is not None and checked == sha256_text(text):
            stamps[p] = (checked, fp)
            findings[p] = got
        else:
            stamps[p] = (None, None)
            findings[p] = []
    own: dict[str, PartMeta] = {}
    for p in texts:
        st = meta.parts.get(p)
        if has_own_meta(module_id, p) and st is not None and st.own_meta:
            own[p] = PartMeta(**{k: getattr(st, k) for k in PartMeta.model_fields})
    draft = GenerationDraft(
        markdown=main_text,
        parts={p: t for p, t in texts.items() if p != MAIN},
        findings=findings[MAIN],
        part_findings={p: findings[p] for p in texts if p != MAIN},
        block_hashes=dict(meta.block_hashes),
        snapshot=Snapshot(field_hashes=dict(meta.field_hashes), artifact_hashes=dict(meta.artifact_hashes),
                          prose_hashes=dict(meta.prose_hashes)),
        part_meta=own,
    )
    extra = {"generated_sha256": meta.generated_sha256,
             "part_generated": {p: part_generated(meta, p) for p in texts if p != MAIN}}
    rec, _ = _write_generation_files(folder, module_id, new_generation_id(USER_PREFIX.rstrip("_")), draft,
                                     None, extra, stamps)
    meta.generations.append(rec)
    return rec


def dismiss_generation(event: Event, folder: Path, module_id: str, gen_id: str) -> DocMeta:
    """"새 초안 버리기" — has_newer_generation 표시를 끈다. 생성본 파일은 남긴다."""
    doc_module(module_id)
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        if meta is None:
            raise DocNotFound("아직 만든 문서가 없습니다")
        find_generation(meta, gen_id)
        if gen_id not in meta.dismissed_generations:
            meta.dismissed_generations.append(gen_id)
        _write_meta(folder, meta)
    return meta


def update_block_hashes(event: Event, folder: Path, module_id: str, hashes: dict[str, str]) -> DocMeta:
    """'표 다시 채우기' 뒤 고정 블록 원천 해시를 새 값으로 바꾼다(고정 블록 오래됨 표시를 끈다)."""
    doc_module(module_id)
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        if meta is None:
            raise DocNotFound("아직 만든 문서가 없습니다")
        meta.block_hashes = {**meta.block_hashes, **hashes}
        _write_meta(folder, meta)
    return meta


def record_refill(event: Event, folder: Path, module_id: str, *, part: str = MAIN, refilled_sha: str | None = None,
                  block_hashes: dict[str, str] | None = None, field_hashes: dict[str, str] | None = None,
                  artifact_hashes: dict[str, str] | None = None) -> DocMeta:
    """'표 다시 채우기' 뒤 meta 정리(2-7).

    - block_hashes: 다시 끼운 블록의 새 원천 해시(고정 블록 오래됨 끄기)
    - field_hashes: 바뀐 곳이 블록에만 나오는 필드의 지금 해시(기본정보 바뀜 끄기 — 호출자가 prose_hashes로 가린다).
      7단계: '@roster'도 여기로 온다(산출물 바뀜 해소 — 출석이 표에만 쓰였을 때)
    - artifact_hashes: 7단계 '산출물 바뀜 해소'(docs/stage7-design.md 1-3·2-2 4항) — 바뀐 앞선 산출물 값이 표에만
      쓰였고 AI에 간 사실(@fact:*)은 그대로일 때 그 산출물의 지금 해시(앞선 산출물 바뀜 끄기)
    - refilled_sha: 고치지 않은 생성본을 다시 채운 원고 해시('직접 고침'으로 보지 않게). 디스크가 그 해시일 때만
      적는다(그 사이 다른 곳에서 고쳤으면 적지 않는다)
    - part가 main 밖 AI part(has_own_meta — 결과보고 요약)면 세 해시를 그 part 자리(meta.parts[part])에 적는다.
      그 밖 part(계획서 기안 본문)는 1~6단계처럼 main 자리에 적는다
    """
    doc_module(module_id)
    check_part(module_id, part)
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        if meta is None:
            raise DocNotFound("아직 만든 문서가 없습니다")
        target: Any = meta
        if has_own_meta(module_id, part):
            target = meta.parts.setdefault(part, PartState())
        if block_hashes:
            target.block_hashes = {**target.block_hashes, **block_hashes}
        if field_hashes:
            target.field_hashes = {**target.field_hashes, **field_hashes}
        if artifact_hashes:
            target.artifact_hashes = {**target.artifact_hashes, **artifact_hashes}
        if refilled_sha is not None and current_sha(folder, module_id, part) == refilled_sha:
            if part == MAIN:
                meta.refilled_sha256 = refilled_sha
            else:
                meta.parts.setdefault(part, PartState()).refilled_sha256 = refilled_sha
        _write_meta(folder, meta)
    return meta


# ---- 내보내기 기록 ----------------------------------------------------------------

def record_export(event: Event, folder: Path, module_id: str, rec: ExportRecord) -> DocMeta:
    """내보낸 파일 기록. 같은 형식·역할의 옛 기록은 바꾼다."""
    doc_module(module_id)
    with artifact_lock(event.id, module_id):
        meta = read_meta(folder, module_id, strict=True)
        if meta is None:
            meta = _new_meta(event, folder, module_id)
        meta.exports = [e for e in meta.exports if (e.format, e.role) != (rec.format, rec.role)] + [rec]
        _stamp_plan_facts(meta, event)
        meta.files = _existing_files(folder, module_id)
        _write_meta(folder, meta)
    return meta


# ---- 7단계 P-9: 계획서 meta의 계획 당시 값(docs/stage7-design.md 1-3·2-1) -----------------------

PLAN_FACTS_MODULE = "plan"


def plan_facts_of(event: Event, at: datetime | None = None) -> PlanFacts:
    """행사의 일시·장소·정원 평문(개인정보 아님). 결과보고 '변경사항'의 '계획' 쪽 값이 된다."""
    return PlanFacts(date=event.start_date, start=event.starts_at.strftime("%H:%M"),
                     end=event.ends_at.strftime("%H:%M") if event.ends_at else None,
                     venue=event.venue.name, capacity=event.audience.capacity, at=at or now_kst())


def _stamp_plan_facts(meta: DocMeta, event: Event) -> None:
    """계획서 생성본을 채택하거나 내보낼 때 그때 값을 남긴다(잠금 안에서 부른다). 계획서가 아니면 아무것도 안 한다.
    옛 계획서(plan_facts 없음)는 다음 채택·내보내기 때부터 생긴다."""
    if meta.module_id == PLAN_FACTS_MODULE:
        meta.plan_facts = plan_facts_of(event)


def resolve_export_file(folder: Path, module_id: str, name: str) -> Path:
    """exports/ 안의 파일 경로. 경로 탈출(../, 절대 경로)과 없는 파일은 DocNotFound."""
    base = exports_dir(folder, module_id).resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError) as e:
        raise DocNotFound("파일을 찾을 수 없습니다") from e
    if not target.is_relative_to(base) or target == base or not target.is_file():
        raise DocNotFound("파일을 찾을 수 없습니다")
    return target


# ---- 일정 업무 '진행 중' ----------------------------------------------------------

def mark_tasks_in_progress(store: EventStore, event_id: str, module_id: str,
                           keys_only: Collection[str] | None = None) -> list[str]:
    """산출물을 처음 만들면 연결된 일정 업무를 '예정' → '진행 중'으로 올린다(2-7 끝, stage1-design 8장).

    일정 PATCH API와 같은 경로(schedule_lock 안에서 apply_patch → write_schedule)를 쓴다.
    이미 진행 중·완료·건너뜀이거나 뺀 업무는 건드리지 않는다. 바꾼 업무 key를 돌려준다.
    keys_only를 주면 그 업무만 올린다(4단계: 한 모듈에 업무가 여럿 — 현수막 품목표 저장은 banner_items만,
    지시서 내보내기는 banner_order만, docs/stage4-design.md 8장).
    """
    from app.schedule.planner import apply_patch
    from app.schedule.template import default_tasks

    with store.schedule_lock(event_id):
        event, folder = store.get(event_id)
        sf = store.read_schedule(event_id, folder)
        # 3단계: 함께 보는 모듈(related_modules)도 센다 — D-3 출력 업무는 서명부·자리배치로도 '진행 중'(8장)
        keys = [t.key for t in default_tasks(event) if t.touches(module_id)]
        keys += [c.key for c in sf.custom if c.module == module_id]
        if keys_only is not None:
            keys = [k for k in keys if k in set(keys_only)]
        changed: list[str] = []
        for key in dict.fromkeys(keys):
            state = sf.tasks.get(key, TaskState())
            if state.removed or state.status != "예정":
                continue
            sf = apply_patch(sf, key, SchedulePatch(status="진행 중"))
            changed.append(key)
        if changed:
            store.write_schedule(event_id, sf)
    return changed


def missing_requires(event: Event, module_id: str) -> list[str]:
    """requires 필드 중 비어 있는 것(None·빈 문자열·빈 목록)."""
    from app.events.schema import get_field

    out = []
    for path in doc_module(module_id).requires:
        v = get_field(event, path)
        if v is None or (isinstance(v, (str, list, dict)) and len(v) == 0):
            out.append(path)
    return out
