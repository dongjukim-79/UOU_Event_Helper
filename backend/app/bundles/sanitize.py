"""견본 HWPX 정제 — 서식만 남기고 본문·작성자 메타데이터를 지운다(docs/stage2-design.md 4-3).

실제 결재 문서를 견본으로 올리면 본문(실명·전화·내선)과 작성자 정보가 묶음에 남아 zip으로 동료에게
퍼지고, kordoc `--template`은 견본의 content.hpf 메타데이터를 결과 HWPX에 그대로 옮긴다. 그래서
정제본만 저장한다. 남기는 것은 서식(header.xml의 글꼴·문단·여백, 본문 문단·표의 서식 참조)이다.

본문 글자는 지우지 않고 가린다(글자 → ○, 숫자 → 0). 문단·표 구조와 항목 기호(□ ○ - ※ 1. 가. …)는
그대로 두어야 kordoc이 단계별 서식을 배울 수 있기 때문이다. kordoc 자체의 maskedTemplate과 같은 규칙이다.

방식:
- XML을 낱말 단위(태그·글·주석·CDATA·처리 지시)로 끊어 다시 쓴다. ElementTree로 다시 직렬화하면
  이름공간 접두어(hp:·hh:)와 선언 위치가 바뀌어 견본 서식이 바이트 단위로 달라지므로, 바꾼 토큰만 고친다.
- 본문(section·masterpage)은 접두어와 상관없이 **모든 글 노드**(hp:t, 수식 hp:script, 필드 값 등)를 가리고,
  글을 담는 속성(name·text·composeText…)을 가리며, 경로·명령 속성은 비운다. 주석·CDATA·처리 지시는 지운다.
- header.xml은 변경 추적 작성자·연결 문서 경로를 비운다. settings.xml은 고정된 최소 내용으로 바꾼다.
- 저장 전 잔여 검사(leftover_texts)는 정제와 **독립된 방식**(ElementTree로 모든 글·속성값을 훑음)으로 한다.

Node 없이 돌아가는 순수 파이썬이다(시험·등록 모두 kordoc이 없어도 정제는 된다).
"""
from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

MIMETYPE = "application/hwp+zip"

# 압축 폭탄·이상한 파일 막기
MAX_ENTRIES = 2000
MAX_TOTAL_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ENTRY_UNCOMPRESSED = 100 * 1024 * 1024

# 정제본에 남기는 파일. 나머지(BinData·미리보기 이미지·Scripts·변경 기록 등)는 모두 버린다.
_KEEP = re.compile(
    r"^(?:mimetype|version\.xml|settings\.xml"
    r"|META-INF/(?:container\.xml|container\.rdf|manifest\.xml)"
    r"|Contents/(?:content\.hpf|header\.xml|section\d{1,4}\.xml|masterpage\d{0,4}\.xml)"
    r"|Preview/PrvText\.txt)$"
)
_TEXT_PARTS = re.compile(r"^Contents/(?:section\d{1,4}|masterpage\d{0,4})\.xml$")

# kordoc maskText와 같은 원칙: 서식 판단에 쓰이는 낱말·기호는 남긴다.
_KEEP_WORDS = re.compile(
    r"(목\s*차|차\s*례|참\s*고|별\s*첨|붙\s*임|합\s*계|총\s*계|소\s*계|구\s*분|끝\s*\."
    r"|담당관|담당자|담당|주무관|과장|팀장|국장|실장|본부장|센터장|소장|부장|계장)"
)
_KEEP_CHARS = set("ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ□■○●ㅇ◦❍ㆍ※☎")
_MASK = "○"

# 본문에서 통째로 지우는 요소(접두어 무시, 로컬 이름 기준):
# 머리말·꼬리말·그림·OLE·차트·동영상(원본 파일 참조)·도형 설명(원본 그림 파일 이름)·메모·숨은 설명
_DROP_ELEMENTS = frozenset({"header", "footer", "pic", "ole", "chart", "video", "shapeComment", "memo",
                            "hiddenComment"})
# 글을 담는 속성 — 가린다(구조 판단에 쓰일 수 있어 글자 수는 남김)
_MASK_ATTRS = frozenset({"name", "text", "composeText", "title", "alt", "author", "description",
                         "subText", "mainText"})
# 경로·명령·주소를 담는 속성 — 비운다
_BLANK_ATTRS = frozenset({"path", "href", "command", "src", "url", "linkPath", "fileName", "filename"})
# 속성 이름이 고정 낱말인 매개변수 요소(hp:stringParam name="Command" 등) — name은 그대로 둔다
_PARAM_SUFFIX = "Param"
# kordoc이 서식 역할 표시로 쓰는 이름(hp:tc name="__kordoc_h1" 등) — 역할 판정에 쓰이므로 남긴다
_KORDOC_NAME = re.compile(r"^__kordoc_[A-Za-z0-9_]{1,40}$")

# header.xml에서 고치는 속성: (요소, 속성) → 처리
_HEADER_BLANK = {("trackChangeAuthor", "name"), ("linkinfo", "path"), ("trackChange", "author")}
_HEADER_DATE = {("trackChange", "date")}

# 잔여 검사에서 한글·영문이 남아 있어도 되는 (요소, 속성) — 서식 이름이다
_ATTR_OK = {("font", "face"), ("substFont", "face"), ("style", "name"), ("style", "engName"),
            ("bullet", "char"), ("meta", "name"), ("meta", "content"),
            ("item", "href")}   # content.hpf의 꾸러미 안 경로
# 잔여 검사에서 글이 남아 있어도 되는 요소 — 번호 형식(^1. 등)과 언어 코드
_TEXT_OK = {"paraHead", "language"}

_SETTINGS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
    '<ha:HWPApplicationSetting xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">'
    '<ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/></ha:HWPApplicationSetting>'
)

# XML 낱말: 주석 | CDATA | 처리 지시 | 선언(<!…>) | 태그(따옴표 안 '>' 허용) | 글
_TOKEN = re.compile(
    r"<!--[\s\S]*?-->|<!\[CDATA\[[\s\S]*?\]\]>|<\?[\s\S]*?\?>|<![^>]*>"
    r"|<(?:\"[^\"]*\"|'[^']*'|[^'\">])*>|[^<]+"
)
_TAG = re.compile(r"^<(/?)([^\s/>]+)([\s\S]*?)(/?)>$")
_ATTR = re.compile(r"""([^\s=/>]+)(\s*=\s*)(?:"([^"]*)"|'([^']*)')""")
_ENTITY = re.compile(r"(&(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);)")

# 경로·전자우편·전화 꼴(잔여 검사)
_PII = re.compile(
    r"(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\|/(?:Users|home)/|[\w.+-]+@[\w-]+\.[\w.]+"
    r"|(?=[\d-]*[1-9])\d{2,4}-\d{3,4}-\d{4}"
)

_CORRUPT = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError)


class SanitizeError(ValueError):
    """정제할 수 없는 파일. 한국어 메시지를 담는다."""


@dataclass
class SanitizeResult:
    data: bytes
    dropped: list[str] = field(default_factory=list)       # 버린 파일 경로
    removed_elements: dict[str, int] = field(default_factory=dict)   # 지운 요소 이름 → 개수
    masked_texts: int = 0                                  # 가린 글 조각 수


def mask_text(text: str) -> str:
    """글자는 ○, 숫자는 0으로. 항목 기호·로마 숫자·'붙임'·'합계' 같은 서식 낱말은 남긴다."""
    parts = _KEEP_WORDS.split(text)
    out = []
    for i, part in enumerate(parts):
        if i % 2:
            out.append(part)
            continue
        buf = []
        for ch in part:
            if ch in _KEEP_CHARS:
                buf.append(ch)
            elif ch.isdigit():
                buf.append("0")
            elif ch.isalpha():
                buf.append(_MASK)
            else:
                buf.append(ch)
        out.append("".join(buf))
    return "".join(out)


def _mask_entities(s: str) -> str:
    # &amp; 같은 엔티티는 그대로 두고 나머지만 가린다(엔티티 이름을 ○로 바꾸면 XML이 깨진다)
    return "".join(p if p.startswith("&") and p.endswith(";") else mask_text(p) for p in _ENTITY.split(s))


def _local(name: str) -> str:
    return name.rsplit(":", 1)[-1]


def read_member(zf: zipfile.ZipFile, name: str) -> bytes:
    """zip 항목 읽기. 손상(CRC·deflate 오류)은 SanitizeError로 바꾼다."""
    try:
        return zf.read(name)
    except _CORRUPT as e:
        raise SanitizeError(f"HWPX 파일이 손상되었습니다({name[:60]}을 풀 수 없음).") from e


# ---- 다시 쓰기 --------------------------------------------------------------------

class _Rewriter:
    """XML 한 파일을 낱말 단위로 다시 쓴다. mode: body | header | hpf | other."""

    def __init__(self, mode: str):
        self.mode = mode
        self.removed: dict[str, int] = {}
        self.masked = 0
        self.stack: list[str] = []

    def _count(self, key: str) -> None:
        self.removed[key] = self.removed.get(key, 0) + 1

    def _attr_value(self, elem: str, attr: str, value: str) -> str:
        if self.mode == "body":
            if attr in _BLANK_ATTRS:
                return ""
            if attr in _MASK_ATTRS and not (attr == "name" and (elem.endswith(_PARAM_SUFFIX)
                                                                 or _KORDOC_NAME.match(value))):
                return _mask_entities(value)
        elif self.mode == "header":
            if (elem, attr) in _HEADER_BLANK:
                return ""
            if (elem, attr) in _HEADER_DATE:
                return re.sub(r"\d", "0", value)
            if (elem, attr) not in _ATTR_OK and attr in _BLANK_ATTRS:
                return ""
            if (elem, attr) not in _ATTR_OK and attr in _MASK_ATTRS:
                return _mask_entities(value)
        elif self.mode == "hpf":
            if elem == "meta" and attr == "content":
                return "text"   # 한글은 content="text"로 형식만 적는다. 값이 여기 들어 있어도 지운다
            if elem == "title" or (attr in _MASK_ATTRS and (elem, attr) not in _ATTR_OK):
                return ""
        return value

    def _rewrite_tag(self, tok: str) -> tuple[str, str, bool, bool]:
        """(새 태그, 로컬 이름, 닫는 태그인가, 스스로 닫는가)"""
        m = _TAG.match(tok)
        if not m:
            raise SanitizeError("XML 태그를 읽지 못했습니다")
        closing, qname, rest, selfclose = m.group(1) == "/", m.group(2), m.group(3), m.group(4) == "/"
        elem = _local(qname)
        if closing:
            return tok, elem, True, False
        changed = False

        def attr(am: re.Match) -> str:
            nonlocal changed
            name = am.group(1)
            raw = am.group(3) if am.group(3) is not None else am.group(4)
            if name.startswith("xmlns"):
                return am.group(0)
            new = self._attr_value(elem, _local(name), raw)
            if new == raw:
                return am.group(0)
            changed = True
            # 원문 값은 이미 이스케이프된 XML이다. 작은따옴표로 싼 값의 큰따옴표만 바꾼다
            return f'{name}{am.group(2)}"{new.replace(chr(34), "&quot;")}"'

        new_rest = _ATTR.sub(attr, rest)
        if not changed:
            return tok, elem, False, selfclose
        return f"<{qname}{new_rest}{'/' if selfclose else ''}>", elem, False, selfclose

    def _text(self, raw: str) -> str:
        """글 노드(엔티티 그대로인 원문)를 처리한다."""
        if not raw.strip():
            return raw
        parent = self.stack[-1] if self.stack else ""
        if self.mode == "body":
            if raw.strip() in ("true", "false"):
                return raw
            new = _mask_entities(raw)
            if new != raw:
                self.masked += 1
            return new
        if self.mode == "header":
            return raw if parent in _TEXT_OK else _mask_entities(raw)
        if self.mode == "hpf":
            return raw if parent in _TEXT_OK else ""
        return raw

    def run(self, xml: str) -> str:
        out: list[str] = []
        skip = 0            # 지우는 요소 안 깊이
        first = True
        for tok in _TOKEN.findall(xml):
            if tok.startswith("<!--"):
                if not skip:
                    self._count("comment")
                continue
            if tok.startswith("<![CDATA["):
                if skip:
                    continue
                self._count("cdata")
                inner = tok[9:-3]
                out.append(self._text(inner.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")))
                first = False
                continue
            if tok.startswith("<?"):
                if first and tok.startswith("<?xml") and not out:
                    out.append(tok)
                elif not skip:
                    self._count("pi")
                continue
            if tok.startswith("<!"):
                raise SanitizeError("허용하지 않는 XML 선언(DOCTYPE)이 있습니다")
            first = False
            if tok.startswith("<"):
                new, elem, closing, selfclose = self._rewrite_tag(tok)
                if skip:
                    if closing:
                        skip -= 1
                    elif not selfclose:
                        skip += 1
                    continue
                if not closing and self.mode == "body" and elem in _DROP_ELEMENTS:
                    self._count(elem)
                    if not selfclose:
                        skip = 1
                    continue
                if closing:
                    if self.stack:
                        self.stack.pop()
                elif not selfclose:
                    self.stack.append(elem)
                out.append(new)
                continue
            if not skip:
                out.append(self._text(tok))
        return "".join(out)


_EMPTY_CTRL = re.compile(r"<([\w.-]+:)?ctrl>\s*</\1ctrl>|<(?:[\w.-]+:)?ctrl/>")
_EMPTY_PAIR = re.compile(r"<([\w.:-]+)((?:\s[^<>]*)?)>\s*</\1>")


def _scrub_hpf(hpf: str, dropped: set[str]) -> str:
    rw = _Rewriter("hpf")
    hpf = rw.run(hpf)
    # 비운 메타데이터 요소는 빈 요소로 줄인다(<opf:title/> 꼴)
    hpf = _EMPTY_PAIR.sub(lambda m: f"<{m.group(1)}{m.group(2).rstrip()}/>", hpf)
    # 버린 파일을 가리키는 항목과 그 itemref를 뺀다
    removed_ids: list[str] = []

    def item(m: re.Match) -> str:
        tag = m.group(0)
        href = re.search(r'\bhref="([^"]*)"', tag)
        if href and href.group(1) in dropped:
            iid = re.search(r'\bid="([^"]*)"', tag)
            if iid:
                removed_ids.append(iid.group(1))
            return ""
        return tag

    hpf = re.sub(r"<(?:[\w.-]+:)?item\b[^>]*?(?:/>|>[^<]*</(?:[\w.-]+:)?item>)", item, hpf)
    for iid in removed_ids:
        hpf = re.sub(rf'<(?:[\w.-]+:)?itemref\b[^>]*?\bidref="{re.escape(iid)}"[^>]*?/>', "", hpf)
    return hpf


def _scrub_odf_manifest(xml: str, dropped: set[str]) -> str:
    xml = _Rewriter("other").run(xml)

    def entry(m: re.Match) -> str:
        path = re.search(r'full-path="([^"]*)"', m.group(0))
        return "" if path and path.group(1) in dropped else m.group(0)

    return re.sub(r"<(?:[\w.-]+:)?file-entry\b[^>]*?(?:/>|>[\s\S]*?</(?:[\w.-]+:)?file-entry>)", entry, xml)


def _check_xml(name: str, text: str) -> None:
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise SanitizeError(f"견본 안 {name}에 허용하지 않는 XML 선언(DOCTYPE)이 있습니다")
    try:
        ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as e:
        raise SanitizeError(f"견본 안 {name}을 읽지 못했습니다(XML 오류: {e})") from e


def _safe_name(name: str) -> bool:
    return not (name.startswith(("/", "\\")) or "\\" in name or ".." in name.split("/") or ":" in name)


def open_hwpx(data: bytes) -> zipfile.ZipFile:
    """HWPX(zip)인지 확인하고 연다. 압축 폭탄·경로 이상은 거부한다."""
    if data[:4] != b"PK\x03\x04":
        raise SanitizeError("HWPX 파일이 아닙니다. 한글에서 HWPX(.hwpx)로 저장한 파일을 올리세요.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except _CORRUPT as e:
        raise SanitizeError("HWPX 파일이 손상되었습니다(압축을 풀 수 없음).") from e
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise SanitizeError("HWPX 안 파일이 너무 많습니다.")
    total = 0
    for info in infos:
        if not _safe_name(info.filename):
            raise SanitizeError(f"HWPX 안 경로가 올바르지 않습니다: {info.filename[:80]}")
        if info.file_size > MAX_ENTRY_UNCOMPRESSED:
            raise SanitizeError("HWPX 안 파일 하나가 너무 큽니다.")
        total += info.file_size
    if total > MAX_TOTAL_UNCOMPRESSED:
        raise SanitizeError("HWPX를 풀면 너무 큽니다.")
    try:
        mt = read_member(zf, "mimetype").decode("ascii", "replace").strip()
    except KeyError as e:
        raise SanitizeError("HWPX 파일이 아닙니다(mimetype 없음).") from e
    if mt != MIMETYPE:
        raise SanitizeError(f"HWPX 파일이 아닙니다(mimetype: {mt[:40]}).")
    if "Contents/section0.xml" not in zf.namelist():
        raise SanitizeError("HWPX 본문(Contents/section0.xml)이 없습니다.")
    return zf


def sanitize_hwpx(data: bytes) -> SanitizeResult:
    """견본 HWPX를 정제한다. 결과는 새 zip 바이트. 여러 번 돌려도 같은 결과다."""
    zf = open_hwpx(data)
    names = [i.filename for i in zf.infolist() if not i.is_dir()]
    dropped = {n for n in names if not _KEEP.match(n)}
    removed: dict[str, int] = {}
    masked = 0
    out_files: dict[str, bytes] = {}

    for name in names:
        if name in dropped or name == "mimetype":
            continue
        raw = read_member(zf, name)
        if name == "Preview/PrvText.txt":
            out_files[name] = b""
            continue
        if name == "settings.xml":
            out_files[name] = _SETTINGS_XML.encode("utf-8")   # 허용한 최소 내용만(커서 위치 0)
            continue
        if not name.endswith((".xml", ".hpf", ".rdf")):
            out_files[name] = raw
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as e:
            raise SanitizeError(f"견본 안 {name}의 글자 인코딩을 읽지 못했습니다.") from e
        _check_xml(name, text)
        if _TEXT_PARTS.match(name):
            rw = _Rewriter("body")
            text = rw.run(text)
            text = _EMPTY_CTRL.sub("", text)
            masked += rw.masked
            for k, v in rw.removed.items():
                removed[k] = removed.get(k, 0) + v
        elif name == "Contents/content.hpf":
            text = _scrub_hpf(text, dropped)
        elif name == "META-INF/manifest.xml":
            text = _scrub_odf_manifest(text, dropped)
        elif name == "Contents/header.xml":
            text = _Rewriter("header").run(text)
        else:
            text = _Rewriter("other").run(text)
        _check_xml(name, text)
        out_files[name] = text.encode("utf-8")

    buf = io.BytesIO()
    fixed = (1980, 1, 1, 0, 0, 0)   # 시각도 남기지 않는다
    with zipfile.ZipFile(buf, "w") as out:
        # HWPX 규칙: mimetype이 맨 앞, 압축하지 않음
        out.writestr(zipfile.ZipInfo("mimetype", fixed), MIMETYPE, compress_type=zipfile.ZIP_STORED)
        for name in sorted(out_files):
            out.writestr(zipfile.ZipInfo(name, fixed), out_files[name], compress_type=zipfile.ZIP_DEFLATED)
    return SanitizeResult(data=buf.getvalue(), dropped=sorted(dropped), removed_elements=removed,
                          masked_texts=masked)


# ---- 읽기·잔여 검사(정제와 독립: ElementTree로 훑음) --------------------------------

def _parse(name: str, raw: bytes) -> ET.Element:
    text = raw.decode("utf-8", "replace")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise SanitizeError(f"견본 안 {name}에 허용하지 않는 XML 선언(DOCTYPE)이 있습니다")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as e:
        raise SanitizeError(f"견본 안 {name}을 읽지 못했습니다(XML 오류: {e})") from e


def _tag_local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def visible_texts(data: bytes) -> list[str]:
    """HWPX 안 본문·바탕쪽의 글 조각(t 요소, 접두어 무관). 기안문 꼴 판정·시험에 쓴다."""
    zf = open_hwpx(data)
    out: list[str] = []
    for name in zf.namelist():
        if _TEXT_PARTS.match(name):
            root = _parse(name, read_member(zf, name))
            for el in root.iter():
                if _tag_local(el.tag) == "t":
                    t = "".join(el.itertext()).strip()
                    if t:
                        out.append(t)
    return out


def _has_letters(t: str) -> bool:
    rest = _KEEP_WORDS.sub("", t).replace(_MASK, "")
    return bool(re.search(r"[가-힣ㄱ-ㅎㅏ-ㅣA-Za-z]", rest.replace("ㅇ", "")))


def leftover_texts(data: bytes) -> list[str]:
    """정제 뒤에도 남은 글(본문·속성·주석·CDATA·미리보기). 비어 있어야 정상이다.

    sanitize_hwpx와 다른 방식(ElementTree로 모든 XML 파일의 글·꼬리 글·속성값을 훑음)으로 본다.
    - 글 노드: 한글·영문이 남으면 잔여(번호 형식·언어 코드·true/false는 예외)
    - 속성값: 한글이 남으면 잔여(글꼴·스타일 이름 등 서식 이름은 예외). 글을 담는 속성(name·text…)은 영문도 잔여
    - 어디서든 경로·전자우편·전화 꼴, 주석·CDATA가 남으면 잔여
    """
    zf = open_hwpx(data)
    left: list[str] = []

    def add(where: str, value: str) -> None:
        left.append(f"{where}: {value[:60]}")

    for name in zf.namelist():
        if name == "Preview/PrvText.txt":
            raw = read_member(zf, name)
            if raw.strip():
                add(name, raw.decode("utf-8", "replace"))
            continue
        if not name.endswith((".xml", ".hpf", ".rdf")):
            continue
        raw = read_member(zf, name)
        src = raw.decode("utf-8", "replace")
        if "<!--" in src or "<![CDATA[" in src:
            add(name, "주석 또는 CDATA")
        root = _parse(name, raw)
        for el in root.iter():
            elem = _tag_local(el.tag)
            for is_text, t in ((True, el.text), (False, el.tail)):
                if not t or not t.strip():
                    continue
                if _PII.search(t):
                    add(f"{name} {elem}", t)
                elif is_text and elem in _TEXT_OK:
                    continue
                elif t.strip() in ("true", "false"):
                    continue
                elif _has_letters(t):
                    add(f"{name} {elem}", t)
            for k, v in el.attrib.items():
                attr = _tag_local(k)
                if not v:
                    continue
                if _PII.search(v):
                    add(f"{name} {elem}@{attr}", v)
                    continue
                if (elem, attr) in _ATTR_OK or (attr == "name" and _KORDOC_NAME.match(v)):
                    continue
                if attr == "name" and elem.endswith(_PARAM_SUFFIX):
                    if re.search(r"[가-힣]", v):
                        add(f"{name} {elem}@{attr}", v)
                    continue
                if attr in _MASK_ATTRS or attr in _BLANK_ATTRS:
                    if _has_letters(v):
                        add(f"{name} {elem}@{attr}", v)
                elif re.search(r"[가-힣]", _KEEP_WORDS.sub("", v)):
                    add(f"{name} {elem}@{attr}", v)
    return left
