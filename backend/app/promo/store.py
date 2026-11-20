"""홍보물 전용 저장소(docs/stage4-design.md 2-1, 1-3 '산출물 저장'·'바뀜 판정').

행사 폴더 안 배치(개인정보 없음 — private/ 밖):

    outputs/<module>/            module = poster | banner | signage | slides
      inputs.json                모듈 입력(contracts.PROMO_INPUTS)
      meta.json                  PromoMeta(ArtifactMeta를 넓힘) — 모듈 카드·바뀜이 그대로 읽는다
      variants/<vid>.html        AI 시안 원고(표식 그대로). 생성본은 고치지 않는다
      current.html               대표 시안의 현재본(사용자가 고치는 파일)
      current.u_<n>.html         '새 시안으로 바꾸기' 때 보존한 사용자 수정본
      formats/<format_id>.<font>.json   판형별 변환 결과(PromoFormatResult — 문구 없음)
      exports/                   출력 파일
      order.json                 (banner만) 발주 지시서 입력(OrderSheet)

계약(A) 갈래가 둔 것은 **읽기와 바뀜 판정 자리**다: 경로·입력 읽기/쓰기·meta 읽기/쓰기·현재본 해시
(current_sha)·카드 값(card_flags)·스냅숏(take_snapshot). 포스터(P) 갈래가 더한 것(파일 끝 절):
시안 저장·보관 상한(add_variant·prune), 대표 고르기(choose — CAS·사용자 수정본 `current.u_<n>.html` 보존),
HTML 원문 저장(save_current — 정제·CAS), 글자 조각 문구 표(roles_of·apply_roles), 판형 고정·문구 덮어쓰기,
출력 파일(next_stem·resolve_file)과 판형 결과(formats/*.json). 잠금은 2단계 docs.store.artifact_lock을
그대로 빌린다(2-1). 행사 사실은 current.html에 `<span class="fact">` 조각으로 들어가고, 출력 때 지금 값으로
다시 채운다(values.refill_spans).
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.contracts import PROMO_INPUTS, PROMO_MODULES, PromoMeta
from app.docs import store as ds
from app.events.artifacts import META_FILE, _hash_value, hash_fields
from app.events.schema import Event
from app.events.store import atomic_write_text
from app.modules import registry

CURRENT_FILE = "current.html"
INPUTS_FILE = "inputs.json"
VARIANTS_DIR = "variants"
FORMATS_DIR = "formats"
EXPORTS_DIR = "exports"
ORDER_FILE = "order.json"   # banner만

# 잠금은 2단계 저장소의 산출물 단위 잠금을 그대로 쓴다(2-1). 최종 쓰기 구간에만 쥔다
artifact_lock = ds.artifact_lock


class PromoNotFound(Exception):
    """홍보물 모듈이 아니거나 없는 파일."""

    def __init__(self, message: str = "홍보물을 찾을 수 없습니다.") -> None:
        super().__init__(message)


# ---- 모듈·경로 -------------------------------------------------------------------------

def is_promo(module_id: str | None) -> bool:
    return module_id in PROMO_MODULES


def check_module(module_id: str) -> str:
    """홍보물 모듈 id만 통과(경로 조각으로 쓰이므로 목록에 있는 id만)."""
    if not is_promo(module_id):
        raise PromoNotFound(f"홍보물 모듈이 아닙니다: {module_id}")
    return module_id


def artifact_dir(folder: Path, module_id: str) -> Path:
    return Path(folder) / "outputs" / check_module(module_id)


def current_path(folder: Path, module_id: str) -> Path:
    return artifact_dir(folder, module_id) / CURRENT_FILE


def exports_dir(folder: Path, module_id: str) -> Path:
    return artifact_dir(folder, module_id) / EXPORTS_DIR


def current_sha(folder: Path, module_id: str) -> str | None:
    """대표 시안 현재본(current.html) 해시. 없으면 None. 앞선 산출물 바뀜(banner·signage·slides → poster)의 근거.

    표시판·슬라이드처럼 대표 시안이 없는(코드 틀) 모듈은 current.html이 없으면 None이다. 그런 모듈의 '현재본'을
    다르게 정하려면(예: 마지막 출력 원본 해시) 그 갈래가 이 함수를 넓힌다.
    """
    try:
        return ds.sha256_bytes(current_path(folder, module_id).read_bytes())
    except FileNotFoundError:
        return None


# ---- 입력 -------------------------------------------------------------------------------

def inputs_model(module_id: str) -> type[BaseModel]:
    model = PROMO_INPUTS.get(check_module(module_id))
    if model is None:   # PROMO_INPUTS는 네 모듈을 모두 덮는다 — 계약이 어긋나면 알린다
        raise PromoNotFound(f"입력 모델이 없습니다: {module_id}")
    return model


def read_inputs(folder: Path, module_id: str, strict: bool = False) -> BaseModel:
    """inputs.json을 모듈 입력 모델로. 파일이 없으면 기본값. 깨졌으면 strict면 ValueError, 아니면 기본값."""
    model = inputs_model(module_id)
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
            raise ValueError(f"{module_id} 입력(inputs.json)이 손상됐습니다. 입력을 다시 저장하세요.") from e
        return model()


def inputs_dict(folder: Path, module_id: str) -> dict:
    return read_inputs(folder, module_id).model_dump(mode="json")


def write_inputs(folder: Path, module_id: str, data: BaseModel) -> None:
    """원자적 저장. 잠금·검증·이름 후보 확인은 부르는 쪽(API)이 한다."""
    model = inputs_model(module_id)
    value = data if isinstance(data, model) else model.model_validate(data)
    atomic_write_text(artifact_dir(folder, module_id) / INPUTS_FILE, value.model_dump_json(indent=2) + "\n")


# 포스터 입력 가운데 출력 때 끼우는 칸(docs/changes-design.md 11-3 ②). brief·headline·subtitle·concept·variants는
# 다음 시안의 AI 입력이라 지금 출력물을 바꾸지 않는다 — '@inputs' 근거에 넣으면 [다시 출력]이 아무것도 고치지 않고
# 항목만 끈다. 현수막의 '@inputs:poster'도 같은 보기를 쓴다(품목 원고는 문의처·신청·QR·식순 켬만 빌린다)
POSTER_PRINTED_INPUTS = ("apply_text", "contact", "qr_url", "signature", "show_program", "show_program_owner",
                         "formats")


def _hash_view(module_id: str, d: dict) -> dict:
    if module_id == "poster":
        return {k: d.get(k) for k in POSTER_PRINTED_INPUTS}
    if module_id == "banner":
        # 현수막 품목 상태·업체 시안 확인 칸은 시안 내용이 아니다 — 바꿔도 '입력 바뀜'이 아니다(현수막 B 갈래).
        # 품목 시안 고정(variant_source·variant_id)은 품목별 '내보낸 파일 오래됨'이 맡는다
        from app.promo.banner import hash_view
        return hash_view(d)
    return d


def inputs_hash(folder: Path, module_id: str, data: dict | None = None) -> str:
    """inputs.json 해시(글 문서 docs.store.inputs_hash와 같은 식). '@inputs' 바뀜의 근거 — 출력물에 닿는 칸만 센다."""
    d = inputs_dict(folder, module_id) if data is None else data
    return _hash_value(_hash_view(module_id, d))


def inputs_hashes(folder: Path, module_id: str, data: dict | None = None) -> set[str]:
    """'@inputs' 근거로 받아 주는 지금 해시들: 지금 방식 + 옛 방식(해시 보기를 좁히기 전, 2026-11-19). 저장된 값이
    둘 중 하나와 같으면 입력이 바뀌지 않았다 — 해시 방식을 바꿨다고 모든 홍보물이 한 번씩 '입력 바뀜'이 뜨지 않게."""
    d = inputs_dict(folder, module_id) if data is None else data
    out = {_hash_value(_hash_view(module_id, d))}
    if module_id == "poster":
        out.add(_hash_value(d))
    elif module_id == "banner":
        from app.promo.banner import hash_view
        out.add(_hash_value(hash_view(d, keep_variant=True)))
    return out


# ---- meta ------------------------------------------------------------------------------

def read_meta(folder: Path, module_id: str) -> PromoMeta | None:
    """meta.json을 PromoMeta로. 없거나 깨졌으면 None(카드·화면이 깨지지 않게)."""
    path = artifact_dir(folder, module_id) / META_FILE
    try:
        return PromoMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, ValueError, ValidationError):
        return None


def write_meta(folder: Path, meta: PromoMeta) -> None:
    atomic_write_text(artifact_dir(folder, meta.module_id) / META_FILE, meta.model_dump_json(indent=2) + "\n")


# ---- 사용자 수정·새 시안(2단계 규칙과 같은 뜻) -------------------------------------------------

def user_edited(meta: PromoMeta | None, disk_sha: str | None) -> bool:
    """현재본이 대표로 고를 때의 생성본과 다름(sha(current.html) ≠ generated_sha256, 2-1)."""
    if meta is None or disk_sha is None or meta.generated_sha256 is None:
        return False
    return disk_sha != meta.generated_sha256


def has_newer_generation(meta: PromoMeta | None) -> bool:
    """대표 시안보다 나중에 들어온 시안(초안·말로 고치기·가져오기)이 있다. 판형 전용 시안(format_ai)은 세지 않는다.

    새 시안은 대표를 덮지 않으므로(2-1), 화면은 이 값으로 '새 시안 있음'만 알린다. 대표가 없으면 False.
    """
    if meta is None or meta.chosen_variant is None:
        return False
    chosen = next((v for v in meta.variants if v.id == meta.chosen_variant), None)
    if chosen is None:
        return False
    return any(v.created_at > chosen.created_at and v.origin != "format_ai" for v in meta.variants)


def card_flags(folder: Path, module_id: str) -> dict:
    """모듈 카드(ArtifactView)의 홍보물 값 — stale.doc_flags가 부른다(1-3 ②).

    user_edited·has_newer_generation은 디스크·PromoMeta로, 오류·주의 수는 PromoMeta.finding_counts(대표 판형
    검사 수, 생성·출력 갈래가 적는다)로 낸다. 내보낸 파일 오래됨(export_stale)은 출력 갈래가 정하므로 여기서는 내지 않는다.
    """
    meta = read_meta(folder, module_id)
    if meta is None:
        return {}
    disk = current_sha(folder, module_id)
    return {
        "user_edited": user_edited(meta, disk),
        "has_newer_generation": has_newer_generation(meta),
        "finding_counts": dict(meta.finding_counts),
    }


# ---- 바뀜 판정 근거(1-3 ③) --------------------------------------------------------------

def _optional_paths(module_id: str, inputs: BaseModel) -> set[str]:
    """입력에 따라 바뀜 근거에서 빼는 event 필드(3-1·3-3 '바뀜'). 포스터는 식순을 넣을 때만, 표시판은 시간 줄을
    쓰는 장이 있을 때만 program을 본다. 포스터 summary는 늘 뺀다."""
    if module_id == "poster":
        # 요약(summary)은 포스터에 찍히지 않는다(행사 성격 한 줄 제안에만 씀, 11-3 ③)
        return {"summary"} | ({"program"} if not getattr(inputs, "show_program", True) else set())
    if module_id == "signage" and not any(getattr(i, "show_time", False) for i in getattr(inputs, "items", [])):
        return {"program"}
    return set()


def tracked_paths(module_id: str, inputs: BaseModel | None = None) -> list[str]:
    m = registry.get(check_module(module_id))
    assert m is not None
    skip = _optional_paths(module_id, inputs) if inputs is not None else set()
    return [p for p in ds.tracked_paths(m) if p not in skip]


def take_snapshot(event: Event, folder: Path, module_id: str) -> ds.Snapshot:
    """홍보물 생성·출력 작업이 입력을 읽을 때 부른다(1-3 ③). 글 문서 저장소의 doc_module을 거치지 않는다.

    - field_hashes: requires·uses 필드(입력에 따라 program 뺌) + '@inputs'(이 모듈 inputs.json)
    - artifact_hashes: reads_artifacts 중 현재본 해시를 낼 수 있는 모듈(글 문서 또는 홍보물 저장소)의 해시.
      그때 없던 산출물은 ''(나중에 생기면 바뀜)
    - prose_hashes·check_fingerprint는 글 문서 전용이라 비운다

    결과는 PromoMeta.field_hashes·artifact_hashes에 그대로 넣는다(커밋은 포스터·출력 갈래).
    """
    m = registry.get(check_module(module_id))
    assert m is not None
    inputs = read_inputs(folder, module_id)
    fh = hash_fields(event, tracked_paths(module_id, inputs))
    fh[ds.INPUTS_KEY] = inputs_hash(folder, module_id, inputs.model_dump(mode="json"))
    if module_id == "banner":
        # 현수막 품목은 포스터 입력(문의처·신청·모집 QR·식순 켬)을 빌려 쓴다 — 그 입력이 바뀌면 현수막도 바뀜
        fh[ds.INPUTS_OF + "poster"] = inputs_hash(folder, "poster")
    ah: dict[str, str] = {}
    for other in m.reads_artifacts:
        if ds.has_current(other):
            ah[other] = ds.artifact_sha(folder, other) or ""
    return ds.Snapshot(field_hashes=fh, artifact_hashes=ah)


# =============================================================================================
# 포스터(P) 갈래 — 시안·대표·현재본·문구 표·판형 고정(docs/stage4-design.md 2-1, 2-7 3번, 7-2)
# =============================================================================================

import html as _html   # noqa: E402
import re as _re       # noqa: E402
from datetime import datetime as _dt   # noqa: E402

from app.contracts import Finding, PromoExport, PromoFormatResult, PromoRole, PromoVariant   # noqa: E402
from app.events.store import now_kst   # noqa: E402

_VID = _re.compile(r"^[gvu]_[0-9A-Za-z]{6,40}$")
SIDE_SUFFIX = ".json"        # variants/<vid>.json — 시안 검사 결과·스냅숏(문구 없음)
THUMB_SUFFIX = ".png"        # variants/<vid>.png — 썸네일(긴 변 480px)
_FILE_NAME = _re.compile(r"^[0-9A-Za-z가-힣_\-]+(\.[0-9A-Za-z]{1,5})$")
OVERRIDE_ROLES = ("eyebrow", "title", "subtitle", "cta")   # 질문 15


class PromoConflict(Exception):
    """CAS 해시가 다름·사용자 수정본을 덮으려 함(409 conflict)."""


class PromoInvalid(ValueError):
    """잠긴 조각 수정·모르는 칸 등(422 invalid)."""


class VariantSide(BaseModel):
    """variants/<vid>.json — 시안 하나의 검사 결과(문구 없음)와 그때의 바뀜 근거."""
    findings: list[Finding] = []
    field_hashes: dict[str, str] = {}
    artifact_hashes: dict[str, str] = {}
    format_id: str = "a4_p"
    abs_units: bool = False       # 절대 단위가 남은 시안 — 같은 비율 판형에도 틀(2-7)


def new_meta(module_id: str) -> PromoMeta:
    return PromoMeta(module_id=check_module(module_id), created_at=now_kst(), files=[], field_hashes={},
                     current_file=CURRENT_FILE)


def read_or_new_meta(folder: Path, module_id: str) -> PromoMeta:
    return read_meta(folder, module_id) or new_meta(module_id)


def check_vid(vid: str) -> str:
    if not _VID.match(vid or ""):
        raise PromoNotFound("시안을 찾을 수 없습니다.")
    return vid


def variants_dir(folder: Path, module_id: str) -> Path:
    return artifact_dir(folder, module_id) / VARIANTS_DIR


def variant_path(folder: Path, module_id: str, vid: str) -> Path:
    return variants_dir(folder, module_id) / f"{check_vid(vid)}.html"


def thumb_path(folder: Path, module_id: str, vid: str) -> Path:
    return variants_dir(folder, module_id) / f"{check_vid(vid)}{THUMB_SUFFIX}"


def read_variant(folder: Path, module_id: str, vid: str) -> str:
    try:
        return variant_path(folder, module_id, vid).read_text(encoding="utf-8")
    except FileNotFoundError as e:
        raise PromoNotFound("시안 파일이 없습니다.") from e


def read_side(folder: Path, module_id: str, vid: str) -> VariantSide:
    p = variants_dir(folder, module_id) / f"{check_vid(vid)}{SIDE_SUFFIX}"
    try:
        return VariantSide.model_validate_json(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, ValidationError):
        return VariantSide()


def find_variant(meta: PromoMeta | None, vid: str) -> PromoVariant:
    for v in (meta.variants if meta else []):
        if v.id == vid:
            return v
    raise PromoNotFound("시안을 찾을 수 없습니다.")


def read_current(folder: Path, module_id: str) -> str | None:
    try:
        return current_path(folder, module_id).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def _keep_ids(meta: PromoMeta) -> set[str]:
    keep = {meta.chosen_variant} if meta.chosen_variant else set()
    keep |= set(meta.format_variants.values())
    return keep


def _item_pins(folder: Path, module_id: str) -> set[str]:
    """현수막 품목에 고정한 생성본(BannerItem.variant_id) — 보관 상한에서 세지 않는다(통합)."""
    if module_id != "banner":
        return set()
    try:
        inputs = read_inputs(folder, module_id)
    except (OSError, ValueError):
        return set()
    return {it.variant_id for it in getattr(inputs, "items", []) if it.variant_source == "own" and it.variant_id}


def prune(folder: Path, meta: PromoMeta, keep: int) -> list[str]:
    """최근 keep개만 남긴다(PromoSettings.variant_keep, 2-1). 대표·판형 고정 시안은 지우지 않는다."""
    pinned = _keep_ids(meta) | _item_pins(folder, meta.module_id)
    ordered = sorted(meta.variants, key=lambda v: v.created_at, reverse=True)
    survivors: list[PromoVariant] = []
    dropped: list[str] = []
    free = 0
    for v in ordered:
        if v.id in pinned:
            survivors.append(v)
        elif free < keep:
            survivors.append(v)
            free += 1
        else:
            dropped.append(v.id)
    if dropped:
        meta.variants = sorted(survivors, key=lambda v: v.created_at)
        for vid in dropped:
            for suf in (".html", SIDE_SUFFIX, THUMB_SUFFIX):
                try:
                    (variants_dir(folder, meta.module_id) / f"{vid}{suf}").unlink()
                except FileNotFoundError:
                    pass
    return dropped


def add_variant(event_id: str, folder: Path, module_id: str, html_text: str, record: PromoVariant, *,
                side: VariantSide | None = None, thumb: bytes | Path | None = None, keep: int = 12) -> PromoVariant:
    """시안 하나 저장(생성본은 고치지 않는다). 대표는 바꾸지 않는다(2-1 — 새 시안은 대표를 덮지 않음)."""
    vid = check_vid(record.id)
    d = variants_dir(folder, module_id)
    data = html_text.encode("utf-8")
    rec = record.model_copy(update={"file": f"{VARIANTS_DIR}/{vid}.html", "sha256": ds.sha256_bytes(data)})
    with artifact_lock(event_id, module_id):
        d.mkdir(parents=True, exist_ok=True)
        atomic_write_text(d / f"{vid}.html", html_text)
        atomic_write_text(d / f"{vid}{SIDE_SUFFIX}", (side or VariantSide()).model_dump_json(indent=1) + "\n")
        if thumb is not None:
            (d / f"{vid}{THUMB_SUFFIX}").write_bytes(thumb.read_bytes() if isinstance(thumb, Path) else thumb)
        meta = read_or_new_meta(folder, module_id)
        meta.variants = [v for v in meta.variants if v.id != vid] + [rec]
        prune(folder, meta, keep)
        write_meta(folder, meta)
    return rec


def _next_user_file(folder: Path, module_id: str) -> Path:
    d = artifact_dir(folder, module_id)
    n = 1
    while (d / f"current.u_{n}.html").exists():
        n += 1
    return d / f"current.u_{n}.html"


def choose(event: Event, folder: Path, module_id: str, vid: str, *, values: dict[str, str],
           base_sha256: str | None = None, replace_current: bool = False) -> PromoMeta:
    """대표로 고르기(2-7 3번): 생성본 → current.html(표식을 사실 조각으로). CAS — base_sha256이 디스크와 다르면
    PromoConflict. 사용자 수정본이 있으면 replace_current일 때만 바꾸고 `current.u_<n>.html`로 보존한다."""
    from app.promo.values import fill_markers
    with artifact_lock(event.id, module_id):
        meta = read_or_new_meta(folder, module_id)
        rec = find_variant(meta, vid)
        src = read_variant(folder, module_id, vid)
        disk = current_sha(folder, module_id)
        if base_sha256 is not None and disk is not None and base_sha256 != disk:
            raise PromoConflict("다른 곳에서 대표 시안이 바뀌었습니다. 화면을 새로 읽은 뒤 다시 고르세요.")
        if user_edited(meta, disk):
            if not replace_current:
                raise PromoConflict("대표 시안을 고친 내용이 있습니다. 바꾸려면 '고친 판 보존하고 바꾸기'를 고르세요.")
            cur = read_current(folder, module_id)
            if cur is not None:
                atomic_write_text(_next_user_file(folder, module_id), cur)
        text = fill_markers(src, values)
        atomic_write_text(current_path(folder, module_id), text)
        side = read_side(folder, module_id, vid)
        meta.chosen_variant = rec.id
        meta.generated_sha256 = ds.sha256_text(text)
        meta.provider_id, meta.model = rec.provider_id, rec.model
        meta.masked_counts = dict(rec.masked_counts)
        meta.findings = list(side.findings)
        meta.checked_sha256 = meta.generated_sha256
        meta.finding_counts = _counts(meta.findings)
        snap = take_snapshot(event, folder, module_id)
        meta.field_hashes, meta.artifact_hashes = snap.field_hashes, snap.artifact_hashes
        meta.files = sorted(set(meta.files) | {CURRENT_FILE})
        write_meta(folder, meta)
    return meta


def _counts(findings: list[Finding]) -> dict[str, int]:
    c = {"오류": 0, "주의": 0, "정보": 0}
    for f in findings:
        c[f.level] = c.get(f.level, 0) + 1
    return c


def save_current(event_id: str, folder: Path, module_id: str, text: str, base_sha256: str | None,
                 findings: list[Finding] | None = None) -> PromoMeta:
    """현재본 원문 저장(정제는 부르는 쪽이 한 뒤). CAS — base_sha256이 디스크와 다르면 PromoConflict."""
    with artifact_lock(event_id, module_id):
        meta = read_meta(folder, module_id)
        disk = current_sha(folder, module_id)
        if meta is None or meta.chosen_variant is None or disk is None:
            raise PromoNotFound("대표 시안을 먼저 고르세요.")
        if base_sha256 is None or base_sha256 != disk:
            raise PromoConflict("다른 곳에서 대표 시안이 바뀌었습니다. 화면을 새로 읽은 뒤 다시 저장하세요.")
        atomic_write_text(current_path(folder, module_id), text)
        if findings is not None:
            meta.findings = list(findings)
            meta.checked_sha256 = ds.sha256_text(text)
            meta.finding_counts = _counts(meta.findings)
        write_meta(folder, meta)
    return meta


# ---- 문구 표(글자 조각 단위, 2-1) --------------------------------------------------------------

_STYLE_BLOCK = _re.compile(r"(<style\b[^>]*>.*?</style>)", _re.S | _re.I)
_TAG = _re.compile(r"(<[^>]+>)")
_TAG_NAME = _re.compile(r"^</?\s*([A-Za-z][A-Za-z0-9:-]*)")
_ATTR_ROLE = _re.compile(r'\bdata-role="([^"]*)"')
_VOID_TAGS = frozenset({"br", "hr", "wbr", "img", "meta", "link", "input", "source", "area", "col", "embed",
                        "param", "track", "base"})
TABLE_ROLES = ("eyebrow", "title", "subtitle", "facts", "program", "cta", "host")


def _walk(text: str):
    """현재본을 조각으로 나눠 (조각 번호, 글자, role, role 순번, part 순번, 잠김)을 낸다.

    <style> 안은 건너뛴다. data-role 블록 안 글자 조각만(바깥 role 기준, deco 제외). 잠김 = 사실 조각 안이거나
    표식(`{{…}}`)이 든 조각(식순표)."""
    from app.promo.values import MARKER_RE
    tokens: list[str] = []
    for chunk in _STYLE_BLOCK.split(text or ""):
        if _STYLE_BLOCK.fullmatch(chunk or ""):
            tokens.append(chunk)
        else:
            tokens += [t for t in _TAG.split(chunk) if t != ""]
    stack: list[tuple[str, str | None, bool]] = []    # (tag, role, fact)
    role_counts: dict[str, int] = {}
    part_counts: dict[tuple[str, int], int] = {}
    cur_role: tuple[str, int] | None = None
    for i, tok in enumerate(tokens):
        if tok.startswith("<style") or tok.startswith("<STYLE"):
            continue
        if tok.startswith("<"):
            if tok.startswith("<!--"):
                continue
            m = _TAG_NAME.match(tok)
            if not m:
                continue
            name = m.group(1).lower()
            if tok.startswith("</"):
                for k in range(len(stack) - 1, -1, -1):
                    if stack[k][0] == name:
                        del stack[k:]
                        break
                if not any(r for _, r, _ in stack if r in TABLE_ROLES or r == "deco"):
                    cur_role = None
                continue
            if name in _VOID_TAGS or tok.rstrip().endswith("/>"):
                continue
            rm = _ATTR_ROLE.search(tok)
            role = rm.group(1) if rm else None
            fact = 'class="fact"' in tok and "data-fact=" in tok
            outer = [r for _, r, _ in stack if r in TABLE_ROLES or r == "deco"]
            if role in TABLE_ROLES and not outer:
                idx = role_counts.get(role, 0)
                role_counts[role] = idx + 1
                cur_role = (role, idx)
            stack.append((name, role, fact))
            continue
        if cur_role is None or not tok.strip():
            continue
        if any(r == "deco" for _, r, _ in stack):
            continue
        locked = any(f for _, _, f in stack) or bool(MARKER_RE.search(tok))
        key = cur_role
        part = part_counts.get(key, 0)
        part_counts[key] = part + 1
        yield i, tokens, key[0], key[1], part, locked


def roles_of(text: str) -> list[PromoRole]:
    """문구 표(PromoView.roles). 글자는 HTML 엔티티를 푼 값."""
    return [PromoRole(role=r, index=idx, part=p, text=_html.unescape(toks[i]), locked=locked)
            for i, toks, r, idx, p, locked in _walk(text)]


def apply_roles(text: str, edits: list[dict]) -> str:
    """문구 표 고침 → 새 현재본. 조각 글자만 바꾸고 안쪽 마크업은 그대로 둔다. 잠긴 조각을 바꾸면 PromoInvalid."""
    want: dict[tuple[str, int, int], str] = {}
    for e in edits:
        try:
            want[(str(e["role"]), int(e["index"]), int(e["part"]))] = str(e["text"])
        except (KeyError, TypeError, ValueError) as err:
            raise PromoInvalid("문구 표 칸은 role·index·part·text가 있어야 합니다.") from err
    tokens: list[str] | None = None
    seen: set[tuple[str, int, int]] = set()
    for i, toks, r, idx, p, locked in _walk(text):
        tokens = toks
        key = (r, idx, p)
        if key not in want:
            continue
        seen.add(key)
        new = want[key]
        old = _html.unescape(toks[i])
        if new == old:
            continue
        if locked:
            raise PromoInvalid("사실 값(표식) 조각은 고칠 수 없습니다. 행사 기본정보에서 바꾸세요.")
        if not new.strip():
            raise PromoInvalid("글자 조각을 비울 수 없습니다. 지우려면 HTML 고치기를 쓰세요.")
        if "{{" in new or "}}" in new:
            raise PromoInvalid("문구 표에서 표식을 새로 넣을 수 없습니다.")
        lead = toks[i][: len(toks[i]) - len(toks[i].lstrip())]
        tail = toks[i][len(toks[i].rstrip()):]
        toks[i] = lead + _html.escape(new.strip(), quote=False) + tail
    missing = set(want) - seen
    if missing:
        raise PromoInvalid("없는 문구 표 칸입니다: " + ", ".join(f"{r}#{i}.{p}" for r, i, p in sorted(missing)))
    if tokens is None:
        return text
    return "".join(tokens)


# ---- 판형 고정·문구 덮어쓰기(2-1, 질문 4·15) ------------------------------------------------------

def set_format_variant(event_id: str, folder: Path, module_id: str, format_id: str, vid: str | None) -> PromoMeta:
    with artifact_lock(event_id, module_id):
        meta = read_or_new_meta(folder, module_id)
        if vid is None:
            meta.format_variants.pop(format_id, None)
        else:
            find_variant(meta, check_vid(vid))
            meta.format_variants[format_id] = vid
        write_meta(folder, meta)
    return meta


def set_overrides(event_id: str, folder: Path, module_id: str, format_id: str, roles: list[dict]) -> PromoMeta:
    """판형별 문구 덮어쓰기(eyebrow·title·subtitle·cta만). 원래 블록과 표식 집합이 같아야 받는다.
    빈 글자는 그 덮어쓰기를 지운다."""
    from app.promo.templates import _check_override
    from app.promo.templates.blocks import extract, markers_in
    with artifact_lock(event_id, module_id):
        meta = read_meta(folder, module_id)
        cur = read_current(folder, module_id)
        if meta is None or cur is None:
            raise PromoNotFound("대표 시안을 먼저 고르세요.")
        vb = extract(cur)
        table = dict(meta.overrides.get(format_id, {}))
        for r in roles:
            try:
                role, idx, text = str(r["role"]), int(r["index"]), str(r.get("text", ""))
            except (KeyError, TypeError, ValueError) as err:
                raise PromoInvalid("덮어쓰기 칸은 role·index·text가 있어야 합니다.") from err
            if role not in OVERRIDE_ROLES:
                raise PromoInvalid("문구 덮어쓰기는 머리말·제목·부제·행동 문구만 됩니다.")
            key = f"{role}#{idx}"
            if key not in vb.blocks:
                raise PromoInvalid(f"대표 시안에 없는 블록입니다: {key}")
            if not text.strip():
                table.pop(key, None)
                continue
            if not _check_override(key, text, markers_in(vb.blocks[key])):
                raise PromoInvalid("덮어쓰기 글자는 원래 블록과 같은 표식을 가져야 하고 태그를 쓸 수 없습니다.")
            table[key] = text
        if table:
            meta.overrides[format_id] = table
        else:
            meta.overrides.pop(format_id, None)
        write_meta(folder, meta)
    return meta


# ---- 판형 결과·출력 파일(5장) -----------------------------------------------------------------

def formats_dir(folder: Path, module_id: str) -> Path:
    return artifact_dir(folder, module_id) / FORMATS_DIR


def result_name(format_id: str, font_sha256: str) -> str:
    return f"{_re.sub(r'[^A-Za-z0-9_-]', '_', format_id)}.{font_sha256[:8]}.json"


def read_results(folder: Path, module_id: str, meta: PromoMeta | None = None) -> list[PromoFormatResult]:
    meta = meta or read_meta(folder, module_id)
    out: list[PromoFormatResult] = []
    for name in (meta.format_results if meta else []):
        try:
            out.append(PromoFormatResult.model_validate_json(
                (formats_dir(folder, module_id) / name).read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError, ValidationError):
            continue
    return out


def list_exports(folder: Path, module_id: str) -> list[str]:
    d = exports_dir(folder, module_id)
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file() and not p.name.startswith("."))


def next_stem(folder: Path, module_id: str, stem: str, exts: tuple[str, ...]) -> str:
    """'포스터_A4세로_2026-12-10' → '…_01'(한 묶음의 PDF·PNG·zip이 같은 번호를 쓰게). 덮어쓰지 않는다."""
    have = set(list_exports(folder, module_id))
    n = 1
    while any(f"{stem}_{n:02d}{e}" in have for e in exts):
        n += 1
    return f"{stem}_{n:02d}"


def resolve_file(folder: Path, module_id: str, name: str) -> Path:
    """exports/ 안 파일만. 경로 탈출·숨은 파일·없는 파일은 PromoNotFound(2단계 resolve + is_relative_to)."""
    if not _FILE_NAME.match(name or ""):
        raise PromoNotFound("파일을 찾을 수 없습니다.")
    base = exports_dir(folder, module_id).resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError) as e:
        raise PromoNotFound("파일을 찾을 수 없습니다.") from e
    if not target.is_relative_to(base) or target.parent != base or not target.is_file():
        raise PromoNotFound("파일을 찾을 수 없습니다.")
    return target


def covers_formats(inputs: BaseModel, exports: list[PromoExport]) -> bool:
    """이번 출력이 입력의 출력 판형(inputs.formats)마다 PNG·PDF를 모두 냈다."""
    want = set(getattr(inputs, "formats", []) or [])
    done = {(e.format_id, e.format) for e in exports}
    return all((fid, kind) in done for fid in want for kind in ("png", "pdf"))


def format_sha(source_sha: str, overrides: dict[str, str] | None) -> str:
    """판형의 지금 원고 해시 = 원고(대표 현재본 또는 판형 고정 시안) 해시 + 그 판형 문구 덮어쓰기. 덮어쓰기가 없으면
    원고 해시 그대로(옛 출력 기록과 같은 값). 출력 기록 from_sha256·바뀜 판정·판형 카드 배지가 이 값 하나를 쓴다."""
    if not overrides:
        return source_sha
    return _hash_value({"source": source_sha, "overrides": dict(sorted(overrides.items()))})


def record_render(event: Event, folder: Path, module_id: str, *, results: list[PromoFormatResult],
                  exports: list[PromoExport], findings: list[Finding], moves: dict[Path, str]) -> PromoMeta:
    """출력 작업 끝 — 이벤트 루프 쪽에서 취소를 확인한 뒤에만 부른다(4-1 8번). 임시 파일을 exports/로 옮기고
    formats/*.json·meta를 쓴다. 바뀜 근거(field_hashes·artifact_hashes)는 이번 출력이 입력의 출력 판형을 PNG·PDF로
    모두 냈을 때만 지금 값으로 새로 찍는다 — 사실은 출력 때 지금 값으로 채워지므로 그때 출력물이 모두 지금 행사 사실과
    같다. 일부 판형·형식만 낸 출력([미리보기 다시 렌더] 등)은 다른 파일이 옛 사실을 담고 있어 근거를 그대로 둔다
    (docs/changes-design.md 11-8 검토 보완)."""
    import os
    import shutil
    with artifact_lock(event.id, module_id):
        ed = exports_dir(folder, module_id)
        ed.mkdir(parents=True, exist_ok=True)
        for src, name in moves.items():
            dst = ed / name
            try:
                os.replace(src, dst)
            except OSError:
                shutil.copyfile(src, dst)
        fd = formats_dir(folder, module_id)
        fd.mkdir(parents=True, exist_ok=True)
        meta = read_or_new_meta(folder, module_id)
        names = list(meta.format_results)
        for r in results:
            n = result_name(r.format_id, r.font_sha256)
            atomic_write_text(fd / n, r.model_dump_json(indent=1) + "\n")
            # 방금 낸 결과를 목록 끝으로 — 화면은 같은 판형 가운데 마지막을 '최신'으로 읽는다(글꼴 A→B→A로 바뀌면
            # 이름이 이미 있어 순서가 그대로라 옛 글꼴 결과를 보였다, 검토 2026-11-17)
            if n in names:
                names.remove(n)
            names.append(n)
        meta.format_results = names
        meta.promo_exports = [*meta.promo_exports, *exports]
        meta.findings = list(findings)
        meta.checked_sha256 = current_sha(folder, module_id)
        meta.finding_counts = _counts(findings)
        if covers_formats(read_inputs(folder, module_id), exports):
            snap = take_snapshot(event, folder, module_id)
            meta.field_hashes, meta.artifact_hashes = snap.field_hashes, snap.artifact_hashes
        meta.files = sorted(set(meta.files) | {f"{EXPORTS_DIR}/{n}" for n in moves.values()})
        write_meta(folder, meta)
    return meta


def now() -> _dt:
    """시안 시각 — 마이크로초까지(같은 초에 들어온 시안도 순서가 갈리게, has_newer_generation)."""
    return _dt.now(now_kst().tzinfo)
