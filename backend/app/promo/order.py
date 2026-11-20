"""현수막·배너 발주 지시서(docs/stage4-design.md 3-2-1, 6-6, 질문 18·20·21·22·23 — 현수막(B) 갈래).

지시서는 업체용 인쇄 사양서가 아니라 **제작 의뢰 메일 + 품목표**다(인쇄 데이터는 업체가 만든다).
산출은 세 가지이고, 보내는 것은 사람이 한다(업체 이름·주소는 저장하지 않는다 — 질문 18).

1. 지시서 PDF(A4 세로) — HTML 템플릿 → 3단계 `printing.html_pdf.html_to_pdf`. 글꼴은 앱 밖 글꼴
   (`fonts.resolve_vendor`, 질문 10 (b) — 기본 윤고딕, 없으면 동봉 Pretendard).
2. 메일 본문 텍스트(복사용) — 같은 내용(`OrderDoc`)을 글로.
3. 붙임 zip — 품목별 확인용 PNG·시안 PDF·문구 원고(마지막 출력) + 지시서 PDF. 글꼴이 Pretendard면
   `fonts/LICENSE`(OFL 2항)를 함께 넣는다.

PDF에 품목 상태 칸은 넣지 않는다(3-2-1). 색 기준(질문 20 (a))은 학교 UI 페이지 공식값과
"시그니처는 DIC 643, 바탕·글자 면 색은 시안 화면색 #006B3C" 줄이다.
"""
from __future__ import annotations

import html as html_mod
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

from app.checks import promo as cp
from app.contracts import BannerInputs, BannerItem, Finding, OrderSheet, PromoExport, PromoInputs, Settings
from app.events.schema import Event, format_date_ko
from app.promo import banner as bn
from app.promo import formats as pf
from app.promo import store as ps

CHECK_NEEDED = "[확인 필요]"

# 학교 공식 4원색·3M 필름명(질문 20 (a), 학교 UI 페이지 mCode=MN029 — 2026-11-17 열람)
COLOR_LINES: tuple[tuple[str, str, str, str], ...] = (
    ("그린(Green)", "C100+Y100", "DIC 643", "3M Bright Green"),
    ("그레이(Gray)", "K80", "DIC 654", "3M Dark Grey"),
    ("옐로(Yellow)", "C20+M40+Y100", "DIC 207", "3M Yellow"),
)
RGB_LINE = "RGB 원고입니다. 업체 표준 프로파일로 변환해 주세요."
COLOR_BASE_LINE = ("시그니처(로고)는 학교 별색 DIC 643 기준, 바탕·글자 면 색은 시안 화면색(#006B3C, DIC 643보다 "
                   "짙게 정한 화면색)의 색감을 유지해 주세요.")
OUTDOOR_LINES = ("교외 게시 품목: 지정게시대 규격·신청은 관할 구청에 확인해 주세요.",
                 "교외 게시 품목: 현수막·게시시설에는 조명(전기)을 쓸 수 없습니다(울산광역시 옥외광고물 조례 제12조①6호).")
STUDENT_LINE = "학생 공동 주최 행사는 학생복지팀 게시 허가가 필요할 수 있습니다."


# ---- 지시서 내용(한 곳에서 PDF·메일 본문을 같이 짓는다) ----------------------------------------------

@dataclass
class OrderDoc:
    title: str
    event_title: str
    head: list[tuple[str, str]]
    schedule: list[tuple[str, str]]
    items: list[dict]                                  # 품목표 행(13칸)
    manuscripts: list[tuple[str, list[str]]]           # (품목 이름, 문구 줄) — 시안 품목만
    colors: list[str]
    manuscript_lines: list[str]
    signature: str
    free_note: str
    notices: list[str]
    attachments: list[str]
    contact: str
    department: str


ITEM_COLUMNS = ("번호", "품목", "설치 위치", "설치 방식", "가로×세로(mm)", "방향", "수량", "단면·양면", "가공",
                "거치대", "설치 요청", "게시", "비고")


def _d(v: date | None) -> str:
    return format_date_ko(v) if v else CHECK_NEEDED


def _finishing(it: BannerItem) -> str:
    return "·".join(f"{f}({bn.FINISHING_NOTE[f]})" if f in bn.FINISHING_NOTE else f for f in it.finishing) or "-"


def item_row(n: int, it: BannerItem) -> dict:
    return {
        "번호": str(n), "품목": it.kind, "설치 위치": it.place.strip() or CHECK_NEEDED, "설치 방식": it.mount,
        "가로×세로(mm)": f"{it.w_mm}×{it.h_mm}", "방향": bn.orientation_label(it), "수량": f"{it.qty}개",
        "단면·양면": "양면" if it.sides == 2 else "단면", "가공": _finishing(it), "거치대": it.stand,
        "설치 요청": "예" if it.install else "아니요", "게시": "교외" if it.outdoor else "교내", "비고": it.note.strip() or "-",
    }


def is_student_cohost(event: Event) -> bool:
    return any("학생" in c for c in event.organizer.co_hosts)


def notice_lines(event: Event, items: list[BannerItem], settings: Settings) -> list[str]:
    """안내 줄(3-2-1 마지막 행): 교내 게시 승인처(비면 [확인 필요]), 학생 공동 주최, 교외 품목 두 줄."""
    approval = (settings.promo.post_approval or "").strip() or CHECK_NEEDED
    out = [f"교내 게시 장소·승인: {approval}"]
    if is_student_cohost(event):
        out.append(STUDENT_LINE)
    if any(it.outdoor for it in items):
        out += list(OUTDOOR_LINES)
    return out


def contact_line(event: Event, order: OrderSheet) -> str:
    """담당 부서·연락(질문 23 — 부서명 + 부서 대표 전화). 비면 부서명 + [확인 필요]."""
    c = (order.contact_line or "").strip()
    if c:
        return c
    dept = event.organizer.department.strip()
    return f"{dept} {CHECK_NEEDED}: 부서 대표 전화" if dept else f"{CHECK_NEEDED}: 담당 부서·대표 전화"


def file_stem(event: Event) -> str:
    return f"발주지시서_{event.starts_at.date().isoformat()}"


def build_doc(event: Event, inputs: BannerInputs, order: OrderSheet, settings: Settings, *,
              manuscripts: list[tuple[str, list[str]]] | None = None, attachments: list[str] | None = None,
              signature_desc: str = "") -> OrderDoc:
    from app.prompting.values import datetime_text
    org = event.organizer
    host = org.department.strip() or CHECK_NEEDED
    head = [("행사명", event.title), ("일시", datetime_text(event)), ("장소", event.venue.name.strip() or CHECK_NEEDED),
            ("주최·주관", host + (f" / 공동주관: {', '.join(org.co_hosts)}" if org.co_hosts else ""))]
    if order.sponsors:
        head.append(("후원", ", ".join(s for s in order.sponsors if s.strip())))
    head.append(("담당 부서·연락", contact_line(event, order)))
    post = (f"{_d(order.post_from)} ~ {_d(order.post_to)}" if (order.post_from or order.post_to) else CHECK_NEEDED)
    remove = _d(order.remove_on) + (f" / 철거 책임: {order.remove_by.strip()}" if order.remove_by.strip()
                                    else f" / 철거 책임: {CHECK_NEEDED}")
    schedule = [("시안 회신 희망일", _d(order.draft_due)), ("최종 확정일", _d(order.confirm_due)),
                ("납품·설치일", _d(order.install_on)), ("게시 기간", post), ("철거일·책임", remove)]
    colors = [f"{name}: {cmyk} / 별색 {dic} / 필름 {film}" for name, cmyk, dic, film in COLOR_LINES]
    return OrderDoc(
        title=f"{event.title} 현수막·배너 제작 의뢰", event_title=event.title, head=head, schedule=schedule,
        items=[item_row(n, it) for n, it in enumerate(inputs.items, 1)], manuscripts=list(manuscripts or []),
        colors=colors, manuscript_lines=[RGB_LINE, COLOR_BASE_LINE], signature=signature_desc or CHECK_NEEDED,
        free_note=(order.free_note or "").strip(), notices=notice_lines(event, inputs.items, settings),
        attachments=list(attachments or []), contact=contact_line(event, order), department=org.department.strip())


# ---- HTML(PDF) -----------------------------------------------------------------------------------

_CSS = """@page{size:210mm 297mm;margin:14mm 12mm}
html,body{margin:0;padding:0}
body{font-family:'UEH Brand',sans-serif;font-size:9.5pt;line-height:1.55;color:#1A1A1A;word-break:keep-all;
  -webkit-print-color-adjust:exact;print-color-adjust:exact}
h1{font-size:15pt;margin:0 0 3mm;font-weight:700;color:#006B3C}
h2{font-size:10.5pt;margin:4.5mm 0 1.5mm;font-weight:700;border-bottom:0.4mm solid #006B3C;padding-bottom:0.8mm}
table{border-collapse:collapse;width:100%}
th,td{border:0.25mm solid #9a9a9a;padding:1mm 1.4mm;vertical-align:top;text-align:left}
th{background:#F2F5F3;font-weight:600;white-space:nowrap}
table.kv th{width:30mm}
table.items{font-size:7.6pt;table-layout:auto}
table.items th{white-space:normal}
ul{margin:0;padding-left:5mm}
li{margin:0.4mm 0}
.ms{margin:1mm 0 2mm;padding:1.5mm 2.5mm;border:0.25mm solid #c8c8c8;background:#FAFAF8}
.ms b{display:block;margin-bottom:0.6mm}
.note{white-space:pre-wrap}
.foot{margin-top:5mm;font-size:8.5pt;color:#444}
"""


def _e(s: str) -> str:
    return html_mod.escape(s or "", quote=False)


def order_html(doc: OrderDoc, font_css: str) -> str:
    """지시서 HTML(A4 세로). font_css는 `FontChoice.css()`(file:// 주소) — html_to_pdf가 파일로 열어 싣는다."""
    kv = lambda rows: "<table class=\"kv\">" + "".join(  # noqa: E731
        f"<tr><th>{_e(k)}</th><td>{_e(v)}</td></tr>" for k, v in rows) + "</table>"
    items = ("<table class=\"items\"><thead><tr>" + "".join(f"<th>{_e(c)}</th>" for c in ITEM_COLUMNS)
             + "</tr></thead><tbody>"
             + "".join("<tr>" + "".join(f"<td>{_e(r[c])}</td>" for c in ITEM_COLUMNS) + "</tr>" for r in doc.items)
             + "</tbody></table>") if doc.items else f"<p>{CHECK_NEEDED}: 품목이 없습니다.</p>"
    ms = "".join(f"<div class=\"ms\"><b>{_e(name)}</b>" + "<br>".join(_e(x) for x in lines) + "</div>"
                 for name, lines in doc.manuscripts)
    parts = [
        f"<h1>{_e(doc.title)}</h1>",
        "<h2>행사 개요</h2>", kv(doc.head),
        "<h2>일정</h2>", kv(doc.schedule),
        "<h2>품목표</h2>", items,
    ]
    if ms:
        parts += ["<h2>문구 원고</h2>", ms]
    parts += ["<h2>색 지정</h2>", "<ul>" + "".join(f"<li>{_e(c)}</li>" for c in doc.colors) + "</ul>",
              "<h2>원고</h2>", "<ul>" + "".join(f"<li>{_e(c)}</li>" for c in doc.manuscript_lines)
              + f"<li>시그니처 파일: {_e(doc.signature)}</li></ul>"]
    if doc.free_note:
        parts += ["<h2>요청 사항</h2>", f"<p class=\"note\">{_e(doc.free_note)}</p>"]
    parts += ["<h2>안내</h2>", "<ul>" + "".join(f"<li>{_e(n)}</li>" for n in doc.notices) + "</ul>"]
    if doc.attachments:
        parts += ["<h2>붙임</h2>", "<ul>" + "".join(f"<li>{_e(a)}</li>" for a in doc.attachments) + "</ul>"]
    parts.append(f"<p class=\"foot\">문의: {_e(doc.contact)}</p>")
    return ("<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
            f"<title>{_e(doc.title)}</title><style>{font_css}{_CSS}</style></head><body>"
            + "".join(parts) + "</body></html>")


# ---- 메일 본문 -----------------------------------------------------------------------------------

def mail_text(doc: OrderDoc) -> str:
    """메일 본문(복사용, 질문 18). 보내는 것은 사람이 한다."""
    who = doc.department or "담당 부서"
    out = [f"제목: [울산대학교 {who}] {doc.event_title} 현수막·배너 제작 의뢰", "",
           "안녕하세요.", f"울산대학교 {who}입니다.",
           "아래 행사의 현수막·배너 제작을 의뢰드립니다. 시안을 회신해 주시면 확인한 뒤 확정하겠습니다.", "",
           "■ 행사 개요"]
    out += [f"- {k}: {v}" for k, v in doc.head]
    out += ["", "■ 일정"] + [f"- {k}: {v}" for k, v in doc.schedule]
    out += ["", "■ 품목"]
    for r in doc.items:
        out.append(f"{r['번호']}. {r['품목']} {r['가로×세로(mm)']}mm({r['방향']}) {r['수량']}, {r['단면·양면']}")
        out.append(f"   설치 위치: {r['설치 위치']} / 설치 방식: {r['설치 방식']} / 가공: {r['가공']} / 거치대: {r['거치대']}"
                   f" / 설치 요청: {r['설치 요청']} / 게시: {r['게시']}" + (f" / 비고: {r['비고']}" if r['비고'] != "-" else ""))
    if not doc.items:
        out.append(f"{CHECK_NEEDED}: 품목이 없습니다.")
    if doc.manuscripts:
        out += ["", "■ 문구 원고"]
        for name, lines in doc.manuscripts:
            out.append(f"[{name}]")
            out += [f"  {x}" for x in lines]
    out += ["", "■ 색 지정"] + [f"- {c}" for c in doc.colors]
    out += ["", "■ 원고"] + [f"- {c}" for c in doc.manuscript_lines] + [f"- 시그니처 파일: {doc.signature}"]
    if doc.free_note:
        out += ["", "■ 요청 사항", doc.free_note]
    out += ["", "■ 안내"] + [f"- {n}" for n in doc.notices]
    if doc.attachments:
        out += ["", "■ 붙임"] + [f"{i}. {a}" for i, a in enumerate(doc.attachments, 1)]
    out += ["", f"문의: {doc.contact}", "감사합니다."]
    return "\n".join(out) + "\n"


# ---- 검사(6-6) -----------------------------------------------------------------------------------

def event_day(event: Event) -> date:
    return event.starts_at.date()


def order_checks(event: Event, inputs: BannerInputs, order: OrderSheet, settings: Settings,
                 notices: list[str] | None = None) -> list[Finding]:
    """6-6 발주 지시서 + 문의처 형태(질문 23)."""
    out = cp.order_findings(order, inputs.items, event_day(event), post_approval=settings.promo.post_approval)
    out += cp.outdoor_notice_findings(inputs.items, notices if notices is not None
                                      else notice_lines(event, inputs.items, settings))
    out += cp.contact_findings(order.contact_line)
    if not inputs.items:
        out.append(Finding(level="오류", kind="지시서 빈칸", message="품목이 없습니다. 품목표를 먼저 채우세요."))
    return out


def text_of_html(doc_html: str) -> str:
    """지시서 HTML의 보이는 글자 — 렌더한 PDF와 같은 원천."""
    return " ".join(bn.visible_lines(re.sub(r"<head>.*?</head>", "", doc_html, flags=re.S)))


def head_fact_findings(doc: OrderDoc, event: Event) -> list[Finding]:
    """지시서 사실 대조(9장 '발주 지시서'): 머리(행사 개요)의 행사명·일시(요일)·장소. 일정 칸의 다른 날짜
    (시안 회신일 등)는 행사 날짜가 아니므로 머리만 본다('근거 없는 날짜' 오탐 방지)."""
    text = " ".join(f"{k} {v}" for k, v in doc.head if k in ("행사명", "일시", "장소"))
    return cp.visible_text_findings(text, event, prefix="발주 지시서")


def pdf_type3_fonts(pdf: Path) -> list[str] | None:
    """pdffonts가 있으면 Type 3 글꼴 이름 목록, 없으면 None(검사 건너뜀)."""
    exe = shutil.which("pdffonts")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, str(pdf)], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    names = []
    for line in out.splitlines()[2:]:
        if re.search(r"\bType 3\b", line):
            names.append(line.split()[0] if line.split() else "?")
    return names


# ---- 내보내기 ------------------------------------------------------------------------------------

class OrderView(BaseModel):
    """GET/PUT …/promo/banner/order, POST …/order/export 응답 — 지시서 입력 + 메일 본문 미리보기 + 검사."""
    order: OrderSheet
    mail_text: str = ""
    notices: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    files: list[PromoExport] = Field(default_factory=list)    # 마지막 지시서 출력(PDF·txt·zip)
    changed_items: list[str] = Field(default_factory=list)    # 이번 내보내기로 '의뢰'가 된 품목 id


@dataclass
class OrderBuild:
    doc: OrderDoc
    html: str
    mail: str
    attachments: list[Path] = field(default_factory=list)   # zip에 넣을 품목 파일(exports/)
    font: object | None = None
    stale: list[Finding] = field(default_factory=list)       # 품목 시안 파일 없음·오래됨(오래된 것은 붙임에서 뺌)


def _item_manuscripts(event: Event, folder: Path, inputs: BannerInputs, settings: Settings,
                      order: OrderSheet) -> list[tuple[str, list[str]]]:
    poster: PromoInputs = ps.read_inputs(folder, "poster")   # type: ignore[assignment]
    out = []
    for n, it in enumerate(inputs.items, 1):
        if not bn.is_draft_kind(it.kind):
            continue
        b = bn.build_item(event, folder, n, it, settings, inputs=inputs, poster=poster, order=order)
        out.append((f"{n}. {it.kind} {bn.size_label(it)}", bn.visible_lines(b.frame.main_html)))
    return out


def _attachment_files(folder: Path, inputs: BannerInputs, skip: set[str] | frozenset = frozenset()) -> list[Path]:
    meta = ps.read_meta(folder, bn.MODULE)
    last = bn.latest_exports(meta)
    exp = ps.exports_dir(folder, bn.MODULE)
    out = []
    for it in inputs.items:
        if it.id in skip:        # 지금 사실과 다른(오래된) 품목 파일은 붙이지 않는다
            continue
        fid = pf.item_format_id(it)
        for kind in ("png", "pdf", "txt"):
            e = last.get((fid, kind))
            if e is not None and (exp / e.file).is_file():
                out.append(exp / e.file)
    return out


def _signature_desc(event: Event, folder: Path, inputs: BannerInputs) -> str:
    from app.promo import signature as sg
    poster: PromoInputs = ps.read_inputs(folder, "poster")   # type: ignore[assignment]
    try:
        return sg.describe(bn._signature(event, inputs, poster))
    except Exception:   # noqa: BLE001 — 시그니처 목록을 못 읽어도 지시서는 낸다
        return CHECK_NEEDED


def prepare(event: Event, folder: Path, settings: Settings, *, font_css: str = "",
            pdf_name: str | None = None) -> OrderBuild:
    """디스크 입력으로 지시서 내용·HTML·메일 본문을 짓는다(브라우저 없이)."""
    inputs: BannerInputs = ps.read_inputs(folder, bn.MODULE)   # type: ignore[assignment]
    order = bn.read_order(folder)
    meta = ps.read_meta(folder, bn.MODULE)
    stale = bn.stale_items(folder, inputs, meta, event=event, settings=settings)
    files = _attachment_files(folder, inputs, set(stale))
    names = ([pdf_name] if pdf_name else []) + [p.name for p in files]
    doc = build_doc(event, inputs, order, settings, manuscripts=_item_manuscripts(event, folder, inputs, settings, order),
                    attachments=names, signature_desc=_signature_desc(event, folder, inputs))
    return OrderBuild(doc=doc, html=order_html(doc, font_css), mail=mail_text(doc), attachments=files,
                      stale=bn.stale_render_findings(folder, inputs, meta, event=event, settings=settings))


def view(event: Event, folder: Path, settings: Settings, *, changed: list[str] | None = None) -> OrderView:
    inputs: BannerInputs = ps.read_inputs(folder, bn.MODULE)   # type: ignore[assignment]
    order = bn.read_order(folder)
    ob = prepare(event, folder, settings, pdf_name=f"{file_stem(event)}.pdf")
    meta = ps.read_meta(folder, bn.MODULE)
    # 지시서 출력은 한 번에 PDF·txt·zip 세 건씩 적는다 — 마지막 묶음(시각이 같은 초일 수 있어 순서로 고른다)
    files = [e for e in (meta.promo_exports if meta else []) if e.format_id == "order"][-3:]
    return OrderView(order=order, mail_text=ob.mail, notices=ob.doc.notices,
                     findings=order_checks(event, inputs, order, settings, ob.doc.notices) + ob.stale, files=files,
                     changed_items=list(changed or []))


@dataclass
class OrderOutput:
    pdf: Path
    mail: Path
    zip: Path
    findings: list[Finding]
    font_sha: str
    font_kind: str


def render_order(event: Event, folder: Path, settings: Settings, tmp: Path, *, browser=None) -> OrderOutput:
    """스레드 쪽: 지시서 PDF·메일 본문·붙임 zip을 tmp에 만든다(옮기기는 `commit_order`)."""
    from app.printing import fonts as pfonts
    from app.printing.html_pdf import html_to_pdf

    font = pfonts.resolve_vendor(settings)
    stem = file_stem(event)
    pdf_name = f"{stem}.pdf"
    ob = prepare(event, folder, settings, font_css=font.css(), pdf_name=pdf_name)
    pdf = tmp / pdf_name
    html_to_pdf(ob.html, pdf, title=ob.doc.title, browser=browser)
    findings: list[Finding] = [f for f in ob.stale if f.level != "정보"]
    findings += head_fact_findings(ob.doc, event)
    t3 = pdf_type3_fonts(pdf)
    if t3:
        findings += cp.pdf_font_findings(t3, prefix="발주 지시서")
    mail = tmp / f"{stem}_메일본문.txt"
    mail.write_text(ob.mail, encoding="utf-8")
    zpath = tmp / f"{stem}_붙임.zip"
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(pdf, pdf_name)
        for p in ob.attachments:
            z.write(p, p.name)
        lic = font.license if font.kind == "pretendard" else None
        if lic is not None and Path(lic).is_file():
            z.write(lic, "fonts/LICENSE")
    return OrderOutput(pdf=pdf, mail=mail, zip=zpath, findings=findings, font_sha=font.sha256, font_kind=font.kind)


def commit_order(folder: Path, out: OrderOutput, *, from_sha: str = "") -> list[PromoExport]:
    """임시 파일을 exports/로 옮기고 meta.promo_exports에 적는다(format_id='order'). 잠금은 부르는 쪽."""
    exp = ps.exports_dir(folder, bn.MODULE)
    exp.mkdir(parents=True, exist_ok=True)
    meta = ps.read_meta(folder, bn.MODULE) or bn.empty_meta()
    at = bn.ps_now()
    warn = [f.message for f in out.findings if f.level in ("오류", "주의")][:20]
    recs = []
    for fmt, src in (("pdf", out.pdf), ("txt", out.mail), ("zip", out.zip)):
        name = bn.unique_name(exp, src.name)
        shutil.move(str(src), str(exp / name))
        recs.append(PromoExport(format=fmt, format_id="order", file=name, from_sha256=from_sha,
                                font_sha256=out.font_sha, at=at, warnings=warn))
    meta = meta.model_copy(update={"promo_exports": [*meta.promo_exports, *recs],
                                   "files": list(dict.fromkeys([*meta.files, *(r.file for r in recs)]))})
    ps.write_meta(folder, meta)
    return recs


def order_sha(folder: Path) -> str:
    """지시서 원천(입력·order.json) 해시 — 출력 기록 from_sha256."""
    return ps.ds.sha256_bytes((ps.inputs_hash(folder, bn.MODULE) + bn.read_order(folder).model_dump_json()).encode())


def temp_dir() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="uou_order_")
