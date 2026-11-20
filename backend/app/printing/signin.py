"""종이 서명부(docs/stage3-design.md 3-2).

- 열: 연번 · 소속 · 직위 · 성명 · 서명 고정, 선택 열 영문(성명 뒤)·비고(끝). 전화·이메일·차량번호는 넣지 않는다.
- 머리: '{행사명} 참석자 서명부', 일시 '2026. 12. 4.(금) 14:00', 장소, 회의명(행사명), 선택 '내용' 한 줄.
  PDF는 머리를 thead에 넣어 쪽마다 반복한다. 연번은 쪽을 넘어 이어지고, 쪽 아래 '울산대학교'와 'n / N'.
- 행: 명단으로 미리 채움(불참 제외 기본), 끝에 빈 행 n줄. 순서는 명단 순 / 소속별 / 가나다.
- 수집 고지(질문 17, 기본 켬): 쪽마다 아래 두 줄(tfoot 반복). 보유 문구는 둘로 나눴다(증빙으로 쓴 경우).
- HWPX: Markdown 표 → kordoc generate(--no-end-mark) → 2단계 후처리(메타데이터·날짜 표지) → 서명부 표의
  행 높이·열 너비 후처리 → 구조 검증.
- 5단계 전자서명부(docs/stage5-design.md 3-2, 질문 16): build_html·columns·rows의 esign 인자(EsignPrint). 없으면
  3단계와 바이트 단위로 같다. 있으면 5열 + 서명 시각 열(key 'signed_at'), 서명 칸에 검증한 PNG data: URI,
  머리 아래 전자서명 한 줄, 입력값 다름 ※. 기록표 별지는 attendee.esign이 붙인다. HWPX에는 서명을 넣지 않는다.
"""
from __future__ import annotations

import base64
import html
import re
import zipfile
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

from app.contracts import Attendee, EsignPrint, SigninInputs
from app.events.schema import Event, format_date_ko
from app.printing.fit import FIT_JS
from app.printing.fonts import FontChoice
from app.printing.nameplate import order_key

NOTICE_LINES = (
    "수집 항목: 소속·직위·성명·서명 / 목적: 참석 확인·회계 증빙 / "
    "보유: 정산 완료 후 파기(지출 증빙으로 쓴 경우 회계 기록 보존 기간)",
    "서명을 거부할 수 있으며, 거부해도 행사 참석에는 불이익이 없습니다.",
)
FOOTER_ORG = "울산대학교"
HWP_UNIT_PER_MM = 7200 / 25.4          # HWPUNIT(1/7200인치)


@dataclass
class Column:
    key: str            # 'no' | 'affiliation' | 'position' | 'name' | 'name_en' | 'sign' | 'note'
    label: str
    weight: float


def columns(inputs: SigninInputs, esign: EsignPrint | None = None) -> list[Column]:
    if esign is not None and esign.time_column:
        return _esign_columns(inputs)
    cols = [Column("no", "연번", 10), Column("affiliation", "소속", 30), Column("position", "직위", 15),
            Column("name", "성명", 20)]
    if "영문" in inputs.extra_columns:
        cols.append(Column("name_en", "영문 성명", 18))
    cols.append(Column("sign", "서명", 25))
    if "비고" in inputs.extra_columns:
        cols.append(Column("note", "비고", 12))
    total = sum(c.weight for c in cols)
    for c in cols:
        c.weight = c.weight * 100 / total
    return cols


# 5단계 전자서명부(docs/stage5-design.md 3-2 '서명부 PDF', 질문 16): 5열 + 서명 시각 열(key 'signed_at', note 아님).
# 6열 너비 표는 고정(%), '비고'를 함께 켜면 7열 표를 따로 둔다. '영문'이 있으면 비율을 다시 나눈다.
ESIGN_COLUMNS_6 = (("no", "연번", 8), ("affiliation", "소속", 26), ("position", "직위", 13), ("name", "성명", 18),
                   ("sign", "서명", 23), ("signed_at", "서명 시각", 12))
ESIGN_COLUMNS_7 = (("no", "연번", 7), ("affiliation", "소속", 23), ("position", "직위", 12), ("name", "성명", 16),
                   ("sign", "서명", 21), ("signed_at", "서명 시각", 11), ("note", "비고", 10))
ESIGN_IMG_GAP_MM = 2.0          # 서명 그림 높이 ≤ 행 높이 − 2mm(실측: 넘으면 쪽당 행 수가 줄어든다)
KST = timezone(timedelta(hours=9))


def _esign_columns(inputs: SigninInputs) -> list[Column]:
    base = ESIGN_COLUMNS_7 if "비고" in inputs.extra_columns else ESIGN_COLUMNS_6
    cols = [Column(k, label, w) for k, label, w in base]
    if "영문" in inputs.extra_columns:
        at = next(i for i, c in enumerate(cols) if c.key == "name") + 1
        cols.insert(at, Column("name_en", "영문 성명", 15))
        total = sum(c.weight for c in cols)
        for c in cols:
            c.weight = c.weight * 100 / total
    return cols


def rows(attendees: list[Attendee], inputs: SigninInputs, esign: EsignPrint | None = None) -> list[Attendee]:
    """서명부 행. esign이 있으면 서명한 사람은 include_absent와 무관하게 넣고, 증빙용(edition='evidence')은
    서명한 사람만 넣는다(2-9 — 오지 않은 사람 이름을 보존하지 않는다)."""
    index = {a.id: i for i, a in enumerate(attendees)}
    if esign is None:
        people = [a for a in attendees if inputs.include_absent or a.attendance != "불참"]
    elif esign.edition == "evidence":
        people = [a for a in attendees if a.id in esign.signatures]
    else:
        people = [a for a in attendees
                  if inputs.include_absent or a.attendance != "불참" or a.id in esign.signatures]
    base = order_key(index)
    if inputs.order == "소속별":
        return sorted(people, key=lambda a: (a.affiliation == "", a.affiliation, base(a)))
    if inputs.order == "가나다":
        return sorted(people, key=lambda a: (a.name, base(a)))
    return sorted(people, key=base)


def when_text(event: Event) -> str:
    return f"{format_date_ko(event.start_date)} {event.starts_at:%H:%M}"


def head_lines(event: Event, inputs: SigninInputs) -> list[tuple[str, str]]:
    out = [("일시", when_text(event)), ("장소", event.venue.name), ("회의명", event.title)]
    if inputs.content_line.strip():
        out.append(("내용", inputs.content_line.strip()))
    return out


def title(event: Event) -> str:
    return f"{event.title} 참석자 서명부"


def head_markdown(event: Event, inputs: SigninInputs) -> str:
    """머리만(이름 없음). 6-3 머리 대조에 check_document로 넣는다."""
    body = "\n\n".join(f"{k}: {v}" for k, v in head_lines(event, inputs))
    return f"# {title(event)}\n\n{body}\n"


def _cell(a: Attendee | None, key: str, no: int) -> str:
    if key == "no":
        return str(no)
    if a is None or key == "sign":
        return ""
    return {"affiliation": a.affiliation, "position": a.position, "name": a.name, "name_en": a.name_en,
            "note": a.note}.get(key, "")


# ---- PDF(HTML) ---------------------------------------------------------------------------

def _e(s: str) -> str:
    return html.escape(s or "", quote=True)


def build_html(event: Event, people: list[Attendee], inputs: SigninInputs, font: FontChoice,
               esign: EsignPrint | None = None) -> str:
    """서명부 HTML. esign이 None이면 3단계와 바이트 단위로 같은 빈 서명부다(5단계 회귀 시험).

    esign이 있으면(5단계 전자서명부) 서명 칸에 검증한 PNG를 data: URI로만 넣고(R16 — 응답에 든 주소를 쓰지 않음),
    서명 시각 열·머리 아래 전자서명 한 줄·입력값 다름 ※ 표시를 더한다. 기록표 별지는 attendee.esign이 붙인다."""
    cols = columns(inputs, esign)
    ncol = len(cols)
    colgroup = "<colgroup>" + "".join(f"<col style='width:{c.weight:.2f}%'>" for c in cols) + "</colgroup>"
    meta = "".join(f"<span><b>{_e(k)}</b> {_e(v)}</span>" for k, v in head_lines(event, inputs))
    head = (f"<tr class=hd><td colspan={ncol}><div class=t>{_e(title(event))}</div>"
            f"<div class=m>{meta}</div>{_esign_head(esign)}</td></tr>"
            "<tr>" + "".join(f"<th>{_e(c.label)}</th>" for c in cols) + "</tr>")
    body = []
    total = len(people) + inputs.blank_rows
    for i in range(total):
        a = people[i] if i < len(people) else None
        cls = "" if a is not None else " class=blank"
        if esign is not None:
            body.append(f"<tr{cls}>" + "".join(_esign_td(a, c.key, i + 1, esign) for c in cols) + "</tr>")
            continue
        body.append(f"<tr{cls}>" + "".join(
            f"<td class='c-{c.key}'><span class='fit' data-min='0.7'>{_e(_cell(a, c.key, i + 1))}</span></td>"
            for c in cols) + "</tr>")
    foot = ""
    if inputs.notice_line:
        foot = (f"<tfoot><tr class=nt><td colspan={ncol}>" + "<br>".join(_e(x) for x in NOTICE_LINES)
                + "</td></tr></tfoot>")
    css = f"""{font.css()}
@page{{size:210mm 297mm;margin:14mm 12mm 16mm 12mm;
  @bottom-left{{content:'{FOOTER_ORG}';font-family:{font.stack};font-size:8.5pt}}
  @bottom-right{{content:counter(page) ' / ' counter(pages);font-family:{font.stack};font-size:8.5pt}}}}
html,body{{margin:0;padding:0;color:#000;background:#fff}}
body{{font-family:{font.stack};font-size:10.5pt}}
table{{width:100%;border-collapse:collapse;table-layout:fixed}}
thead{{display:table-header-group}} tfoot{{display:table-footer-group}}
th,td{{border:0.3mm solid #000;text-align:center;vertical-align:middle;padding:0 1mm;overflow:hidden;white-space:nowrap}}
th{{background:#eee;height:9mm;font-weight:700}}
tbody td{{height:{inputs.row_height_mm}mm}}
tr{{break-inside:avoid}}
tr.hd td{{border:none;padding:0 0 3mm;text-align:left;white-space:normal}}
tr.hd .t{{font-size:16pt;font-weight:700;text-align:center;margin-bottom:3mm}}
tr.hd .m{{display:flex;flex-wrap:wrap;gap:1mm 8mm;font-size:10pt}}
tr.nt td{{border:none;text-align:left;font-size:8pt;line-height:1.4;padding-top:2mm;white-space:normal;color:#222}}
.fit{{display:inline-block;white-space:nowrap}}
td{{position:relative}}
{_esign_css(inputs, esign)}"""
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>서명부</title><style>{css}</style>'
            f'</head><body><table>{colgroup}<thead>{head}</thead>{foot}<tbody>{"".join(body)}</tbody></table>'
            "<script>" + _FIT_CELLS + FIT_JS + "</script></body></html>")


# ---- 5단계 전자서명부(docs/stage5-design.md 3-2) ------------------------------------------

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ESIGN_HEAD = "전자서명: 참석자 휴대전화 화면 서명"
DIFFERS_NOTE = "※ 표시: 참석자가 입력한 성명·소속이 명단 값과 다릅니다(전자서명 기록표 참조)."


def esign_head_text(esign: EsignPrint) -> str:
    text = ESIGN_HEAD
    if esign.window_text.strip():
        text += ", " + esign.window_text.strip()
    return text


def _esign_head(esign: EsignPrint | None) -> str:
    if esign is None:
        return ""
    out = f"<div class=es>{_e(esign_head_text(esign))}</div>"
    if esign.entered_differs:
        out += f"<div class=es>{_e(DIFFERS_NOTE)}</div>"
    return out


def _esign_css(inputs: SigninInputs, esign: EsignPrint | None) -> str:
    if esign is None:
        return ""
    img_h = max(inputs.row_height_mm - ESIGN_IMG_GAP_MM, 1.0)
    return (f"td.sig{{padding:0 1mm;line-height:0}}"
            f"td.sig img{{display:block;margin:0 auto;max-width:100%;max-height:{img_h:.1f}mm;width:auto;height:auto}}"
            ".es{font-size:8.5pt;margin-top:1.5mm}\n")


def signed_time(dt) -> str:
    return dt.astimezone(KST).strftime("%H:%M") if dt.tzinfo else dt.strftime("%H:%M")


def png_data_uri(png: bytes) -> str | None:
    """검증한 PNG 바이트만 data: URI로(R16). PNG 시그니처가 아니면 None — 칸을 비운다."""
    if not isinstance(png, (bytes, bytearray)) or not bytes(png).startswith(PNG_SIGNATURE):
        return None
    return "data:image/png;base64," + base64.b64encode(bytes(png)).decode("ascii")


def _esign_td(a: Attendee | None, key: str, no: int, esign: EsignPrint) -> str:
    if key == "sign" and a is not None:
        uri = png_data_uri(esign.signatures.get(a.id, b""))
        if uri:
            return f"<td class='c-sign sig'><img alt='' src='{uri}'></td>"
    if key == "signed_at":
        at = esign.signed_at.get(a.id) if a is not None else None
        text = signed_time(at) if at is not None else ""
    elif key == "no" and a is not None and a.id in esign.entered_differs:
        text = f"※{no}"
    else:
        text = _cell(a, key, no)
    return f"<td class='c-{key}'><span class='fit' data-min='0.7'>{_e(text)}</span></td>"


# 서명부 칸은 칸 자체가 기준(data-fit-box를 td에 단다) — 공용 맞춤 스크립트를 쓰되 칸마다 상자를 지정
_FIT_CELLS = "document.querySelectorAll('td').forEach(td => td.setAttribute('data-fit-box', ''));"


# ---- HWPX ----------------------------------------------------------------------------------

def _md_cell(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return re.sub(r"([\\|*_`\[\]<>#~])", r"\\\1", s)


def build_markdown(event: Event, people: list[Attendee], inputs: SigninInputs) -> str:
    cols = columns(inputs)
    lines = [f"# {title(event)}", ""]
    for k, v in head_lines(event, inputs):
        lines += [f"{k}: {_md_cell(v)}", ""]
    lines.append("| " + " | ".join(c.label for c in cols) + " |")
    lines.append("|" + "|".join("---" for _ in cols) + "|")
    total = len(people) + inputs.blank_rows
    for i in range(total):
        a = people[i] if i < len(people) else None
        lines.append("| " + " | ".join(_md_cell(_cell(a, c.key, i + 1)) for c in cols) + " |")
    if inputs.notice_line:
        lines.append("")
        for x in NOTICE_LINES:
            lines += [x, ""]
    return "\n".join(lines).rstrip() + "\n"


def _attr(tag: str, name: str, value) -> str:
    return re.sub(rf'(\s{name}=")[^"]*(")', rf"\g<1>{value}\g<2>", tag, count=1)


def fix_table(section: str, *, weights: list[float], row_h: int, head_label: str = "연번") -> tuple[str, bool]:
    """서명부 표(첫 머리 칸이 '연번'인 표)의 열 너비 비율과 몸 행 높이를 바꾼다. (새 XML, 고쳤는지)"""
    for m in re.finditer(r"<hp:tbl\b[^>]*>", section):
        start = m.start()
        end = section.find("</hp:tbl>", start)
        if end < 0:
            continue
        end += len("</hp:tbl>")
        tbl = section[start:end]
        first = re.search(r"<hp:t(?:\s[^>]*)?>([^<]*)</hp:t>", tbl)
        if not first or first.group(1).strip() != head_label:
            continue
        sz = re.search(r"<hp:sz\b[^>]*/>", tbl)
        total_w = int(re.search(r'width="(\d+)"', sz.group(0)).group(1)) if sz else 0
        if not total_w:
            continue
        widths = [round(total_w * w / 100) for w in weights]
        widths[-1] += total_w - sum(widths)
        heights: dict[int, int] = {}

        def fix_cell(cm: re.Match[str]) -> str:
            cell = cm.group(0)
            addr = re.search(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"', cell)
            if not addr:
                return cell
            col, row = int(addr.group(1)), int(addr.group(2))
            csz = re.search(r"<hp:cellSz\b[^>]*/>", cell)
            if not csz:
                return cell
            tag = csz.group(0)
            if col < len(widths):
                tag = _attr(tag, "width", widths[col])
            if row > 0:
                tag = _attr(tag, "height", row_h)
            h = int(re.search(r'height="(\d+)"', tag).group(1))
            heights[row] = max(heights.get(row, 0), h)
            return cell[:csz.start()] + tag + cell[csz.end():]

        new_tbl = re.sub(r"<hp:tc\b[\s\S]*?</hp:tc>", fix_cell, tbl)
        if sz:
            new_sz = _attr(sz.group(0), "height", sum(heights.values()))
            new_tbl = new_tbl.replace(sz.group(0), new_sz, 1)
        return section[:start] + new_tbl + section[end:], True
    return section, False


def postfix_signin(path: Path, inputs: SigninInputs) -> bool:
    """HWPX 서명부 표 후처리(행 높이·열 너비). 표를 못 찾으면 False(파일은 그대로)."""
    weights = [c.weight for c in columns(inputs)]
    row_h = round(inputs.row_height_mm * HWP_UNIT_PER_MM)
    with zipfile.ZipFile(path) as zin:
        infos = zin.infolist()
        files = {i.filename: zin.read(i.filename) for i in infos}
    done = False
    for name in sorted(n for n in files if re.match(r"^Contents/section\d+\.xml$", n)):
        sec, ok = fix_table(files[name].decode("utf-8"), weights=weights, row_h=row_h)
        if ok:
            files[name] = sec.encode("utf-8")
            done = True
            break
    if not done:
        return False
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w") as z:
        if "mimetype" in files:
            z.writestr(zipfile.ZipInfo("mimetype"), files["mimetype"], compress_type=zipfile.ZIP_STORED)
        for info in infos:
            n = info.filename
            if n == "mimetype":
                continue
            zi = zipfile.ZipInfo(n, date_time=info.date_time)
            zi.external_attr = info.external_attr
            z.writestr(zi, files[n], compress_type=zipfile.ZIP_STORED if n.endswith("/") else zipfile.ZIP_DEFLATED)
    tmp.replace(path)
    return True


def build_hwpx(event: Event, people: list[Attendee], inputs: SigninInputs, out: Path, *,
               node_path: str | None = None, kordoc=None, font: str = "신명조") -> list[str]:
    """서명부 HWPX. 경고 목록을 돌려준다. kordoc이 없으면 ExporterError."""
    from app.exporter import markdown as mdprep
    from app.exporter.kordoc import ExporterError, Kordoc, build_generate_options
    from app.exporter.postfix import postfix_hwpx

    k = kordoc or Kordoc.locate(node_path)
    md = build_markdown(event, people, inputs)
    # 서체는 2단계 기본(decisions.md 5장 신명조)과 같게 둔다. 화면 PDF는 HTML 경로(학교 서체)
    opts = build_generate_options(preset="보고서", font=font, end_mark=False)
    res = k.generate(mdprep.prepare_for_kordoc(md), out, opts)
    rep = postfix_hwpx(out, title=title(event), right_align=False, page_breaks=False)
    warnings = list(res.warnings) + list(rep.warnings)
    if not postfix_signin(out, inputs):
        warnings.append("서명부 표를 찾지 못해 행 높이·열 너비를 고치지 못했습니다.")
    issues = k.validate(out)
    if issues:
        out.unlink(missing_ok=True)
        raise ExporterError("만든 서명부 HWPX가 구조 검증을 통과하지 못했습니다: " + "; ".join(issues[:3]))
    return warnings
