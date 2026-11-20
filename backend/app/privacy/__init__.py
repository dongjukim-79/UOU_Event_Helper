"""3단계 개인정보 공용 — 행사 폴더 안 개인정보 경로와 잠금 키(docs/stage3-design.md 2-2).

경로 함수는 파일을 만들거나 읽지 않는다(경로 계산만). 명단·인쇄·주차·안내·삭제 갈래가 같은 자리를 쓰게
이 한 곳에서 정한다. 형태 정규식은 app.privacy.patterns.

    <행사 폴더>/
      private/names.json                  (2단계, docs.store.names_path)
      private/roster/roster.json          RosterFile
      private/roster/salt                 명단 해시용 행사별 비밀값
      private/outputs/<모듈>/             이름이 든 출력물
      private/outputs/<모듈>/roster_snapshot.json   RosterSnapshot
      private/seating.json                SeatingPlan
      private/parking/{targets.json, registered.json, runs.jsonl}
      private/retained/                   보존(지출 증빙 서명 스캔본)
      private/retained/esign/<page_id>/   보존(5단계 증빙용 전자서명부 PDF·기록표·서명 PNG zip)
      private/roster/waitlist.json        5단계 모집 대기자(WaitlistFile, 명단 삭제 범위)
      private/esign/{records.json, sig_<rid>.png}   5단계 전자서명 기록·서명 이미지
      private/survey/responses.json       5단계 만족도 응답 원본(주관식 포함)
      private/retro/pasted.json           7단계 회고에 붙여 넣은 의견 원문(AI로 보내지 않음, private/retro 삭제 범위)
      photos/                             7단계 결과보고 현장 사진 — 서버가 메타데이터를 걷은 '작성 사본'(private/ 밖).
                                          삭제 범위 'photos'(전체 삭제에 들지 않음, 결재 완료 확인 여부로 기본값)
      outputs/attendance_counts.json      7단계 비개인 출석 집계(수만 — 삭제 대상 아님, app.roster.counts)
      log/privacy.json                    PrivacyState
      log/deletions.jsonl                 DeletionRecord 줄
"""
from __future__ import annotations

from pathlib import Path

PRIVATE_DIR = "private"
LOG_DIR = "log"

# 가짜 모듈 id 잠금 키 — docs.store.artifact_lock(event_id, 키)에 넘긴다(2-2 잠금).
ROSTER_LOCK = "@roster"
SEATING_LOCK = "@seating"
PARKING_LOCK = "@parking"
PRIVACY_LOCK = "@privacy"

# ArtifactMeta.field_hashes에 명단 해시를 적는 키(2-6). 2단계 '@inputs'와 같은 자리.
ROSTER_HASH_KEY = "@roster"

# 행사와 무관한 작업(주차 세션)을 작업 관리자에 낼 때 쓰는 고정 가짜 행사 id(7-1, 7-4).
GLOBAL_EVENT_ID = "@global"


def _module_part(module_id: str) -> str:
    """경로 조각으로 쓸 모듈 id. 등록부에 있는 id만 받는다(경로 탈출 방지)."""
    from app.modules.registry import get   # 등록부 import 순환을 피해 늦게 부른다
    if get(module_id) is None:
        raise ValueError(f"등록되지 않은 모듈입니다: {module_id!r}")
    return module_id


def private_dir(folder: Path) -> Path:
    return Path(folder) / PRIVATE_DIR


def log_dir(folder: Path) -> Path:
    return Path(folder) / LOG_DIR


def roster_dir(folder: Path) -> Path:
    return private_dir(folder) / "roster"


def roster_path(folder: Path) -> Path:
    return roster_dir(folder) / "roster.json"


def roster_salt_path(folder: Path) -> Path:
    return roster_dir(folder) / "salt"


def private_outputs_dir(folder: Path, module_id: str) -> Path:
    return private_dir(folder) / "outputs" / _module_part(module_id)


def roster_snapshot_path(folder: Path, module_id: str) -> Path:
    return private_outputs_dir(folder, module_id) / "roster_snapshot.json"


def seating_path(folder: Path) -> Path:
    return private_dir(folder) / "seating.json"


def parking_dir(folder: Path) -> Path:
    return private_dir(folder) / "parking"


def parking_targets_path(folder: Path) -> Path:
    return parking_dir(folder) / "targets.json"


def parking_registered_path(folder: Path) -> Path:
    return parking_dir(folder) / "registered.json"


def parking_runs_path(folder: Path) -> Path:
    return parking_dir(folder) / "runs.jsonl"


def retained_dir(folder: Path) -> Path:
    return private_dir(folder) / "retained"


# ---- 5단계 참석자 페이지(docs/stage5-design.md 2-5) ----------------------------------------

def waitlist_path(folder: Path) -> Path:
    return roster_dir(folder) / "waitlist.json"


def esign_dir(folder: Path) -> Path:
    return private_dir(folder) / "esign"


def esign_records_path(folder: Path) -> Path:
    return esign_dir(folder) / "records.json"


def esign_sig_path(folder: Path, rid: str) -> Path:
    """서명 PNG 경로. rid는 R19 형식만 받고, 결과가 private/esign/ 안인지 resolve로 확인한다."""
    from app.contracts import RID_RE
    if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
        raise ValueError("접수 번호 형식이 아닙니다")
    base = esign_dir(folder)
    target = base / f"sig_{rid}.png"
    if not target.resolve().is_relative_to(base.resolve()):
        raise ValueError("서명 파일 경로가 개인정보 폴더 밖입니다")
    return target


def survey_dir(folder: Path) -> Path:
    return private_dir(folder) / "survey"


# ---- 7단계 (docs/stage7-design.md 2-7·3-2-9) ----
PHOTOS_DIR = "photos"


def photos_dir(folder: Path) -> Path:
    """결과보고 현장 사진 작성 사본(행사 폴더 최상위 — 기록물 원본은 사용자 PC·결재 첨부에 있다, 2-7)."""
    return Path(folder) / PHOTOS_DIR


def retro_private_dir(folder: Path) -> Path:
    """회고에 붙여 넣은 의견 원문(private/retro/pasted.json). 확정 때 지우기 기본, 결정 37 삭제 흐름."""
    return private_dir(folder) / "retro"


def survey_responses_path(folder: Path) -> Path:
    return survey_dir(folder) / "responses.json"


def retained_esign_dir(folder: Path, page_id: str) -> Path:
    from app.contracts import PAGE_ID_RE
    if not isinstance(page_id, str) or not PAGE_ID_RE.fullmatch(page_id):
        raise ValueError("페이지 id 형식이 아닙니다")
    return retained_dir(folder) / "esign" / page_id


def privacy_state_path(folder: Path) -> Path:
    return log_dir(folder) / "privacy.json"


def deletions_path(folder: Path) -> Path:
    return log_dir(folder) / "deletions.jsonl"
