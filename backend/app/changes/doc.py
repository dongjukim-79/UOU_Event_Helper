"""글 문서 어댑터 — 계획서·협조 공문·장소 확보·시나리오·보도자료·예산표, 결과보고(part별), 안내 문안
(docs/changes-design.md 2·3장). 처방 지식(표 다시 채우기로 무엇이 꺼지나)의 단일 원본은 refillable이다.

판정 근거 자체(필드·입력·산출물·묶음·블록·내보내기 해시 비교)는 아직 app.docs.stale.compute가 한다(인쇄 기본정보도
같은 판정을 쓴다. 홍보물은 changes/promo.py가 근거를 직접 비교한다). 이 어댑터는 그 결과를 칸마다 처방이 붙은 조각(Hit)으로 바꾼다.

명단 바뀜(시나리오 내빈·결과보고 출석): 글 문서에는 사람별 출력 기록이 없어 생성 때 적은 모듈 해시('@roster',
시나리오는 연결된 내빈만 — _roster.doc_people)를 지금 명단과 비교한다(roster_label). 개수는 내지 않는다.

훅: 양식 묶음 hasher·고정 블록 hasher는 이 모듈 변수다(pipeline.hooks.install이 넣는다, 시험은 conftest가 비운다).
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.changes._core import Hit
from app.changes._roster import BROKEN, Reads, doc_people
from app.changes.labels import block_label, export_label, module_name
from app.docs import store as ds
from app.events.artifacts import FIELD_LABELS, hash_fields
from app.events.schema import Event
from app.modules import registry
from app.pipeline import ext

# 양식 묶음 id → 지금 묶음 해시(BundleView.sha256). 없는 묶음이면 None
BundleHasher = Callable[[str], "str | None"]
BUNDLE_HASHER: BundleHasher | None = None

# 모듈 id → (행사, 행사 폴더) → {고정 블록 표식: 지금 원천 값 해시}
BlockHasher = Callable[[Event, Path], dict[str, str]]
BLOCK_HASHERS: dict[str, BlockHasher] = {}

ARTIFACT_KEY = "@artifact:"   # refillable 결과에서 앞선 산출물 키 머리(필드 경로와 겹치지 않게)
ROSTER_KEY = "@roster"

# 모듈별 처방 능력. 안내 문안에는 표 다시 채우기가 없다(결정 — decisions.md 5장 '바뀜 표시')
_DOC_CAN = frozenset({"regenerate", "refill", "reexport"})
CAN: dict[str, frozenset[str]] = {"notice": frozenset({"regenerate"})}


def can(module_id: str) -> frozenset[str]:
    return CAN.get(module_id, _DOC_CAN)


def is_doc(module_id: str) -> bool:
    m = registry.get(module_id)
    return m is not None and m.doc_kind is not None


def judge_part(module_id: str, part: str) -> str:
    """판정·처방을 볼 part. 코드 part(계획서 기안 본문 등)는 main의 판정 근거를 쓰므로 main으로 본다."""
    return part if part == ds.MAIN or ds.has_own_meta(module_id, part) else ds.MAIN


# ---- 처방 지식의 단일 원본 -----------------------------------------------------------------

_UNSET = object()


def _safe_inputs(folder: Path, module_id: str) -> dict:
    try:
        return ds.inputs_dict(folder, module_id)
    except Exception:   # noqa: BLE001 — 깨진 입력은 판정을 끄지 않는다(빈 값으로 잼)
        return {}


def refillable(event: Event, folder: Path, meta: ds.DocMeta | None, module_id: str, part: str = ds.MAIN, *,
               inputs_data: dict[str, dict] | None = None, facts=_UNSET, roster=_UNSET) -> dict[str, str]:
    """표 다시 채우기로 끌 수 있는 근거 키 → 지금 해시. settings 없이 계산하고 파일을 만들지 않는다.

    키: 필드 경로, '@inputs'·'@inputs:<모듈>', '@artifact:<모듈>'(앞선 산출물), '@roster'.
    prose 기록이 없는 옛 meta, 표 다시 채우기가 없는 모듈(안내 문안), 코드 part만 다시 짓는 part는 빈 dict.
    inputs_data·facts·roster: 표 다시 채우기가 이미 읽어 둔 값(그 값으로 블록을 만들었으므로 같은 값으로 잰다).
    주지 않으면 디스크에서 읽는다.
    """
    if "refill" not in can(module_id) or judge_part(module_id, part) != part:
        return {}
    view = ds.part_view(meta, part) if meta is not None else None
    if view is None or not view.prose_hashes:
        return {}
    folder = Path(folder)
    out: dict[str, str] = {}

    # 기본정보: 바뀌었지만 AI 서술 부분은 그대로인 필드
    paths = [p for p in view.field_hashes if not p.startswith("@")]
    now = hash_fields(event, paths)
    prose = ds.prose_hashes(event, module_id, paths)
    out.update({p: now[p] for p in paths
                if now[p] != view.field_hashes[p] and p in view.prose_hashes and prose[p] == view.prose_hashes[p]})

    # 문서별 입력: 바뀐 곳이 코드가 넣는 블록·기안 본문에만 나오는 입력
    if inputs_data is None:
        m = registry.get(module_id)
        mods = [module_id, *(m.reads_inputs if m else [])]
        inputs_data = {o: _safe_inputs(folder, o) for o in mods if ds.inputs_model(o) is not None}
    for key, cur in ds.inputs_prose_hashes(folder, module_id, inputs_data).items():
        old = view.field_hashes.get(key)
        if old is None or key not in view.prose_hashes or cur != view.prose_hashes[key]:
            continue
        mod = module_id if key == ds.INPUTS_KEY else key[len(ds.INPUTS_OF):]
        h = ds.inputs_hash(folder, mod, inputs_data.get(mod))
        if h != old:
            out[key] = h

    out.update(_refillable_artifacts(event, folder, view, module_id, part, facts, roster))
    return out


def _refillable_artifacts(event: Event, folder: Path, view: ds.DocMeta, module_id: str, part: str,
                          facts, roster) -> dict[str, str]:
    """'산출물 바뀜 해소'(7단계): 산출물 값 중 AI 지침에 간 부분('@fact:*')이 생성 때와 같으면 끈다."""
    if not any(k.startswith("@fact:") for k in view.prose_hashes):
        return {}
    keys = ext.lookup(ext.ARTIFACT_FACT_KEYS, module_id) or {}
    if not keys:
        return {}
    changed: dict[str, str] = {}
    for mod, old in view.artifact_hashes.items():
        if mod in keys and ds.has_current(mod):
            cur = ds.artifact_sha(folder, mod) or ""
            if cur != old:
                changed[ARTIFACT_KEY + mod] = cur
    old_roster = view.field_hashes.get(ROSTER_KEY)
    if old_roster is not None and ROSTER_KEY in keys:
        cur = _roster_hash_now(folder, module_id, roster)
        if cur is not None and cur != old_roster:
            changed[ROSTER_KEY] = cur
    if not changed:
        return {}
    fn = ext.lookup(ext.FACT_PROSE, module_id)
    if facts is _UNSET:
        facts_fn = ext.lookup(ext.FACTS, module_id)
        try:
            facts = facts_fn(event, folder, ds.read_inputs(folder, module_id, strict=False)) if facts_fn else None
        except Exception:   # noqa: BLE001 — 사실 묶음을 못 만들면 끌 수 없다(남긴다)
            facts = None
    now_prose = dict(fn(facts, part)) if fn is not None and facts is not None else {}

    def same(src: str) -> bool:
        want = keys.get(src)
        fks = [want] if isinstance(want, str) else list(want or [])
        return bool(fks) and all(fk in view.prose_hashes and now_prose.get(fk) == view.prose_hashes[fk]
                                 for fk in fks)

    return {k: v for k, v in changed.items()
            if same(k[len(ARTIFACT_KEY):] if k.startswith(ARTIFACT_KEY) else k)}


def _roster_hash_now(folder: Path, module_id: str, roster=_UNSET) -> str | None:
    """지금 명단의 '@roster' 값(app.roster.hashing.module_hashes와 같은 식). salt를 만들지 않는다 — 없으면 None."""
    from app.roster import hashing
    from app.roster import store as rs

    fields = hashing.fields_for(module_id)
    salt = rs.read_salt(folder)
    if not fields or salt is None:
        return None
    if roster is _UNSET:
        try:
            roster = rs.read_optional(folder)
        except Exception:   # noqa: BLE001 — 깨진 명단은 끌 수 없다
            return None
    if roster is None:
        return None
    return hashing.roster_hash(salt, doc_people(module_id, roster), fields)


def roster_label(folder: Path, meta) -> str | None:
    """글 문서 meta의 '@roster'와 지금 명단을 비교한 문구. 바뀌지 않았거나 판정할 근거가 없으면 None.

    파일을 만들지 않는다. 명단이 깨졌거나 없거나 salt가 없으면 '명단 바뀜'. 시나리오는 소개 순서가 바뀌면
    '명단 바뀜(소개 순서)'(이름만 바뀐 것과 처방이 다르다 — stage3-design 2-7).
    """
    from app.roster import hashing
    from app.roster import store as rs

    old = meta.field_hashes.get(ROSTER_KEY)
    fields = hashing.fields_for(meta.module_id)
    if old is None or not fields:
        return None
    try:
        roster = rs.read_optional(folder)
    except rs.RosterInvalid:
        return "명단 바뀜"
    salt = rs.read_salt(folder)
    if roster is None or salt is None:
        return "명단 바뀜"
    people = doc_people(meta.module_id, roster)
    if hashing.roster_hash(salt, people, fields) == old:
        return None
    old_order = meta.field_hashes.get(hashing.ORDER_KEY)
    if old_order is not None:
        order_fields = [f for f in hashing.ORDER_FIELDS if f in fields]
        if hashing.roster_hash(salt, people, order_fields) != old_order:
            return "명단 바뀜(소개 순서)"
    return "명단 바뀜"


# ---- 판정 → 조각 ---------------------------------------------------------------------



def has_document(folder: Path, module_id: str, meta: ds.DocMeta) -> bool:
    """원고 파일도 내보내기도 없음 = 버린 재작성본만 보관된 상태 → 아직 만든 문서가 아니다."""
    if meta.files or meta.exports:
        return True
    base = Path(folder) / "outputs" / module_id
    return any((base / name).is_file() for name in ds.PART_FILES.values())


def judge(event: Event, folder: Path, module_id: str, part: str, meta: ds.DocMeta | None, *,
          reads: Reads | None = None):
    """(조각, 옛 문서인가)."""
    from app.docs import stale as doc_stale   # stale이 이 모듈의 hasher를 늦게 읽으므로 여기서 부른다

    info = doc_stale.compute(event, folder, meta, part=part)
    if meta is None:
        return [], False
    folder = Path(folder)
    jp = judge_part(module_id, part)
    view = ds.part_view(meta, jp)
    need_keys = jp == part and bool(info.fields or info.inputs or info.artifacts or info.roster)
    # 코드 part 화면의 표 다시 채우기는 그 part만 다시 지어 main 근거를 하나도 끄지 않는다 → 전부 다시 만들기
    keys = refillable(event, folder, meta, module_id, jp) if need_keys else {}
    old_doc = view is not None and bool(view.field_hashes) and not view.prose_hashes

    hits: list[Hit] = []
    by_label: dict[str, str] = {}
    for p in info.fields:
        label = FIELD_LABELS.get(p, p)
        r = "refill" if p in keys else "regenerate"
        if by_label.get(label) != "regenerate":     # 같은 이름('장소' = venue·venue.name)은 무거운 처방으로
            by_label[label] = r
    hits += [Hit("기본정보", label, r) for label, r in by_label.items()]   # type: ignore[arg-type]
    for m in info.inputs:
        own = m == module_id
        r = "refill" if ds.inputs_key(module_id, m) in keys else "regenerate"
        hits.append(Hit("문서별 입력", "이 문서" if own else module_name(m), r,
                        "문서별 입력" if own else f"{module_name(m)} 입력"))
    for m in info.artifacts:
        hits.append(Hit("앞선 산출물", module_name(m), "refill" if ARTIFACT_KEY + m in keys else "regenerate"))
    if info.roster:
        if (reads or Reads(folder)).roster() is BROKEN:
            hits.append(Hit("명단", "명단 바뀜(명단을 읽을 수 없음)", None, "명단"))
        else:
            hits.append(Hit("명단", info.roster, "refill" if ROSTER_KEY in keys else "regenerate", "명단"))
    if info.bundle_changed:
        hits.append(Hit("양식 묶음", "양식 묶음", "regenerate"))
    block_remedy = "refill" if jp == part else "regenerate"
    hits += [Hit("고정 블록", block_label(b), block_remedy) for b in info.blocks]   # type: ignore[arg-type]
    hits += [Hit("내보낸 파일", n, "reexport", "내보낸 파일")
             for n in dict.fromkeys(export_label(e) for e in info.exports)]
    return hits, old_doc
