"""바뀜 판정 — 종류·화면 문구·처방을 완성한 바뀜 항목(docs/changes-design.md, decisions.md 5장 '바뀜 표시').

읽기 changes()·카드용 changes_all()·안내 기록 줄용 changes_batches()·쓰기 record_output(). 행사 화면 카드와 모듈 화면은 같은 항목 문구를 그대로
그린다. 처방 단추는 모듈 화면 띠에만 둔다(카드는 items[].text만).

안쪽: 어댑터(글 문서 doc.py, 인쇄 명단 printing.py, 안내 문자 수신자 notice_send.py, 홍보물 promo.py, 참석자 페이지
pages.py)가 판정 조각(Hit)을 내고 _core.finish가 종류당 한 줄·처방 올리기·정렬·문구를 맡는다. 어댑터가 없는 모듈은
빈 Changes. 명단·salt는 한 번의 판정 동안 한 번만 읽는다(_roster.Reads).
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.changes import _core, _roster, notice_send, printing
from app.changes import pages as _pages
from app.changes import promo as _promo
from app.changes import doc as _doc
from app.contracts import Changes
from app.docs import store as ds
from app.events.schema import Event
from app.modules import registry

__all__ = ["Changes", "UnknownModule", "changes", "changes_all", "changes_batches", "record_output"]

log = logging.getLogger(__name__)
NO_CHANGES_MODULES = frozenset({"parking"})   # 주차는 등록 기록으로 따로 본다(제외)
META_FILE = "meta.json"
NOTICE = "notice"


class UnknownModule(LookupError):
    """등록부에 없는 모듈 id."""


def _read_meta(folder: Path, module_id: str) -> ds.DocMeta | None:
    """meta.json(글 문서가 아닌 모듈도). 없거나 깨졌으면 None."""
    path = Path(folder) / "outputs" / module_id / META_FILE
    try:
        return ds.DocMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return None


def _read_print_meta(folder: Path, module_id: str):
    from app.printing import store as pst
    try:
        return pst.read_meta(folder, module_id)
    except Exception:   # noqa: BLE001 — 깨진 meta는 '출력 안 함'으로
        return None


def _adapters(event: Event, folder: Path, module_id: str, part: str, batch: str | None, reads: _roster.Reads):
    """(조각, 처방 능력, 옛 문서인가, 사람 표시)."""
    if module_id == NOTICE and batch is not None:
        hits, people = notice_send.judge(folder, batch, reads)
        return hits, notice_send.CAN, False, people
    if module_id in printing.PRINT_MODULES:
        meta = _read_print_meta(folder, module_id)
        if meta is None:
            return [], printing.CAN, False, {}
        hits, people = printing.judge(event, folder, module_id, meta, reads)
        return hits, printing.CAN, False, people
    if _promo.is_promo(module_id):
        return _promo.judge(event, folder, module_id), _promo.CAN, False, {}
    if _pages.is_page(module_id):          # 참석자 페이지 meta는 DocMeta 모양이 아니다(module_id·created_at 없음)
        return _pages.judge(event, folder, module_id), _pages.CAN, False, {}
    hits, old_doc, people, can = [], False, {}, frozenset()
    if _doc.is_doc(module_id):
        can = _doc.can(module_id)
        meta = _read_meta(folder, module_id)
        if meta is not None and _doc.has_document(folder, module_id, meta):
            hits, old_doc = _doc.judge(event, folder, module_id, part, meta, reads=reads)
    if module_id == NOTICE:
        sent, people = notice_send.judge(folder, None, reads)
        hits = [*hits, *sent]
    return hits, can, old_doc, people


def _judge(event: Event, folder: Path, module_id: str, part: str = ds.MAIN, batch: str | None = None,
           reads: _roster.Reads | None = None) -> Changes:
    if registry.get(module_id) is None:
        raise UnknownModule(module_id)
    if module_id in NO_CHANGES_MODULES:
        return Changes()
    folder = Path(folder)
    try:
        hits, can, old_doc, people = _adapters(event, folder, module_id, part, batch, reads or _roster.Reads(folder))
        return _core.finish(hits, can, old_doc=old_doc, people=people)
    except UnknownModule:
        raise
    except Exception:   # noqa: BLE001 — 데이터 문제로 화면·카드가 깨지지 않게(판정 못 하면 표시 없음)
        log.warning("바뀜 판정 실패(%s/%s) — 표시 없음", module_id, part, exc_info=True)
        return Changes()


def changes(event: Event, folder: Path, module_id: str, *, part: str = ds.MAIN, batch: str | None = None) -> Changes:
    """읽기 전용(salt도 만들지 않음). 데이터 문제로 예외를 던지지 않는다. 미등록 모듈이면 UnknownModule.
    산출물이 없거나 주차 모듈이면 빈 Changes.

    안내(notice): batch(내보낸 CSV 파일 이름)를 주면 그 묶음 수신자 판정만(내보내기 기록 줄), 없으면 안내 문안
    판정 + 묶음 갈래(채널·대상군·골라 보냄·거르개)별 마지막 내보내기 판정. 다른 모듈은 batch를 보지 않는다."""
    return _judge(event, folder, module_id, part, batch)


def changes_all(event: Event, folder: Path, module_ids) -> dict[str, Changes]:
    """행사 화면 카드용. changes()와 같은 값(part main). 명단·salt는 모든 모듈이 한 번 읽은 값을 쓴다."""
    ids = list(dict.fromkeys(module_ids))
    for mid in ids:
        if registry.get(mid) is None:
            raise UnknownModule(mid)
    reads = _roster.Reads(Path(folder))
    return {mid: _judge(event, folder, mid, reads=reads) for mid in ids}


def changes_batches(event: Event, folder: Path, batches) -> dict[str, Changes]:
    """안내 화면 내보내기 기록 줄용. 묶음(내보낸 CSV 파일 이름)마다 changes(notice, batch=…)와 같은 값.
    명단·salt·내보내기 기록은 모든 묶음이 한 번 읽은 값을 쓴다."""
    reads = _roster.Reads(Path(folder))
    return {b: _judge(event, folder, NOTICE, batch=b, reads=reads) for b in dict.fromkeys(batches)}


def record_output(event: Event, folder: Path, module_id: str, printed, *, at: datetime, partial: bool = False,
                  batch: str | None = None) -> str:
    """방금 실제로 출력·내보낸 사람의 사람별 값을 적고 그 사람들의 명단 해시를 돌려준다(ExportRecord.from_sha256용).
    printed: attendee id 또는 Attendee(출력이 읽은 명단 사본의 값 — 출력 도중 명단이 바뀌어도 뽑은 값이 남는다).

    파일 commit 뒤, 호출자가 쥔 artifact_lock 안에서 write_meta 앞에 부른다(스스로 잠그지 않음).
    partial=False면 기록을 교체, True(일부 다시 뽑기)면 사람별로 합친다. salt가 없으면 만든다.
    안내(notice)는 batch(내보낸 CSV 파일 이름)마다 따로 적는다(batch 없으면 ValueError).
    roster_fields가 없고 안내도 아닌 모듈, 명단에 없는 id → ValueError.
    """
    if registry.get(module_id) is None:
        raise UnknownModule(module_id)
    from app.changes import _record
    return _record.record(Path(folder), module_id, list(printed), at=at, partial=partial,
                          batch=batch if module_id == NOTICE else None)
