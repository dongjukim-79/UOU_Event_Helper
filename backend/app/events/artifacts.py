"""산출물 메타(meta.json)와 '기본정보 바뀜' 판정.

만들 때 모듈이 선언한 requires·uses 필드 값의 해시를 기록해 두고, 지금 값과 비교한다.
자동 재생성은 하지 않는다(decisions.md 7번).
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.contracts import ArtifactMeta, ArtifactView
from app.events.schema import Event, get_field
from app.events.store import atomic_write_text
from app.modules import registry

META_FILE = "meta.json"

FIELD_LABELS: dict[str, str] = {
    "title": "행사명",
    "kind": "행사 종류",
    "purpose": "목적",
    "summary": "개요",
    "starts_at": "일시",
    "ends_at": "종료 시각",
    "venue": "장소",
    "venue.name": "장소",
    "venue.kind": "장소 종류",
    "venue.map_url": "약도",
    "audience": "참석 대상",
    "audience.description": "참석 대상",
    "audience.capacity": "인원",
    "audience.external": "대외 행사 여부",
    "organizer": "주관",
    "organizer.department": "주관 부서",
    "organizer.co_hosts": "공동 주관",
    "program": "프로그램",
    "budget": "예산",
    "budget.source": "재원",
    "budget.items": "예산 항목",
    "template_bundle": "양식 묶음",
    "notes": "메모",
}


def _jsonable(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _hash_value(value) -> str:
    text = json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def hash_fields(event: Event, paths) -> dict[str, str]:
    return {p: _hash_value(get_field(event, p)) for p in paths}


def write_meta(folder: Path, meta: ArtifactMeta) -> None:
    """folder는 행사 폴더. outputs/<모듈 id>/meta.json에 쓴다."""
    path = Path(folder) / "outputs" / meta.module_id / META_FILE
    atomic_write_text(path, meta.model_dump_json(indent=2) + "\n")


def _tracked_paths(module_id: str, meta: ArtifactMeta) -> list[str]:
    m = registry.get(module_id)
    if m is None:
        return list(meta.field_hashes)
    return list(dict.fromkeys([*m.requires, *m.uses]))


def list_artifacts(event: Event, folder: Path) -> list[ArtifactView]:
    """모듈 카드용 산출물 목록. 바뀜 항목은 app.changes.changes_all(문서 화면과 같은 항목), 사용자 수정·새 생성본·
    오류·주의 개수는 app.docs.stale.doc_flags가 채운다."""
    # 글 문서 저장소·바뀜 판정이 이 모듈을 쓰므로 순환을 피해 여기서 불러온다
    from app import changes as ch
    from app.docs.stale import doc_flags
    from app.docs.store import PART_FILES, DocMeta

    from app.changes import pages as ch_pages

    out_dir = Path(folder) / "outputs"
    if not out_dir.is_dir():
        return []
    metas: list[DocMeta] = []
    for sub in sorted(out_dir.iterdir()):
        meta_path = sub / META_FILE
        if not sub.is_dir() or not meta_path.is_file():
            continue
        if ch_pages.is_page(sub.name):
            # 참석자 페이지 meta(RecruitMeta)는 module_id·created_at이 없다 — 올린 적 있으면 카드 항목으로(올린 시각)
            pm = ch_pages.published(Path(folder), sub.name)
            if pm is not None and pm.published_at is not None:
                metas.append(DocMeta(module_id=sub.name, created_at=pm.published_at, files=[], field_hashes={}))
            continue
        try:
            # DocMeta는 ArtifactMeta + 글 문서 저장소의 보조 필드(모두 기본값) — 옛 meta도 읽힌다
            meta = DocMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError):
            continue
        m = registry.get(meta.module_id)
        # 글 문서인데 원고 파일도 내보내기도 없음 = 버린 재작성본만 보관된 상태 → 아직 만든 문서가 아니다
        if m is not None and m.doc_kind is not None and not meta.files and not meta.exports \
                and not any((sub / name).is_file() for name in PART_FILES.values()):
            continue
        metas.append(meta)
    judged = ch.changes_all(event, Path(folder), [mt.module_id for mt in metas if registry.get(mt.module_id)])
    views: list[ArtifactView] = []
    for meta in metas:
        m = registry.get(meta.module_id)
        views.append(ArtifactView(
            module_id=meta.module_id,
            module_name=m.name if m else meta.module_id,
            created_at=meta.created_at,
            files=meta.files,
            changes=judged.get(meta.module_id) or ch.Changes(),
            **doc_flags(event, Path(folder), meta),
        ))
    # timestamp()는 시간대가 없는 값도 비교할 수 있게 한다
    views.sort(key=lambda v: v.created_at.timestamp(), reverse=True)
    return views
