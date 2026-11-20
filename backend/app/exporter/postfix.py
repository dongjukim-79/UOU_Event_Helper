"""kordoc이 만든 HWPX의 후처리(docs/stage2-design.md 5-1).

kordoc만으로는 안 되는 것을 메운다(실측: 4.24.x는 `---:`·HTML align을 무시하고, 쪽 나눔 문법이 없다).

1. 숫자 칸 오른쪽 정렬 — 표마다 '금액 열'(금액 칸이 있고, 그중 천 단위 쉼표나 4자리 이상 숫자가 있으며,
   머리행·합계 행을 뺀 칸이 모두 금액이거나 비었거나 합계·소계 같은 이름인 열)을 찾아, 그 열의 금액 칸 문단 모양을
   복제해 `align=RIGHT`로 바꾼 새 paraPr로 돌린다. 연번·수량처럼 작은 수만 든 열은 가운데 그대로 둔다.
   금액 칸: '360,000'·'200,000원'·'12천원'·'금1,080,000원(금일백팔만원)'(I 단위 money_hangul.in_tables).
2. 〔쪽나눔〕 — 그 글만 든 본문 문단을 지우고 다음 본문 문단에 `pageBreak="1"`을 단다.
3. 메타데이터 정리 — content.hpf의 제목을 이 문서 제목으로, 작성자·날짜 류를 비운다(견본에서 넘어온 값 제거, 4-3).
   미리보기 그림은 지우고 미리보기 글(PrvText)은 본문에서 다시 만든다(원고 이스케이프·`**`가 남지 않게).

XML은 문자열로 다룬다. ElementTree로 다시 쓰면 이름공간 접두어가 바뀌어 한글이 거부할 수 있다.
"""
from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.exporter.markdown import DATE_GUARD, PAGE_BREAK

# 금액 칸: 숫자, 또는 '금' + 숫자, 단위(원·천원·만원·백만원), 괄호 덧말('(금일백팔만원)', '(부가세 포함)')
_MONEY = re.compile(
    r"^(?:금\s*)?(?P<num>[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?:백만원|천원|만원|원)?\s*(?:\([^()]*\))?$"
)
_BIG = re.compile(r",|\d{4,}")
_TOTAL_LABELS = re.compile(r"^(?:합\s*계|소\s*계|총\s*계|계|총\s*액)$")
_SECTION = re.compile(r"^Contents/section\d+\.xml$")


@dataclass
class PostfixReport:
    right_aligned_cells: int = 0
    new_para_props: int = 0
    page_breaks: int = 0
    metadata_cleaned: bool = False
    warnings: list[str] = field(default_factory=list)


# ---- 공통: 문단·셀 경계 찾기 ----------------------------------------------------------

def _spans(xml: str, tag: str) -> list[tuple[int, int, int]]:
    """`<tag …>…</tag>` 구간 (시작, 끝, 깊이). 같은 태그가 안에 겹쳐 들어가도(표 안 문단) 짝을 맞춘다."""
    open_re = re.compile(r"<%s(?=[\s>/])" % re.escape(tag))
    close = "</%s>" % tag
    tokens: list[tuple[int, str]] = []
    for m in open_re.finditer(xml):
        end = xml.index(">", m.start())
        if xml[end - 1] == "/":          # 빈 요소 <tag …/>
            tokens.append((m.start(), "self"))
            tokens.append((end + 1, "selfend"))
        else:
            tokens.append((m.start(), "open"))
    for m in re.finditer(re.escape(close), xml):
        tokens.append((m.end(), "close"))
    tokens.sort()
    stack: list[int] = []
    out: list[tuple[int, int, int]] = []
    for pos, kind in tokens:
        if kind == "open":
            stack.append(pos)
        elif kind == "close" and stack:
            start = stack.pop()
            out.append((start, pos, len(stack)))
        elif kind == "self":
            stack.append(pos)
        elif kind == "selfend" and stack:
            start = stack.pop()
            out.append((start, pos, len(stack)))
    out.sort()
    return out


def _text(fragment: str) -> str:
    s = re.sub(r"<hp:(?:nbSpace|fwSpace)\b[^>]*/>", " ", fragment)
    s = re.sub(r"<hp:tab\b[^>]*/>", "\t", s)
    return html.unescape("".join(re.findall(r"<hp:t(?:\s[^>]*)?>([^<]*)</hp:t>", s)))


# ---- 1) 숫자 칸 오른쪽 정렬 -------------------------------------------------------------

class _ParaProps:
    """header.xml의 paraPr 복제기(같은 원본은 한 번만 복제)."""

    def __init__(self, header: str):
        self.header = header
        self.clones: dict[str, str] = {}
        ids = [int(x) for x in re.findall(r'<hh:paraPr id="(\d+)"', header)]
        self.next_id = (max(ids) + 1) if ids else 0

    def right(self, pid: str) -> str | None:
        if pid in self.clones:
            return self.clones[pid]
        m = re.search(r'<hh:paraPr id="%s"[\s\S]*?</hh:paraPr>' % re.escape(pid), self.header)
        if not m:
            return None
        src = m.group(0)
        if re.search(r'<hh:align horizontal="RIGHT"', src):
            self.clones[pid] = pid
            return pid
        new = str(self.next_id)
        self.next_id += 1
        xml = src.replace('id="%s"' % pid, 'id="%s"' % new, 1)
        xml, n = re.subn(r'(<hh:align horizontal=")\w+(")', r"\1RIGHT\2", xml, count=1)
        if n == 0:
            return None
        self.header = self.header.replace("</hh:paraProperties>", xml + "</hh:paraProperties>", 1)
        self.header = re.sub(
            r'<hh:paraProperties itemCnt="(\d+)">',
            lambda mm: '<hh:paraProperties itemCnt="%d">' % (int(mm.group(1)) + 1),
            self.header, count=1,
        )
        self.clones[pid] = new
        return new


def _cells(tbl: str) -> list[tuple[int, int, int, int, str]]:
    """표 안 맨 바깥 셀들: (시작, 끝, 행, 열, 글). 겹친 표의 셀은 그 표가 따로 처리한다."""
    spans = _spans(tbl, "hp:tc")
    if not spans:
        return []
    base = min(d for _, _, d in spans)
    out = []
    for s, e, d in spans:
        if d != base:
            continue
        frag = tbl[s:e]
        addr = re.search(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"', frag)
        if not addr:
            continue
        out.append((s, e, int(addr.group(2)), int(addr.group(1)), _text(frag).strip()))
    return out


def _is_money(t: str) -> bool:
    return bool(_MONEY.match(t))


def _money_columns(cells: list[tuple[int, int, int, int, str]]) -> set[int]:
    cols: dict[int, list[tuple[int, str]]] = {}
    for _, _, r, c, t in cells:
        cols.setdefault(c, []).append((r, t))
    first_row = min((r for _, _, r, _, _ in cells), default=0)
    # 합계·소계 행: 이름 칸이 있는 행. 그 행 칸은 판정에서 빼고(덧말이 붙어도 열을 버리지 않게) 정렬만 한다
    total_rows = {r for _, _, r, _, t in cells if _TOTAL_LABELS.match(t)}
    money: set[int] = set()
    for c, items in cols.items():
        body = [t for r, t in items if r != first_row and r not in total_rows]
        totals = [t for r, t in items if r in total_rows]
        amounts = [t for t in body + totals if _is_money(t)]
        if not amounts or not any(_BIG.search(_MONEY.match(t).group("num")) for t in amounts):
            continue
        if all(not t or _is_money(t) or _TOTAL_LABELS.match(t) for t in body):
            money.add(c)
    return money


def right_align_numbers(section: str, props: _ParaProps) -> tuple[str, int]:
    changed = 0
    tables = _spans(section, "hp:tbl")
    # 안쪽 표부터 고쳐야 바깥 표의 위치가 덜 흔들린다 → 뒤에서부터 바꾼다
    edits: list[tuple[int, int, str]] = []
    for s, e, _d in tables:
        tbl = section[s:e]
        cells = _cells(tbl)
        money = _money_columns(cells)
        if not money:
            continue
        new_tbl = tbl
        for cs, ce, r, c, t in sorted(cells, reverse=True):
            if c not in money or not _is_money(t):
                continue
            cell = new_tbl[cs:ce]

            def swap(m: re.Match[str]) -> str:
                nid = props.right(m.group(1))
                return 'paraPrIDRef="%s"' % (nid or m.group(1))

            cell2 = re.sub(r'paraPrIDRef="(\d+)"', swap, cell)
            if cell2 != cell:
                changed += 1
                new_tbl = new_tbl[:cs] + cell2 + new_tbl[ce:]
        if new_tbl != tbl:
            edits.append((s, e, new_tbl))
    # 겹친 표는 바깥 표 편집에 안쪽 변경이 포함되지 않을 수 있으니, 바깥(가장 얕은) 표만 적용하지 않고
    # 서로 겹치지 않는 편집만 뒤에서부터 적용한다(겹치면 안쪽 편집을 우선).
    applied_until = len(section) + 1
    for s, e, new in sorted(edits, key=lambda x: (x[0], -x[1]), reverse=True):
        if e > applied_until:
            continue
        section = section[:s] + new + section[e:]
        applied_until = s
    return section, changed


# ---- 2) 쪽 나눔 ------------------------------------------------------------------------

def apply_page_breaks(section: str) -> tuple[str, int, list[str]]:
    warnings: list[str] = []
    count = 0
    while True:
        paras = [(s, e) for s, e, d in _spans(section, "hp:p") if d == 0]
        target = None
        for i, (s, e) in enumerate(paras):
            if _text(section[s:e]).strip() == PAGE_BREAK:
                target = i
                break
        if target is None:
            break
        s, e = paras[target]
        frag = section[s:e]
        nxt = paras[target + 1] if target + 1 < len(paras) else None
        if "<hp:secPr" in frag or "<hp:ctrl" in frag:
            # 구역 정의가 든 첫 문단은 지우지 않고 글만 비운다
            new_frag = frag.replace(PAGE_BREAK, "")
        else:
            new_frag = ""
            # 문단 앞 공백(줄바꿈·들여쓰기)도 함께 지운다
            while s > 0 and section[s - 1] in " \t\r\n":
                s -= 1
        if nxt is None:
            warnings.append("문서 끝의 〔쪽나눔〕은 뒤에 내용이 없어 지웠습니다.")
            section = section[:s] + new_frag + section[e:]
            continue
        ns, ne = nxt
        head_end = section.index(">", ns)
        head = section[ns:head_end]
        if "pageBreak=" in head:
            head2 = re.sub(r'pageBreak="\d"', 'pageBreak="1"', head)
        else:
            head2 = head.replace("<hp:p", '<hp:p pageBreak="1"', 1)
        section = section[:ns] + head2 + section[head_end:]
        section = section[:s] + new_frag + section[e:]
        count += 1
    return section, count, warnings


# ---- 3) 메타데이터 ---------------------------------------------------------------------

_CLEAR_META = ("creator", "lastsaveby", "CreatedDate", "ModifiedDate", "date", "description", "subject", "keyword")


def clean_metadata(hpf: str, title: str) -> str:
    t = html.escape(title, quote=False)
    if re.search(r"<opf:title\s*/>|<opf:title>[\s\S]*?</opf:title>", hpf):
        hpf = re.sub(r"<opf:title\s*/>|<opf:title>[\s\S]*?</opf:title>", "<opf:title>%s</opf:title>" % t, hpf, count=1)
    elif "<opf:metadata>" in hpf:
        hpf = hpf.replace("<opf:metadata>", "<opf:metadata><opf:title>%s</opf:title>" % t, 1)
    for name in _CLEAR_META:
        hpf = re.sub(r'(<opf:meta name="%s"[^>]*?)>[\s\S]*?</opf:meta>' % name, r"\1/>", hpf)
    # 미리보기 그림 참조 제거
    hpf = re.sub(r'\s*<opf:item [^>]*href="Preview/PrvImage[^"]*"[^>]*/>', "", hpf)
    return hpf


def _preview_text(sections: list[str]) -> str:
    lines: list[str] = []
    for sec in sections:
        for s, e, d in _spans(sec, "hp:p"):
            if d != 0:
                continue
            t = _text(sec[s:e]).strip()
            if t:
                lines.append(t)
    return "\r\n".join(lines)[:1024]


# ---- 묶음 -----------------------------------------------------------------------------

def postfix_hwpx(src: Path, dst: Path | None = None, *, title: str = "",
                 right_align: bool = True, page_breaks: bool = True, metadata: bool = True) -> PostfixReport:
    """src HWPX를 고쳐 dst(없으면 src 자리)에 쓴다."""
    report = PostfixReport()
    with zipfile.ZipFile(src) as zin:
        infos = zin.infolist()
        files = {i.filename: zin.read(i.filename) for i in infos}
    header = files.get("Contents/header.xml", b"").decode("utf-8")
    props = _ParaProps(header)
    sec_names = sorted((n for n in files if _SECTION.match(n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    sections: list[str] = []
    for name in sec_names:
        # 날짜 줄 표지 글자(markdown.DATE_GUARD)는 옵션과 관계없이 늘 지운다
        sec = files[name].decode("utf-8").replace(DATE_GUARD, "")
        if right_align:
            sec, n = right_align_numbers(sec, props)
            report.right_aligned_cells += n
        if page_breaks:
            sec, n, w = apply_page_breaks(sec)
            report.page_breaks += n
            report.warnings += w
        files[name] = sec.encode("utf-8")
        sections.append(sec)
    report.new_para_props = sum(1 for k, v in props.clones.items() if k != v)
    if props.header != header:
        files["Contents/header.xml"] = props.header.encode("utf-8")
    if metadata:
        if "Contents/content.hpf" in files:
            files["Contents/content.hpf"] = clean_metadata(files["Contents/content.hpf"].decode("utf-8"), title).encode("utf-8")
        for name in [n for n in files if n.startswith("Preview/PrvImage")]:
            del files[name]
        if "META-INF/manifest.xml" in files:
            mf = files["META-INF/manifest.xml"].decode("utf-8")
            mf = re.sub(r'\s*<odf:file-entry [^>]*full-path="Preview/PrvImage[^"]*"[^>]*/>', "", mf)
            files["META-INF/manifest.xml"] = mf.encode("utf-8")
        if "Preview/PrvText.txt" in files:
            files["Preview/PrvText.txt"] = _preview_text(sections).encode("utf-8")
        report.metadata_cleaned = True

    out = dst or src
    tmp = out.with_name(out.name + ".tmp")
    with zipfile.ZipFile(tmp, "w") as z:
        # mimetype은 맨 앞, 압축하지 않는다(HWPX/OCF 규칙)
        if "mimetype" in files:
            z.writestr(zipfile.ZipInfo("mimetype"), files["mimetype"], compress_type=zipfile.ZIP_STORED)
        for info in infos:
            n = info.filename
            if n == "mimetype" or n not in files:
                continue
            zi = zipfile.ZipInfo(n, date_time=info.date_time)
            zi.external_attr = info.external_attr
            ctype = zipfile.ZIP_STORED if n.endswith("/") else zipfile.ZIP_DEFLATED
            z.writestr(zi, files[n], compress_type=ctype)
    tmp.replace(out)
    return report
