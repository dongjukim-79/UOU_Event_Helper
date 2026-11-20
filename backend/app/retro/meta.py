"""결과보고가 읽는 회고 메타 요약 — RetroArtifactSummary(docs/stage7-design.md 2-1·3-2-8·3-2-9).

app.artifacts_meta.read_artifact_meta(folder, "retro")가 늦게 불러 쓴다.

- **확정한 회고만**(state == '확정'). 메모 상태면 빈 요약(해시 None) — 메모를 고칠 때마다 결과보고에 '바뀜'이 뜨지 않게.
- 넘기는 것: '다음에 바꿀 점' 가운데 [결과보고에 넣기]가 켜진 것(기본 켬) → next_items [{id, area, text}],
  '잘된 점'·'아쉬운 점' 가운데 켠 것 → good_for_report·bad_for_report [{id, text}].
- 넘기지 않는 것: 아쉬운 점 상세(원인 추정·조치), 장소·업체 메모, 붙여 넣은 의견, 사실 카드(일정 지연 목록), 근거 id,
  받지 않은 AI 제안. 항목 글은 저장 검사(S6)를 지나 이름이 없다.
- 파일이 깨졌으면 빈 요약 + 원래 바이트 해시(바뀜은 알 수 있게).
"""
from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from app.artifacts_meta import broken_digest, read_bytes, with_digest
from app.contracts import RetroArtifactSummary, RetroRecord
from app.retro.store import record_path


def summary_of(rec: RetroRecord) -> RetroArtifactSummary:
    if rec.state != "확정":
        return RetroArtifactSummary()
    return with_digest(RetroArtifactSummary(
        finalized_at=rec.finalized_at,
        next_items=[{"id": i.id, "area": i.area, "text": i.text} for i in rec.items
                    if i.section == "next" and i.for_report],
        good_for_report=[{"id": i.id, "text": i.text} for i in rec.items if i.section == "good" and i.for_report],
        bad_for_report=[{"id": i.id, "text": i.text} for i in rec.items if i.section == "bad" and i.for_report],
    ))


def artifact_summary(folder: Path) -> RetroArtifactSummary:
    raw = read_bytes(record_path(Path(folder)))
    if raw is None:
        return RetroArtifactSummary()
    try:
        rec = RetroRecord.model_validate_json(raw)
    except (ValueError, ValidationError):
        return broken_digest(RetroArtifactSummary(), raw)
    return summary_of(rec)
