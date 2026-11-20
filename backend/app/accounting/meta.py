"""회계·서명부 산출물 메타 요약 읽개(docs/stage6-design.md 1-4·2-6·7-1).

7단계(docs/stage7-design.md 1-3·2-1, 질문 16): **디스패처 read_artifact_meta는 중립 자리 app/artifacts_meta.py로
옮겼다.** 이 파일은 모듈별 읽개(signin·receipts)를 두고, 디스패처 이름(read_artifact_meta·summary_sha·
summary_digest·ArtifactSummary)은 옛 경로 호환으로 다시 내보낸다.

| 모듈 | 요약 | 담지 않는 것 |
|---|---|---|
| signin_paper | SigninArtifactSummary | 이름·서명(스캔본은 파일 경로만) |
| esign | EsignArtifactSummary(attendee.esign.artifact_summary) | 서명 이미지·성명·소속 |
| receipts | ReceiptsArtifactSummary | 상호·카드 끝자리·승인번호·사업자번호 |

summary_sha256은 그 요약(summary_sha256 칸 제외)의 해시이고, 산출물이 하나도 없으면 None이다.
파일이 깨졌으면 요약 칸은 0으로 두고 해시는 원래 바이트의 해시로 둔다(바뀜은 여전히 알 수 있게, 화면은 뜨게).
"""
from __future__ import annotations

from pathlib import Path

from app.accounting import paths
from app.artifacts_meta import ArtifactSummary, read_artifact_meta, summary_digest, summary_sha
from app.artifacts_meta import broken_digest as _broken
from app.artifacts_meta import read_bytes as _read
from app.artifacts_meta import with_digest as _with_digest
from app.contracts import PRINT_INPUTS, ReceiptRecordsFile, ReceiptsArtifactSummary, SigninArtifactSummary


# ---- 모듈별 요약 ------------------------------------------------------------------------

def signin_summary(folder: Path) -> SigninArtifactSummary:
    """3단계 서명부의 증빙 표시(outputs/signin_paper/inputs.json evidence). 스캔본은 실제로 있는 파일 경로만."""
    from app.privacy import retained_dir
    from app.privacy.state import retain_until
    folder = Path(folder)
    raw = _read(paths.inputs_path(folder, "signin_paper"))
    if raw is None:
        return SigninArtifactSummary()
    try:
        inputs = PRINT_INPUTS["signin_paper"].model_validate_json(raw)
    except ValueError:
        return _broken(SigninArtifactSummary(), raw)
    ev = getattr(inputs, "evidence", None)
    if ev is None:
        return _with_digest(SigninArtifactSummary())
    base = retained_dir(folder)
    files: list[str] = []
    for rel in ev.scan_files:
        try:
            p = (base / rel).resolve()
        except (OSError, ValueError):
            continue
        if p.is_relative_to(base.resolve()) and p.is_file():
            files.append(p.relative_to(folder.resolve()).as_posix())
    return _with_digest(SigninArtifactSummary(
        funding=ev.funding, evidence=True, scan_count=len(files), paper_only=ev.paper_only, files=sorted(files),
        completed_on=ev.completed_on, retain_until=retain_until(ev.completed_on)))


def esign_summary(folder: Path) -> EsignArtifactSummary:
    from app.attendee import esign
    return esign.artifact_summary(folder)


def receipts_summary(folder: Path) -> ReceiptsArtifactSummary:
    raw = _read(paths.receipts_records_path(folder))
    if raw is None:
        return ReceiptsArtifactSummary()
    try:
        recs = ReceiptRecordsFile.model_validate_json(raw).records
    except ValueError:
        return _broken(ReceiptsArtifactSummary(), raw)
    by_kind: dict[str, int] = {}
    confirmed = 0
    total = 0
    for r in recs:
        if r.status == "excluded":
            continue
        by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
        if r.status == "confirmed":
            confirmed += 1
            total += (r.confirmed.total if r.confirmed and r.confirmed.total else 0)
    return _with_digest(ReceiptsArtifactSummary(count=sum(by_kind.values()), confirmed=confirmed,
                                                by_kind=dict(sorted(by_kind.items())), confirmed_total=total))


__all__ = ["ArtifactSummary", "read_artifact_meta", "summary_digest", "summary_sha"]
