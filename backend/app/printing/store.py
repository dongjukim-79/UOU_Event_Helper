"""인쇄 산출물 저장(docs/stage3-design.md 3장 공통, 5장).

- 입력: outputs/<모듈>/inputs.json(NameplateInputs·SigninInputs, 이름 없음). 자리배치는 입력이 없다
  (배치는 private/seating.json).
- 생성 기록: outputs/<모듈>/meta.json(PrintMeta = ArtifactMeta + 인쇄 보조 필드, 이름 없음). 모듈 카드·
  '기본정보 바뀜'은 1·2단계 코드가 이 파일을 그대로 읽는다(events/artifacts.py, docs/stale.py).
- 출력 파일: private/outputs/<모듈>/ (이름이 든다). 파일 이름에는 사람 이름을 넣지 않는다.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from app import privacy
from app.contracts import PRINT_INPUTS, ArtifactMeta
from app.events.store import atomic_write_text

META_FILE = "meta.json"
INPUTS_FILE = "inputs.json"
PRINT_MODULES = ("nameplate", "signin_paper", "seating")
# 출력 파일 이름: 한글·영문·숫자·_·-·. 만(경로 구분자 금지)
_NAME = re.compile(r"^[0-9A-Za-z가-힣_\-]+(\.[0-9A-Za-z]{1,5})$")


class PrintNotFound(Exception):
    def __init__(self, message: str = "찾을 수 없습니다.") -> None:
        super().__init__(message)


class PrintMeta(ArtifactMeta):
    """outputs/<모듈>/meta.json. ArtifactMeta 필드는 1·2단계 코드가 읽고, 아래는 인쇄 갈래만 쓴다(이름 없음)."""
    roster_revision: int | None = None        # 마지막 출력이 읽은 명단 revision(3장 공통)
    font_label: str = ""
    font_sha256: str | None = None            # 마지막 출력 글꼴 파일 해시
    squeezed: dict[str, float] = Field(default_factory=dict)   # attendee id → 이름 칸 가로 압축(1 미만만)
    printed_count: int = 0                    # 마지막 전체 출력의 사람 행 수(빈 행 제외)
    head_markdown: str = ""                   # 서명부 머리(행사명·일시·장소 — 이름 없음). 6-3 머리 대조
    last_files: list[str] = Field(default_factory=list)        # 마지막 출력에서 만든 파일
    source_revision: int | None = None        # 자리배치: 출력한 seating.json revision


def check_module(module_id: str) -> str:
    if module_id not in PRINT_MODULES:
        raise PrintNotFound("인쇄 산출물이 아닙니다.")
    return module_id


def artifact_dir(folder: Path, module_id: str) -> Path:
    return Path(folder) / "outputs" / check_module(module_id)


def files_dir(folder: Path, module_id: str) -> Path:
    return privacy.private_outputs_dir(folder, check_module(module_id))


# ---- 입력 -------------------------------------------------------------------------------

def inputs_model(module_id: str) -> type[BaseModel]:
    m = PRINT_INPUTS.get(module_id)
    if m is None:
        raise PrintNotFound("이 산출물에는 입력이 없습니다.")
    return m


def read_inputs(folder: Path, module_id: str) -> BaseModel:
    model = inputs_model(module_id)
    path = artifact_dir(folder, module_id) / INPUTS_FILE
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return model()
    try:
        return model.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise ValueError(f"{module_id} 입력(inputs.json)이 손상됐습니다. 입력을 다시 저장하세요.") from e


def write_inputs(folder: Path, module_id: str, data: BaseModel) -> None:
    atomic_write_text(artifact_dir(folder, module_id) / INPUTS_FILE, data.model_dump_json(indent=2) + "\n")


# ---- meta ------------------------------------------------------------------------------

def read_meta(folder: Path, module_id: str) -> PrintMeta | None:
    path = artifact_dir(folder, module_id) / META_FILE
    try:
        return PrintMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError):
        return None


def write_meta(folder: Path, meta: PrintMeta) -> None:
    atomic_write_text(artifact_dir(folder, meta.module_id) / META_FILE, meta.model_dump_json(indent=2) + "\n")


# ---- 출력 파일 ------------------------------------------------------------------------------

def list_files(folder: Path, module_id: str) -> list[str]:
    d = files_dir(folder, module_id)
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file() and not p.name.startswith(".")
                  and p.suffix.lower() in (".pdf", ".hwpx"))


def resolve_file(folder: Path, module_id: str, name: str) -> Path:
    """private/outputs/<모듈>/ 안 파일만. 경로 탈출·숨은 파일·없는 파일은 PrintNotFound."""
    if not _NAME.match(name or ""):
        raise PrintNotFound("파일을 찾을 수 없습니다")
    base = files_dir(folder, module_id).resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError) as e:
        raise PrintNotFound("파일을 찾을 수 없습니다") from e
    if not target.is_relative_to(base) or target.parent != base or not target.is_file():
        raise PrintNotFound("파일을 찾을 수 없습니다")
    return target


def next_name(folder: Path, module_id: str, stem: str, ext: str) -> str:
    """'명패_2026-12-04' → '명패_2026-12-04_01.pdf', 이미 있으면 _02 …"""
    existing = set(list_files(folder, module_id))
    n = 1
    while f"{stem}_{n:02d}{ext}" in existing:
        n += 1
    return f"{stem}_{n:02d}{ext}"


def now() -> datetime:
    from app.events.store import now_kst
    return now_kst()
