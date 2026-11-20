"""인쇄 작업 한 건(docs/stage3-design.md 3장 공통, 5장).

동기 함수다(Playwright·kordoc). 작업 관리자는 `asyncio.to_thread(run_print, …)`로 부른다.

1. 시작할 때 명단을 한 번 읽어 그 사본으로만 출력한다(한 출력 안에서 섞이지 않게). 그 revision을 meta에 남긴다.
2. 글꼴을 고른다(fonts.resolve). 명패는 처음 출력한 글꼴 해시를 inputs.font_sha256에 고정하고, 다르면 '글꼴 다름'.
3. private/outputs/<모듈>/.tmp-<uuid>/ 에 모두 찍은 뒤 다 되면 최종 이름으로 옮긴다(중간 실패면 옛 파일 그대로).
4. 출력 기록: 파일을 옮긴 뒤 같은 잠금 안에서 app.changes.record_output(사람별 출력 값 — 명패 [다시 뽑기]는
   합치고 전체 출력은 교체), 그다음 outputs/<모듈>/meta.json(PrintMeta, 이름 없음). 내보내기 기록의 from_sha256은
   record_output이 돌려준 '이번에 뽑은 사람' 해시다(전원 '@roster' 해시는 적지 않는다).
"""
from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app import changes as ch
from app.changes import _record as ch_record
from app.changes import printing as ch_printing
from app.contracts import (
    Attendee, ExportRecord, NameplateInputs, PrintRequest, PrintResult, Settings, SigninInputs,
)
from app.docs.store import artifact_lock
from app.events.artifacts import hash_fields
from app.events.schema import Event
from app.exporter.pdf import BrowserInfo
from app.modules import registry
from app.printing import nameplate as np_mod
from app.printing import rosterdata, signin
from app.printing import store as pst
from app.printing.fit import CALL as FIT_CALL
from app.printing.fit import FIT_JS
from app.printing.fonts import FontChoice, FontNotFound, resolve
from app.printing.html_pdf import PrintError, PrintJob, render_many


@dataclass
class PrintOutcome:
    module_id: str
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fit: list[dict] = field(default_factory=list)
    roster_revision: int = 0
    font_label: str = ""


def _font(settings: Settings) -> FontChoice:
    try:
        return resolve(settings)
    except FontNotFound as e:
        raise PrintError(str(e)) from e


def _meta_base(event: Event, folder: Path, module_id: str, old: pst.PrintMeta | None, at: datetime
               ) -> pst.PrintMeta:
    m = registry.get(module_id)
    paths = list(dict.fromkeys([*m.requires, *m.uses])) if m else []
    meta = pst.PrintMeta(module_id=module_id, created_at=old.created_at if old else at, files=[],
                         field_hashes=hash_fields(event, paths))
    if old is not None:
        meta.exports = list(old.exports)
        meta.squeezed = dict(old.squeezed)
        meta.printed_count = old.printed_count
        meta.head_markdown = old.head_markdown
        meta.source_revision = old.source_revision
    return meta


def _record(name: str, fmt: str, roster_hash: str, at: datetime, warnings: list[str] | None = None) -> ExportRecord:
    # from_sha256 자리에는 이번에 뽑은 사람의 명단 해시(record_output, HMAC)를 둔다 — 원고가 없는 산출물
    return ExportRecord(format=fmt, file=name, from_sha256=roster_hash, bundle_id="", at=at,
                        warnings=list(warnings or []))


class _Work:
    """임시 폴더에 찍고 마지막에 옮긴다."""

    def __init__(self, folder: Path, module_id: str) -> None:
        self.final = pst.files_dir(folder, module_id)
        self.final.mkdir(parents=True, exist_ok=True)
        self.tmp = self.final / f".tmp-{uuid.uuid4().hex}"
        self.tmp.mkdir()
        self.names: list[str] = []

    def path(self, name: str) -> Path:
        self.names.append(name)
        return self.tmp / name

    def commit(self) -> None:
        for n in self.names:
            src = self.tmp / n
            if src.is_file():
                os.replace(src, self.final / n)

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


def run_print(event: Event, folder: Path, module_id: str, req: PrintRequest, settings: Settings, *,
              browser: BrowserInfo | None = None, kordoc=None, at: datetime | None = None) -> PrintOutcome:
    pst.check_module(module_id)
    at = at or pst.now()
    folder = Path(folder)
    roster = rosterdata.load_roster(folder)          # 1. 한 번 읽은 사본
    font = _font(settings)
    work = _Work(folder, module_id)
    try:
        if module_id == "nameplate":
            out = _nameplate(event, folder, req, roster, font, work, at, browser)
        elif module_id == "signin_paper":
            out = _signin(event, folder, req, roster, font, work, at, browser, kordoc, settings)
        else:
            out = _seating(event, folder, req, roster, font, work, at, browser)
    finally:
        work.close()
    out.roster_revision = roster.revision
    out.font_label = font.label
    return out


# ---- 명패 -----------------------------------------------------------------------------------

def _nameplate(event, folder, req, roster, font, work, at, browser) -> PrintOutcome:
    inputs: NameplateInputs = pst.read_inputs(folder, "nameplate")
    targets = ch_printing.targets(folder, "nameplate", roster, inputs=inputs)
    if req.only_ids is not None:
        by_id = {a.id: a for a in roster.attendees}
        unknown = [i for i in req.only_ids if i not in by_id]
        if unknown or not req.only_ids:
            raise ValueError("다시 뽑을 사람이 명단에 없습니다. 명단을 다시 불러오세요.")
        index = {a.id: i for i, a in enumerate(roster.attendees)}
        people = sorted((by_id[i] for i in dict.fromkeys(req.only_ids)), key=np_mod.order_key(index))
        blanks = req.blanks or 0
    else:
        people = targets
        blanks = inputs.blanks if req.blanks is None else req.blanks
    if not people and not blanks:
        raise PrintError("명패 대상이 0명입니다. 명단의 구분(내빈·발표자)이나 명패 여부를 확인하세요.")
    np_mod.geometry(inputs)          # 사용자 치수 오류를 먼저

    partial = req.only_ids is not None              # [다시 뽑기]는 그 사람만 합치고 전체 출력은 기록을 바꾼다
    printed = list(people)                          # 출력이 읽은 사본의 값을 적는다
    # 대조표는 이번 출력 뒤 기록으로 그린다(쓰지 않고 미리 만든 값 — 실제 기록은 파일을 옮긴 뒤 record_output)
    snap = ch_record.preview(folder, "nameplate", printed, at=at, partial=partial)
    changed_ids = {i for i, m in ch_printing.compare_snapshot(folder, "nameplate", snap, targets).items()
                   if "바뀜" in m}

    date = event.start_date.isoformat()
    if req.only_ids is not None:
        stem = f"명패_재출력_{people[0].id}" if len(people) == 1 else f"명패_재출력_{len(people)}명"
    else:
        stem = f"명패_{date}"
    main_name = pst.next_name(folder, "nameplate", stem, ".pdf")
    check_name = "명패_대조표.pdf"
    jobs = [
        PrintJob(html=np_mod.build_html(event, people, inputs, font, blanks=blanks), out_pdf=work.path(main_name),
                 title=f"{event.title} 명패", evaluate=FIT_CALL),
        PrintJob(html=np_mod.checklist_html(event, targets, inputs, font, snap, changed_ids, at=at),
                 out_pdf=work.path(check_name), title=f"{event.title} 명패 대조표"),
    ]
    results = render_many(jobs, browser=browser)
    fit = results[0].fit
    squeeze = {}
    for f in fit:
        aid, _, slot = str(f.get("id", "")).rpartition(":")
        if slot == "name" and float(f.get("scale_x", 1)) < 1:
            squeeze[aid] = float(f["scale_x"])

    with artifact_lock(event.id, "nameplate"):
        work.commit()
        roster_hash = ch.record_output(event, folder, "nameplate", printed, at=at, partial=partial)
        inputs_now: NameplateInputs = pst.read_inputs(folder, "nameplate")
        if not inputs_now.font_sha256:
            inputs_now.font_sha256 = font.sha256          # 처음 출력한 글꼴을 고정(3-1 '글꼴')
            pst.write_inputs(folder, "nameplate", inputs_now)
        old = pst.read_meta(folder, "nameplate")
        meta = _meta_base(event, folder, "nameplate", old, at)
        if req.only_ids is not None and old is not None:
            meta.field_hashes = dict(old.field_hashes)    # 다시 뽑지 않은 명패에는 옛 기본정보가 남아 있다
        for a in people:
            meta.squeezed.pop(a.id, None)
        meta.squeezed.update(squeeze)
        if req.only_ids is None:
            meta.printed_count = len(people)
        meta.roster_revision = roster.revision
        meta.font_label, meta.font_sha256 = font.label, font.sha256
        meta.exports = (meta.exports + [_record(main_name, "pdf", roster_hash, at)])[-50:]
        meta.last_files = [main_name, check_name]
        meta.files = pst.list_files(folder, "nameplate")
        pst.write_meta(folder, meta)
    warnings = []
    if inputs.font_sha256 and inputs.font_sha256 != font.sha256:
        warnings.append("처음 출력한 글꼴과 다른 글꼴 파일로 출력했습니다(글꼴 다름).")
    return PrintOutcome("nameplate", files=[main_name, check_name], warnings=warnings, fit=fit)


# ---- 서명부 ---------------------------------------------------------------------------------

def _signin(event, folder, req, roster, font, work, at, browser, kordoc, settings) -> PrintOutcome:
    if req.only_ids is not None:
        raise ValueError("서명부는 한 장 다시 뽑기를 하지 않습니다. 전체를 다시 출력하세요.")
    inputs: SigninInputs = pst.read_inputs(folder, "signin_paper")
    if req.blanks is not None:
        inputs = inputs.model_copy(update={"blank_rows": req.blanks})
    people = ch_printing.targets(folder, "signin_paper", roster, inputs=inputs)
    if not people and not inputs.blank_rows:
        raise PrintError("서명부에 넣을 사람이 없습니다(불참 제외 뒤 0명).")
    stem = f"서명부_{event.start_date.isoformat()}"
    pdf_name = pst.next_name(folder, "signin_paper", stem, ".pdf")
    base = pdf_name[:-4]
    files: list[str] = []
    warnings: list[str] = []
    fit: list[dict] = []
    records: list[ExportRecord] = []
    if "pdf" in inputs.formats or not inputs.formats:
        (res,) = render_many([PrintJob(html=signin.build_html(event, people, inputs, font),
                                       out_pdf=work.path(pdf_name), title=signin.title(event), evaluate=FIT_CALL)],
                             browser=browser)
        fit = res.fit
        files.append(pdf_name)
    if "hwpx" in inputs.formats:
        hwpx_name = base + ".hwpx"
        try:
            w = signin.build_hwpx(event, people, inputs, work.path(hwpx_name), kordoc=kordoc,
                                  node_path=settings.exporter.node_path)
            files.append(hwpx_name)
            records.append(_record(hwpx_name, "hwpx", "", at, w))
        except Exception as e:   # noqa: BLE001 — HWPX가 안 돼도 PDF는 낸다
            work.names = [n for n in work.names if n != hwpx_name]
            warnings.append(f"HWPX를 만들지 못했습니다: {e}")
    if pdf_name in files:
        records.insert(0, _record(pdf_name, "pdf", "", at, warnings))
    if not files:
        raise PrintError("서명부 파일을 하나도 만들지 못했습니다: " + "; ".join(warnings))
    with artifact_lock(event.id, "signin_paper"):
        work.commit()
        roster_hash = ch.record_output(event, folder, "signin_paper", people, at=at)
        records = [r.model_copy(update={"from_sha256": roster_hash}) for r in records]
        old = pst.read_meta(folder, "signin_paper")
        meta = _meta_base(event, folder, "signin_paper", old, at)
        meta.roster_revision = roster.revision
        meta.font_label, meta.font_sha256 = font.label, font.sha256
        meta.printed_count = len(people)
        meta.head_markdown = signin.head_markdown(event, inputs)
        meta.exports = (meta.exports + records)[-50:]
        meta.last_files = files
        meta.files = pst.list_files(folder, "signin_paper")
        pst.write_meta(folder, meta)
    return PrintOutcome("signin_paper", files=files, warnings=warnings, fit=fit)


# ---- 자리배치 -------------------------------------------------------------------------------

def seat_list_html(event: Event, rows: list[tuple[Attendee, str]], font: FontChoice) -> str:
    import html as h
    body = "".join(f"<tr><td>{i}</td><td>{h.escape(a.name)}</td><td class=l>{h.escape(a.affiliation)}</td>"
                   f"<td>{h.escape(a.position)}</td><td><b>{h.escape(code)}</b></td></tr>"
                   for i, (a, code) in enumerate(rows, start=1))
    css = (f"{font.css()}@page{{size:210mm 297mm;margin:14mm 12mm;"
           f"@bottom-right{{content:counter(page) ' / ' counter(pages);font-family:{font.stack};font-size:8pt}}}}"
           f"body{{font-family:{font.stack};font-size:10pt;margin:0}}h1{{font-size:14pt;text-align:center}}"
           "table{width:100%;border-collapse:collapse}th,td{border:0.25mm solid #000;padding:1.5mm;text-align:center}"
           "td.l{text-align:left}thead{display:table-header-group}th{background:#eee}tr{break-inside:avoid}")
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>좌석표</title><style>{css}</style>'
            f'</head><body><h1>{h.escape(event.title)} 좌석표(내부용)</h1><table><thead><tr><th>연번</th><th>성명</th>'
            f'<th>소속</th><th>직위</th><th>좌석</th></tr></thead><tbody>{body}</tbody></table></body></html>')


def _seating(event, folder, req, roster, font, work, at, browser) -> PrintOutcome:
    from app.seating import store as sstore
    from app.seating.layouts import seated as seated_pairs
    from app.seating.svg import build_svg, page_html

    if req.only_ids is not None:
        raise ValueError("자리배치도는 한 장 다시 뽑기를 하지 않습니다.")
    plan = sstore.read_plan(folder)
    if not plan.seats:
        raise PrintError("배치 틀이 없습니다. 자리배치 화면에서 배치 틀을 먼저 만드세요.")
    people = {a.id: a for a in roster.attendees}
    seated = seated_pairs(plan, roster.attendees)        # 출력 대상 = 배치도에 앉힌 사람(바뀜 판정과 같은 식)
    date = event.start_date.isoformat()
    chart = pst.next_name(folder, "seating", f"자리배치도_{date}", ".pdf")
    seq = chart[len(f"자리배치도_{date}_"):-4]
    public = f"자리배치도_공개용_{date}_{seq}.pdf"
    seat_list = f"좌석표_{date}_{seq}.pdf"
    title = f"{event.title} 자리배치도"
    named = page_html(build_svg(plan, people, names=True, font_stack=font.stack, title=event.title),
                      paper=plan.paper, font_css=font.css(), title=title, script=FIT_JS)
    codes = page_html(build_svg(plan, people, names=False, font_stack=font.stack, title=event.title),
                      paper=plan.paper, font_css=font.css(), title=title + "(공개용)")
    listing = seat_list_html(event, sorted(seated, key=lambda r: (r[0].name, r[1])), font)
    results = render_many([
        PrintJob(html=named, out_pdf=work.path(chart), title=title, evaluate=FIT_CALL),
        PrintJob(html=codes, out_pdf=work.path(public), title=title + "(공개용)"),
        PrintJob(html=listing, out_pdf=work.path(seat_list), title=f"{event.title} 좌석표"),
    ], browser=browser)
    files = [chart, public, seat_list]
    with artifact_lock(event.id, "seating"):
        work.commit()
        roster_hash = ch.record_output(event, folder, "seating", [a for a, _ in seated], at=at)
        old = pst.read_meta(folder, "seating")
        meta = _meta_base(event, folder, "seating", old, at)
        meta.roster_revision = roster.revision
        meta.source_revision = plan.revision
        meta.font_label, meta.font_sha256 = font.label, font.sha256
        meta.printed_count = len(seated)
        meta.exports = (meta.exports + [_record(n, "pdf", roster_hash, at) for n in files])[-50:]
        meta.last_files = files
        meta.files = pst.list_files(folder, "seating")
        pst.write_meta(folder, meta)
    return PrintOutcome("seating", files=files, fit=results[0].fit)


__all__ = ["PrintOutcome", "PrintResult", "run_print", "PrintError"]
