"""산출물 메타 요약 디스패처 — 중립 자리(docs/stage7-design.md 1-3·2-1, 질문 16 · 6단계 docs/stage6-design.md 1-4·2-6).

다른 모듈이 reads_artifacts로 registry.META_ONLY_ARTIFACTS 모듈을 읽을 때는 **이 함수의 결과만** 쓴다.
AI 입력도 이 요약만 쓴다(결정 14·decisions.md 4장).

6단계에는 디스패처가 `app/accounting/meta.py`에 있었다. 7단계에서 만족도(5단계)·회고(7단계) 읽개가 더해져
이름이 '회계'인 자리가 맞지 않으므로 여기로 옮겼다. `accounting.meta`는 옛 경로 호환으로 같은 이름을 다시 내보내고,
회계·서명부 읽개(모듈별 요약 함수)는 그대로 거기에 둔다.

| 모듈 | 요약 | 읽개 |
|---|---|---|
| signin_paper | SigninArtifactSummary | accounting.meta.signin_summary |
| esign | EsignArtifactSummary | attendee.esign.artifact_summary |
| receipts | ReceiptsArtifactSummary | accounting.meta.receipts_summary |
| survey | SurveyArtifactSummary | attendee.survey.artifact_summary (해시에서 warnings 제외) |
| retro | RetroArtifactSummary | app.retro.meta.artifact_summary (회고 갈래가 만든다. 없으면 빈 요약) |

summary_sha256은 그 요약(summary_sha256 칸과 요약별 '해시 밖' 칸 제외)의 해시이고, 산출물이 하나도 없으면 None이다.
docs/store.artifact_sha가 이 값을 artifact_hashes(바뀜 판정)에 넣는다.
파일이 깨졌으면 요약 칸은 비워 두고 해시는 원래 바이트의 해시로 둔다(바뀜은 여전히 알 수 있게, 화면은 뜨게).

이 파일은 위층(app.accounting·app.attendee·app.retro)을 맨 위에서 부르지 않는다 — 읽개는 처음 쓸 때 늦게 불러
순환을 피한다(accounting.meta·attendee.survey가 이 파일의 summary_digest를 부른다).
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.contracts import (
    EsignArtifactSummary, ReceiptsArtifactSummary,
    RetroArtifactSummary, SigninArtifactSummary, SurveyArtifactSummary,
)

ArtifactSummary = (SigninArtifactSummary | EsignArtifactSummary | ReceiptsArtifactSummary
                   | SurveyArtifactSummary | RetroArtifactSummary)

# 요약 모델별 '해시 밖' 칸 — 값이 바뀌어도 바뀜(artifact_hashes)으로 보지 않는다.
# SurveyArtifactSummary.warnings: 5단계 경고 승계(응답 > 출석·응답 적음)는 화면 띠일 뿐 산출물 내용이 아니다(6-1)
HASH_EXCLUDE: dict[type[BaseModel], frozenset[str]] = {
    SurveyArtifactSummary: frozenset({"warnings"}),
}

Reader = Callable[[Path], Any]


def summary_digest(summary: BaseModel, exclude: Iterable[str] = ()) -> str:
    """요약의 해시(summary_sha256 칸과 그 모델의 HASH_EXCLUDE·exclude 칸 제외, 키 정렬 JSON). 같은 요약이면 같은 값."""
    skip = {"summary_sha256", *HASH_EXCLUDE.get(type(summary), ()), *exclude}
    data = summary.model_dump(mode="json", exclude=skip)
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def with_digest(summary: BaseModel) -> Any:
    """summary_sha256을 채워 돌려준다."""
    summary.summary_sha256 = summary_digest(summary)  # type: ignore[attr-defined]
    return summary


def broken_digest(summary: BaseModel, raw: bytes) -> Any:
    """깨진 파일: 요약 칸은 그대로(빈 값) 두고 해시는 원래 바이트로 — 바뀜은 알 수 있게."""
    summary.summary_sha256 = hashlib.sha256(b"broken:" + raw).hexdigest()  # type: ignore[attr-defined]
    return summary


def read_bytes(path: Path) -> bytes | None:
    """없으면 None, 읽기 실패면 b''(깨진 파일로 다룬다)."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return b""


# ---- 읽개 ------------------------------------------------------------------------------

def _retro_summary(folder: Path) -> RetroArtifactSummary:
    """회고 갈래의 app.retro.meta.artifact_summary(folder). 아직 없으면 빈 요약(해시 None)."""
    try:
        from app.retro.meta import artifact_summary
    except ModuleNotFoundError as e:
        if (e.name or "").startswith("app.retro"):
            return RetroArtifactSummary()
        raise
    return artifact_summary(folder)


def _builtin_readers() -> dict[str, Reader]:
    from app.accounting import meta as acc
    from app.attendee import esign, survey
    return {
        "signin_paper": acc.signin_summary,
        "esign": esign.artifact_summary,
        "receipts": acc.receipts_summary,
        "survey": survey.artifact_summary,
        "retro": _retro_summary,
    }


def readers() -> dict[str, Reader]:
    """모듈 id → 읽개(늦게 부른다)."""
    return _builtin_readers()


def read_artifact_meta(folder: Path, module_id: str) -> ArtifactSummary:
    """reads_artifacts로 읽는 메타 전용 산출물의 요약. META_ONLY_ARTIFACTS 밖 모듈이면 ValueError."""
    from app.modules.registry import META_ONLY_ARTIFACTS
    table = readers()
    if module_id not in META_ONLY_ARTIFACTS or module_id not in table:
        raise ValueError(f"메타 요약으로 읽는 모듈이 아닙니다: {module_id}")
    return table[module_id](Path(folder))


def summary_sha(folder: Path, module_id: str) -> str | None:
    """artifact_hashes에 넣는 값. 산출물이 없으면 None."""
    return read_artifact_meta(folder, module_id).summary_sha256


__all__ = [
    "ArtifactSummary", "HASH_EXCLUDE", "broken_digest", "read_artifact_meta", "read_bytes", "readers",
    "summary_digest", "summary_sha", "with_digest",
]
