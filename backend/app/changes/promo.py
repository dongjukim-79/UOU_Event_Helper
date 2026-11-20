"""홍보물 어댑터 — 포스터·현수막·배너·안내 표시판·진행 슬라이드(docs/changes-design.md 11장).

근거(PromoMeta.field_hashes·'@inputs'·artifact_hashes·promo_exports)를 app.docs.stale.compute를 거치지 않고 직접 비교한다.
처방은 모두 [다시 출력](reprint) — 네 화면의 출력 작업이 지금 값으로 파일을 새로 뽑고 근거를 새로 찍는다
(store.record_render·banner.commit_renders·signage·slides commit). 포스터 '시안 만들기'는 대표를 바꾸지 않아 항목을
끄지 못하므로 처방이 아니다(11-2).

- 기본정보: 출력에 찍히는 필드(store.tracked_paths — 포스터 summary·식순 끔이면 program, 표시판 시간 줄 없으면 program 뺌)
- 문서별 입력: '@inputs'(출력 칸만 보는 해시, 옛 방식 해시도 받아 줌 — store.inputs_hashes), '@inputs:poster'(현수막)
- 앞선 산출물: READS(출력이 실제로 읽는 것 — 포스터의 계획서는 뺀다)
- 내보낸 파일: 포스터는 출력 판형마다 마지막 PNG·PDF의 원고 해시 ≠ 그 판형 지금 원고(판형 고정 시안이면 그 시안),
  현수막은 품목별 banner.stale_items(품목 번호 = 품목표 순번)

훅: SETTINGS(설정 읽기 — 현수막 'text' 판정용)는 pipeline.hooks.install이 넣는다. 없으면 현수막은 'source'만 본다.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.changes._core import Hit
from app.changes.labels import module_name
from app.contracts import PROMO_FORMATS, PROMO_MODULES, Settings
from app.docs import store as ds
from app.events.artifacts import FIELD_LABELS, hash_fields
from app.events.schema import Event

CAN = frozenset({"reprint"})
SETTINGS: Callable[[], Settings] | None = None

# 출력이 실제로 읽는 앞선 산출물. 포스터의 registry 선언 plan은 작업 대기용이라 출력이 읽지 않는다(11-3 ③)
READS: dict[str, tuple[str, ...]] = {"poster": (), "banner": ("poster",), "signage": ("poster",),
                                     "slides": ("poster", "scenario")}


def is_promo(module_id: str) -> bool:
    return module_id in PROMO_MODULES


def _settings() -> Settings | None:
    if SETTINGS is None:
        return None
    try:
        return SETTINGS()
    except Exception:   # noqa: BLE001 — 설정을 못 읽으면 그 판정만 건너뛴다
        return None


def _fields(event: Event, module_id: str, meta, inputs) -> list[Hit]:
    from app.promo import store as ps
    paths = ps.tracked_paths(module_id, inputs)
    now = hash_fields(event, paths)
    changed = [p for p in paths if p in meta.field_hashes and meta.field_hashes[p] != now[p]]
    return [Hit("기본정보", label, "reprint") for label in dict.fromkeys(FIELD_LABELS.get(p, p) for p in changed)]


def _inputs(folder: Path, module_id: str, meta) -> list[Hit]:
    from app.promo import store as ps
    hits: list[Hit] = []
    for key, old in meta.field_hashes.items():
        if key == ds.INPUTS_KEY:
            mod = module_id
        elif key.startswith(ds.INPUTS_OF):
            mod = key[len(ds.INPUTS_OF):]
        else:
            continue
        if not ps.is_promo(mod):
            continue
        if old not in ps.inputs_hashes(folder, mod):
            hits.append(Hit("문서별 입력", "이 문서" if mod == module_id else module_name(mod), "reprint"))
    return hits


def _artifacts(folder: Path, module_id: str, meta) -> list[Hit]:
    hits: list[Hit] = []
    for mod, old in meta.artifact_hashes.items():
        if mod not in READS.get(module_id, ()) or not ds.has_current(mod):
            continue
        if (ds.artifact_sha(folder, mod) or "") != old:
            hits.append(Hit("앞선 산출물", module_name(mod), "reprint"))
    return hits


def format_source_sha(folder: Path, meta, format_id: str) -> str | None:
    """포스터 판형의 지금 원고 해시 — 판형 고정 시안이 있으면 그 시안, 없으면 대표 현재본에 그 판형 문구 덮어쓰기를
    더한 값(store.format_sha, convert.plan_formats와 같은 규칙). 판형 카드 배지도 이 값(PromoView.format_sources)을 쓴다."""
    from app.promo import store as ps
    vid = meta.format_variants.get(format_id)
    if vid:
        rec = next((v for v in meta.variants if v.id == vid), None)
        sha = rec.sha256 if rec is not None else None
    else:
        sha = ps.current_sha(folder, "poster")
    return None if sha is None else ps.format_sha(sha, meta.overrides.get(format_id))


def format_sources(folder: Path, module_id: str, inputs) -> dict[str, str]:
    """포스터 화면 응답용: 출력 판형·출력한 판형마다 지금 원고 해시. 포스터가 아니거나 대표가 없으면 빈 dict."""
    from app.promo import store as ps
    if module_id != "poster":
        return {}
    meta = ps.read_meta(folder, module_id)
    if meta is None or meta.chosen_variant is None:
        return {}
    fids = dict.fromkeys([*(getattr(inputs, "formats", []) or []), *(e.format_id for e in meta.promo_exports if e.format_id)])
    out = {}
    for fid in fids:
        sha = format_source_sha(folder, meta, fid)
        if sha is not None:
            out[fid] = sha
    return out


def stale_poster_formats(folder: Path, meta, inputs) -> list[str]:
    """출력한 판형 가운데 마지막 PNG·PDF가 그 판형 지금 원고보다 오래된 판형 id(입력의 출력 판형 순)."""
    out: list[str] = []
    for fid in dict.fromkeys(getattr(inputs, "formats", []) or []):
        last: dict[str, str] = {}
        for e in meta.promo_exports:
            if e.format_id == fid and e.format in ("png", "pdf"):
                last[e.format] = e.from_sha256
        if not last:
            continue                        # 출력하지 않은 판형은 파일이 없다
        want = format_source_sha(folder, meta, fid)
        if want is None or any(sha != want for sha in last.values()):
            out.append(fid)
    return out


def _format_label(fid: str) -> str:
    f = PROMO_FORMATS.get(fid)
    return f.label if f is not None else fid


def _exports(event: Event, folder: Path, module_id: str, meta, inputs) -> list[Hit]:
    if module_id == "poster":
        return [Hit("내보낸 파일", _format_label(fid), "reprint") for fid in stale_poster_formats(folder, meta, inputs)]
    if module_id == "banner":
        from app.promo import banner as bn
        stale = bn.stale_items(folder, inputs, meta, event=event, settings=_settings())
        return [Hit("내보낸 파일", f"{n}번 품목", "reprint")
                for n, it in enumerate(inputs.items, 1) if it.id in stale]
    return []


def _has_draft_items(inputs) -> bool:
    from app.promo import banner as bn
    return any(bn.is_draft_kind(it.kind) for it in inputs.items)


def judge(event: Event, folder: Path, module_id: str) -> list[Hit]:
    from app.promo import store as ps
    folder = Path(folder)
    meta = ps.read_meta(folder, module_id)
    if meta is None or (module_id == "poster" and meta.chosen_variant is None):
        return []
    inputs = ps.read_inputs(folder, module_id)
    if module_id == "banner" and not _has_draft_items(inputs):
        return []       # 시안 품목이 없으면 다시 낼 시안 파일이 없다 — [다시 출력]이 막히니 항목도 없다(11-8 검토 보완)
    return [*_fields(event, module_id, meta, inputs), *_inputs(folder, module_id, meta),
            *_artifacts(folder, module_id, meta), *_exports(event, folder, module_id, meta, inputs)]
