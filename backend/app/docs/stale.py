"""바뀜(stale) 판정 확장(docs/stage2-design.md 2-7).

| 표시 | 판정 |
|---|---|
| 기본정보 바뀜 | field_hashes (1단계 그대로) |
| 문서별 입력 바뀜 | field_hashes['@inputs'], '@inputs:<모듈>'(reads_inputs) |
| 앞선 산출물 바뀜 | artifact_hashes: reads_artifacts 모듈의 현재본 해시 |
| 양식 묶음 바뀜 | 채택 생성본의 bundle_sha256 ≠ 지금 행사 양식 묶음 해시 |
| 내보낸 파일 오래됨 | exports[].from_sha256 ≠ sha(현재본) — 본문(main)은 편집본이 있으면 편집본 해시, 붙임은 늘 초안 해시 |
| 고정 블록 오래됨 | block_hashes ≠ 지금 원천 값 해시 |

표시만 하고 자동으로 다시 만들지 않는다(결정 7).

화면에 그리는 바뀜 항목(종류·문구·처방)은 app.changes가 완성한다(docs/changes-design.md). 이 판정은 글 문서·인쇄
기본정보 어댑터가 쓴다(홍보물·참석자 페이지는 app.changes.promo·pages가 근거를 직접 비교한다).

묶음 해시와 고정 블록 원천 해시 함수는 app.changes.doc의 모듈 변수(BUNDLE_HASHER·BLOCK_HASHERS)다
(pipeline.hooks가 넣는다). 판정 함수에 인자로 넘겨도 된다. 둘 다 없으면 그 판정은 건너뛴다.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from app.changes.labels import export_label  # noqa: F401 — 옛 이름 호환
from app.contracts import ArtifactMeta, ExportRecord, Finding
from app.docs import store as ds
from app.events.artifacts import FIELD_LABELS, hash_fields
from app.events.schema import Event
from app.modules import registry

# (행사, 행사 폴더) → 장소 사용 신청 기한(주말·공휴일을 당긴 값). 통합(H)이 등록하면 설정의 추가 공휴일까지
# 반영한다. 없으면 행사 양식 묶음의 장소 규칙(ds.BUNDLE_OPTIONS)과 내장 공휴일로 계산한다.
VenueDeadline = Callable[[Event, Path], "date | None"]
VENUE_DEADLINE: VenueDeadline | None = None
# 장소 기한 주의를 싣는 문서. 장소 신청은 장소 확보(venue) 문서의 일이고, 협조 공문은 장소와 무관한
# 기관 협조라 넣지 않는다(2-7). 화면(DocPage)은 이 값을 단일 원본으로 따르고 따로 거르지 않는다.
VENUE_NOTICE_MODULES = frozenset({"venue"})

# ROLE_PARTS: 내보내기 역할 → 그 파일을 만든 원고 part(7단계: 1장 요약은 summary.md에서 낸다)
ROLE_PARTS = {"approval_body": "approval_body", "summary": "summary"}


@dataclass
class StaleInfo:
    fields: list[str] = field(default_factory=list)          # 바뀐 event 필드 경로
    field_labels: list[str] = field(default_factory=list)    # 화면 이름("일시" …)
    inputs: list[str] = field(default_factory=list)          # 입력이 바뀐 모듈 id(자기 자신 포함)
    artifacts: list[str] = field(default_factory=list)       # 바뀐 앞선 산출물 모듈 id
    bundle_changed: bool = False
    exports: list[ExportRecord] = field(default_factory=list)   # 원고보다 오래된 내보내기
    blocks: list[str] = field(default_factory=list)          # 원천이 바뀐 고정 블록 표식
    roster: str | None = None                                 # 3단계: '명단 바뀜(…)' 문구(글 문서는 app.changes.doc.roster_label)

    @property
    def export_stale(self) -> bool:
        return bool(self.exports)


def _field_stale(event: Event, meta: ArtifactMeta) -> list[str]:
    m = registry.get(meta.module_id)
    paths = ds.tracked_paths(m) if m else [p for p in meta.field_hashes if not p.startswith("@")]
    current = hash_fields(event, paths)
    # 만들 때 기록이 없는 경로는 비교할 근거가 없어 건너뛴다(1단계 그대로)
    return [p for p in paths if p in meta.field_hashes and meta.field_hashes[p] != current[p]]


def _inputs_hash_now(folder: Path, mod: str) -> str | None:
    """그 모듈 inputs.json의 지금 해시. 글 문서 입력(DOC_INPUTS) 또는 홍보물 입력(PROMO_INPUTS)만, 아니면 None."""
    if registry.get(mod) is None:
        return None
    if ds.inputs_model(mod) is not None:
        return ds.inputs_hash(folder, mod)
    from app.promo import store as promo_store   # promo.store가 docs.store를 쓰므로 늦게 부른다
    if promo_store.is_promo(mod):
        return promo_store.inputs_hash(folder, mod)
    return None


def _inputs_stale(folder: Path, meta: ArtifactMeta) -> list[str]:
    out: list[str] = []
    for key, old in meta.field_hashes.items():
        if key == ds.INPUTS_KEY:
            mod = meta.module_id
        elif key.startswith(ds.INPUTS_OF):
            mod = key[len(ds.INPUTS_OF):]
        else:
            continue
        now = _inputs_hash_now(folder, mod)
        if now is not None and now != old:
            out.append(mod)
    return out


def _artifacts_stale(folder: Path, meta: ArtifactMeta) -> list[str]:
    """만들 때 적어 둔 앞선 산출물 현재본 해시와 지금 해시를 비교한다. 4단계: 글 문서뿐 아니라 홍보물 저장소
    모듈(포스터 current.html)도 센다(docs/stage4-design.md 1-3 ④)."""
    out: list[str] = []
    for mod, old in meta.artifact_hashes.items():
        if not ds.has_current(mod):
            continue
        if (ds.artifact_sha(folder, mod) or "") != old:
            out.append(mod)
    return out


def edited_sha(folder: Path, module_id: str) -> str | None:
    """화면 편집기 편집본(edited.hwpx) 해시. 없거나 읽지 못하면 None(docs/hwpx-edit-design.md)."""
    from app.docs import hwpx_edit   # hwpx_edit가 docs.store를 쓰므로 늦게 부른다
    try:
        fn = getattr(hwpx_edit, "edited_sha", None)
        if fn is not None:
            return fn(folder, module_id)
        st = hwpx_edit.read_state(folder, module_id)
        return st.sha256 if st is not None else None
    except Exception:   # 편집본 쪽 오류로 바뀜 판정이 깨지지 않게(초안 기준으로 본다)
        return None


def export_source_sha(folder: Path, module_id: str, role: str, edited: str | None,
                      rec: ExportRecord | None = None) -> str | None:
    """내보내기 기록(role)을 비교할 지금 원천 해시. 내보내기 기록 쪽(pipeline/export.py _export_sync)과 같은 규칙:

    - 본문(main): 편집본이 있으면 편집본 해시(편집본을 그대로 복사·그린 파일), 없으면 초안(document.md) 해시
    - 붙임(attachment): 늘 초안 해시(붙임 1은 초안 MD에서 만든다)
    - approval_body·summary: 그 part 원고 해시(그대로)
    - 예외: 편집본에서 전자결재 본문을 찾지 못해 초안 평문으로 대신 만든 본문 txt(경고
      EDITED_PLAIN_FALLBACK이 붙은 기록)는 초안에서 만들었으므로 초안 해시와 견준다

    DocNotFound는 부르는 쪽이 받는다.
    """
    part = ROLE_PARTS.get(role, ds.MAIN)
    cur = ds.current_sha(folder, module_id, part)
    if part == ds.MAIN and role == "main" and edited is not None and not draft_plain_fallback(rec):
        return edited
    return cur


def draft_plain_fallback(rec: ExportRecord | None) -> bool:
    """편집본이 있었는데 초안 평문으로 대신 만든 본문 txt 기록인가(내보내기 때 붙인 경고로 안다)."""
    if rec is None or rec.format != "txt" or rec.role != "main":
        return False
    from app.exporter.service import EDITED_PLAIN_FALLBACK   # 내보내기 모듈을 늦게 부른다
    return EDITED_PLAIN_FALLBACK in rec.warnings


def _exports_stale(folder: Path, meta: ArtifactMeta) -> list[ExportRecord]:
    out: list[ExportRecord] = []
    edited = edited_sha(folder, meta.module_id) if meta.exports else None
    for e in meta.exports:
        try:
            cur = export_source_sha(folder, meta.module_id, e.role, edited, e)
        except ds.DocNotFound:
            continue
        if cur != e.from_sha256:
            out.append(e)
    return out


def _roster_stale(folder: Path, meta: ArtifactMeta) -> str | None:
    """글 문서 meta.field_hashes['@roster']가 있을 때만 명단 바뀜 문구(docs/stage3-design.md 2-6). 오류로 화면이
    깨지지 않게. 인쇄 명단은 출력 대상 기준으로 app.changes.printing이 따로 판정한다(옛 인쇄 meta의 전원 해시는
    보지 않는다)."""
    if "@roster" not in meta.field_hashes:
        return None
    reg = registry.get(meta.module_id)
    if reg is None or reg.doc_kind is None:
        return None
    if meta.module_id == "report":
        # 7단계(2-3): 개인정보 삭제로 명단이 지워진 것은 바뀜이 아니다(비개인 출석 집계가 남아 숫자는 그대로)
        try:
            from app.report.facts import _purged
            if _purged(folder):
                return None
        except Exception:
            pass
    try:
        from app.changes.doc import roster_label
        return roster_label(folder, meta)
    except Exception:
        return "명단 바뀜"


def compute(event: Event, folder: Path, meta: ArtifactMeta | None, *,
            bundle_hasher: Callable[[str], str | None] | None = None,
            block_hasher: Callable[[Event, Path], dict[str, str]] | None = None, part: str = ds.MAIN) -> StaleInfo:
    """meta 기준 바뀜 판정. meta가 없으면 빈 결과.

    7단계(P-10): part가 main 밖 AI part(결과보고 요약)면 그 part의 판정 근거·블록 해시(ds.part_view)로 본다.
    """
    info = StaleInfo()
    if meta is None:
        return info
    folder = Path(folder)
    orig = meta if isinstance(meta, ds.DocMeta) else ds.DocMeta.model_validate(meta.model_dump())
    if ds.has_own_meta(meta.module_id, part):
        meta = ds.part_view(orig, part)
    info.fields = _field_stale(event, meta)
    info.field_labels = list(dict.fromkeys(FIELD_LABELS.get(p, p) for p in info.fields))
    info.roster = _roster_stale(folder, meta)
    # 4단계(docs/stage4-design.md 1-3 ①): '@inputs'·앞선 산출물은 모든 모듈에서 본다. 근거는 meta에 적힌 키뿐이라
    # 옛 meta(키 없음)·명단·인쇄 모듈은 결과가 그대로다. 조기 반환은 글 문서 전용 계산(내보내기·묶음·고정 블록)만 막는다
    info.inputs = _inputs_stale(folder, meta)
    info.artifacts = _artifacts_stale(folder, meta)
    reg = registry.get(meta.module_id)
    if reg is None or reg.doc_kind is None:
        return info
    info.exports = _exports_stale(folder, meta)

    from app.changes import doc as hooks   # 훅 자리(app.changes.doc이 이 모듈을 쓰므로 늦게 부른다)
    hasher = bundle_hasher or hooks.BUNDLE_HASHER
    rec = ds.adopted_generation(orig, part if ds.has_own_meta(orig.module_id, part) else ds.MAIN)
    if hasher is not None and rec is not None and rec.bundle_sha256:
        try:
            cur = hasher(event.template_bundle)
        except Exception:   # 묶음 쪽 오류로 문서 화면이 깨지지 않게
            cur = None
        info.bundle_changed = cur is not None and cur != rec.bundle_sha256

    bh = block_hasher or hooks.BLOCK_HASHERS.get(meta.module_id)
    if bh is not None and meta.block_hashes:
        try:
            now = bh(event, folder)
        except Exception:
            now = {}
        info.blocks = [k for k, old in meta.block_hashes.items() if k in now and now[k] != old]
    return info


def _default_venue_deadline(event: Event, folder: Path) -> date | None:
    from app.blocks.venue_rules import venue_rule
    from app.contracts import VenueInputs

    raw = ds.read_inputs(folder, "venue", strict=False)
    vin = raw if isinstance(raw, VenueInputs) else VenueInputs()
    opts = ds._bundle_options(event)
    extra = list(opts.venue_rules_extra) if opts is not None else []
    return venue_rule(event, vin, extra).deadline


def venue_deadline_notice(event: Event, folder: Path, module_id: str, today: date | None,
                          deadline_fn: VenueDeadline | None = None) -> Finding | None:
    """장소 확보 문서 화면의 기한 주의(DocView.venue_deadline_notice). 오늘 날짜 기준이라 저장하지 않는다.

    신청 기한이 지났거나 3일 안이면 '주의' Finding(kind '장소 기한'), 아니면 None. 행사가 이미 끝났거나
    기한을 계산하지 못하면 None(화면이 깨지지 않게).
    """
    if module_id not in VENUE_NOTICE_MODULES or today is None:
        return None
    if event.start_date < today:
        return None
    try:
        deadline = (deadline_fn or VENUE_DEADLINE or _default_venue_deadline)(event, Path(folder))
    except Exception:   # 규칙·입력 오류로 문서 화면이 깨지지 않게
        return None
    if deadline is None:
        return None
    from app.checks.quality import venue_deadline_findings

    found = venue_deadline_findings(deadline, today)
    return found[0] if found else None


def finding_counts(findings: list[Finding]) -> dict[str, int]:
    """수준별 개수. 오류·주의는 늘 키가 있고, '정보'(4단계)는 있을 때만 센다."""
    out = {"오류": 0, "주의": 0}
    for f in findings:
        out[f.level] = out.get(f.level, 0) + 1
    return out


# 다시 검사한 결과의 메모리 캐시 — (행사 폴더, 모듈, part, 원고 해시, 검사 입력 지문, 검사기) → 결과.
# 읽기는 meta에 쓰지 않는다. 그래서 검사 규칙 판을 올리거나 기본정보가 바뀐 뒤 문서를 다시 저장하기 전까지
# 화면·행사 카드(doc_flags, 카드마다 부름)를 열 때마다 전체 검사가 되풀이됐다. 같은 원고·같은 지문이면
# 결과가 같으므로 여기 둔다(프로세스를 다시 띄우면 한 번만 다시 검사한다). 오래된 것부터 버린다.
_RECHECK_MAX = 512
_recheck_cache: OrderedDict[tuple, list[Finding]] = OrderedDict()
_recheck_lock = threading.Lock()


def current_findings(event: Event, folder: Path, module_id: str, meta: ds.DocMeta | None, disk: ds.DiskDoc,
                     part: str = ds.MAIN, checker: ds.Checker | None = None) -> list[Finding]:
    """지금 원고의 대조 결과.

    저장된 결과는 (1) 지금 원고를 검사한 것이고(checked_sha256 = 디스크 해시) (2) 검사 입력 — 행사 기본정보,
    문서별 입력, 근거 날짜, 검사 규칙 판 — 도 그때와 같을 때(check_fingerprint)만 그대로 쓴다. 아니면(앱 밖에서
    고침, 기본정보·입력이 바뀜, 판을 올림, 지문이 없는 옛 meta) 다시 검사한다. 다시 검사한 결과는 meta에 저장하지
    않고 메모리 캐시(_recheck_cache)에만 둔다 — 같은 원고·지문·검사기면 다음 열람에서 다시 검사하지 않는다.
    """
    if disk.sha256 is None:
        return []
    found, checked, fp = ds.stored_check(meta, part)
    now_fp = ds.check_fingerprint(event, folder, module_id)
    if checked is not None and checked == disk.sha256 and fp is not None and fp == now_fp:
        return found
    fn = checker or ds.default_checker
    key = (str(Path(folder).resolve()), module_id, part, disk.sha256, now_fp, fn)
    with _recheck_lock:
        hit = _recheck_cache.get(key)
        if hit is not None:
            _recheck_cache.move_to_end(key)
            return list(hit)
    found = ds.run_check(event, folder, module_id, part, disk.text, fn)
    with _recheck_lock:
        _recheck_cache[key] = list(found)
        while len(_recheck_cache) > _RECHECK_MAX:
            _recheck_cache.popitem(last=False)
    return found


def doc_flags(event: Event, folder: Path, meta: ArtifactMeta) -> dict:
    """ArtifactView(모듈 카드)의 바뀜 밖 필드 — 사용자 수정·새 생성본·오류·주의 수. artifacts.list_artifacts가 부른다.
    바뀜은 app.changes.changes_all이 따로 낸다."""
    reg = registry.get(meta.module_id)
    if reg is None or reg.doc_kind is None:
        from app.promo import store as promo_store
        if promo_store.is_promo(meta.module_id):
            # 홍보물은 PromoMeta(디스크)에서 오류·주의 수·사용자 수정을 읽는다. 카드에 넘어온 meta는 DocMeta라
            # PromoMeta 필드가 없다
            try:
                return dict(promo_store.card_flags(folder, meta.module_id))
            except Exception:   # 홍보물 쪽 오류로 행사 화면 카드가 사라지지 않게
                pass
        return {}
    dm = meta if isinstance(meta, ds.DocMeta) else ds.DocMeta.model_validate(meta.model_dump())
    try:
        disk = ds.read_part(folder, meta.module_id)
    except ValueError:
        disk = ds.DiskDoc(text="", sha256=None)
    # 편집본이 있으면 검사는 편집본을 다시 읽은 글로 한다 — 문서 화면(docs.api.build_view)과 같은 판정(결정 42).
    # 사용자 수정·새 생성본 표시는 지금처럼 초안(disk) 기준이다
    check_meta: ds.DocMeta | None = dm
    check_disk = disk
    try:
        from app.docs import hwpx_edit   # hwpx_edit가 docs.store를 쓰므로 늦게 부른다
        ed = hwpx_edit.edited_view(folder, meta.module_id)
        if ed is not None:
            check_meta, check_disk = None, ds.DiskDoc(ed.markdown, ds.sha256_text(ed.markdown))
    except Exception:   # 편집본 쪽 오류로 카드가 사라지지 않게(초안으로 센다)
        check_meta, check_disk = dm, disk
    try:
        counts = (finding_counts(current_findings(event, folder, meta.module_id, check_meta, check_disk))
                  if disk.sha256 else {})
    except Exception:   # 검사 오류로 행사 화면 카드가 사라지지 않게
        counts = {}
    return {"user_edited": ds.user_edited(dm, disk.sha256),
            "has_newer_generation": ds.has_newer_generation(dm, disk.sha256),
            "finding_counts": counts}
