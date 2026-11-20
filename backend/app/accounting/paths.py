"""행사 폴더 안 회계 파일 위치(docs/stage6-design.md 1-4·2-5·2-7). event.json 스키마는 바꾸지 않는다.

| 무엇 | 위치 | 개인정보 |
|---|---|---|
| 영수증 기록 | outputs/receipts/records.json | 카드 끝 4자리·상호·사업자번호·승인번호만(S10) |
| 영수증·증빙 원본 | receipts/<rc_id>.<ext> (행사 폴더 최상위) | 회계 기록 — 전체 삭제 제외, 사람이 지울 때까지 보존(질문 28) |
| 인식용 파생본 | private/outputs/receipts/recog/<rc_id>.jpg | private/outputs 범위(전체 삭제 대상) |
"""
from __future__ import annotations

from pathlib import Path

OUTPUTS = "outputs"
RECEIPTS_DIR = "receipts"
INPUTS_FILE = "inputs.json"
RECORDS_FILE = "records.json"


def module_dir(folder: Path, module_id: str) -> Path:
    return Path(folder) / OUTPUTS / module_id


def inputs_path(folder: Path, module_id: str) -> Path:
    return module_dir(folder, module_id) / INPUTS_FILE


def receipts_records_path(folder: Path) -> Path:
    return module_dir(folder, "receipts") / RECORDS_FILE


def receipts_dir(folder: Path) -> Path:
    """영수증·증빙 원본(최상위 receipts/ — 1단계부터 만들어 둔 자리, events/store.SUBDIRS)."""
    return Path(folder) / RECEIPTS_DIR


def recog_dir(folder: Path) -> Path:
    return Path(folder) / "private" / OUTPUTS / "receipts" / "recog"

