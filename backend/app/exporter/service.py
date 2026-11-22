"""내보내기 한 건: 현재본 Markdown → HWPX·PDF·전자결재 본문 평문·붙임 1 (docs/stage2-design.md 5-1).

이 모듈은 파일만 만든다. meta.exports 기록·잠금·작업 상태는 산출물 저장소(B)·작업 관리자(C)가 하고,
`to_export_records`로 ExportRecord를 만들어 넘긴다. 양식 묶음(G)에서 견본 경로·official 값·options를 받아 온다.

동기 함수다(자식 프로세스·Playwright 동기 API). 작업 관리자는 `asyncio.to_thread(export_document, …)`로 부른다.
"""
from __future__ import annotations

import os
import re
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from app.contracts import ExportRecord, OfficialHead
from app.exporter import markdown as mdprep
from app.exporter.kordoc import (
    ATTACHMENT_PRESET,
    KORDOC_VERSION,
    OFFICIAL_PRESET,
    PRESET_BY_DOC_KIND,
    PRESET_BY_MODULE,
    ExporterError,
    Kordoc,
    build_generate_options,
    installed_version,
)
from app.exporter.pdf import BrowserInfo, svgs_to_pdf
from app.exporter.postfix import postfix_hwpx

Format = Literal["hwpx", "pdf", "txt"]
Role = Literal["main", "attachment", "approval_body"]

# 전자결재 본문(평문)과 붙임 1을 따로 내는 모듈(3-3·3-4). venue는 '공문' 제목 아래 구획만 본문으로 본다.
OFFICIAL_MODULES = {"coop_letter"}
LETTER_SECTION_MODULES = {"venue"}
ATTACHMENT_BLOCK = "협조"
DEFAULT_ATTACHMENT_TITLE = "부서별 업무 협조 요청 내용"
# 모듈별 기본 붙임 제목(원고에서 붙임 머리를 찾지 못했을 때). venue 골격은 '# 붙임 장비·집기 요청 내용'(번호 없음)
ATTACHMENT_TITLE_BY_MODULE = {"coop_letter": DEFAULT_ATTACHMENT_TITLE, "venue": "장비·집기 요청 내용"}
# 원고 붙임 머리에 번호가 없을 때 쓰는 번호(공문 본문 '붙임  1. …'과 맞춤). venue 골격은 번호 없는 붙임 하나다
ATTACHMENT_NUMBERED_BY_MODULE = {"coop_letter": True, "venue": False}
# 파일 이름 머리: 영문·숫자·한글·_·- 만(경로 구분자·'..' 금지)
_STEM = re.compile(r"^[0-9A-Za-z가-힣_\-]{1,100}$")


@dataclass
class ExportOptions:
    module_id: str
    stem: str                                   # 파일 이름 머리. 예: 'coop_letter_3' → coop_letter_3.hwpx
    doc_kind: str | None = None                 # ModuleManifest.doc_kind
    formats: list[str] = field(default_factory=lambda: ["hwpx", "pdf"])
    template: Path | None = None                # 묶음 kinds/<모듈>.hwpx(정제본). 보고서형에만 쓴다
    attachment_template: Path | None = None     # 붙임 1용 보고서형 견본(없으면 프리셋)
    official: OfficialHead | None = None        # 묶음 official.json(미리보기 두문)
    total_row: str = "bottom"                   # 묶음 options.total_row
    font: str = "신명조"                         # 견본이 없을 때 기본 서체(묶음 options.font_fallback)
    approval_body: str | None = None            # 계획서의 approval_body.md(있으면 평문으로도 냄)
    plaintext: bool | None = None               # None이면 공문 모듈에서만 본문 평문을 냄
    image_dir: Path | None = None               # 7단계: Markdown 그림(![…](파일))을 찾을 폴더 — kordoc --image-dir(P-1)
    title: str | None = None                    # 문서 이름(행사명 + 문서 종류). PDF 제목(탭 제목)에 쓴다.
                                                # None이면 원고 첫 제목, 그것도 없으면 stem
    allow_markers: bool = False                 # 원고 전체 표식 검사를 건너뛴다. 편집 시작용 HWPX(편집기에서 채운다)와
                                                # 편집본 내보내기(본문은 편집본, 표식 검사는 호출자가 편집본·붙임으로)에서.
                                                # 붙임 1·초안 평문처럼 원고에서 실제로 만드는 부분은 그래도 검사한다
    final_markdown: str | None = None           # 편집본을 MD로 다시 읽은 글 — 전자결재 본문 평문을 여기서 만든다
    final_hwpx: Path | None = None              # 화면 편집기에서 고친 편집본(결정 42). 있으면 본문 HWPX는 이 파일을
                                                # 그대로 복사하고 PDF도 이 파일로 그린다. 붙임·평문은 원고에서 만든다


Source = Literal["final", "draft"]

# 편집본에서 전자결재 본문을 뽑지 못해 초안 평문으로 대신 만들었을 때 본문 txt에 붙이는 경고
EDITED_PLAIN_FALLBACK = "고친 문서에서 전자결재 본문을 찾지 못해 AI 초안 문장으로 만들었습니다 — 복사한 글을 확인하세요"


@dataclass
class ExportedFile:
    format: Format
    role: Role
    path: Path
    warnings: list[str] = field(default_factory=list)
    # 무엇에서 만들었나: final=편집본(final_hwpx·final_markdown), draft=원고 MD. None이면 정하지 않음
    # (내보내기 기록의 from_sha256을 편집본 해시로 할지 초안 해시로 할지 이것으로 가른다)
    source: Source | None = None


@dataclass
class ExportResult:
    files: list[ExportedFile]
    kordoc_version: str
    pages_dir: Path | None = None               # 본문 미리보기 SVG 폴더(화면 미리보기용)
    warnings: list[str] = field(default_factory=list)
    # 7단계(docs/stage7-design.md 3-1-8): 본문 PDF 쪽수 = kordoc이 낸 쪽별 SVG 장수. PDF를 내지 않았으면 None
    pages: int | None = None


def _check_stem(stem: str) -> None:
    if not _STEM.match(stem or ""):
        raise ValueError(f"내보내기 파일 이름 머리가 올바르지 않습니다: {stem!r} (영문·숫자·한글·_·-만 쓸 수 있습니다)")


def _attachment_heading(module_id: str, raw_title: str) -> str:
    """붙임 HWPX의 첫 제목. 원고 머리('붙임 1 …'·'붙임 …'·'--- 붙임 1 (별도 파일) ---')에서 번호·덧말을 떼고
    번호가 있던 붙임만 '붙임 1 …'로 쓴다. 머리가 없으면 모듈별 기본 제목."""
    default = ATTACHMENT_TITLE_BY_MODULE.get(module_id, DEFAULT_ATTACHMENT_TITLE)
    numbered = ATTACHMENT_NUMBERED_BY_MODULE.get(module_id, True)
    title = raw_title.strip()
    if title:
        m = re.match(r"^붙임\s*(\d+)?[.\s]*", title)
        if m:
            numbered = m.group(1) is not None
            title = title[m.end():]
        title = re.sub(r"\(?별도\s*파일\)?", "", title).strip(" ()-")
    title = title or default
    return f"붙임 1 {title}" if numbered else f"붙임 {title}"


def _letter_span(lines: list[str]) -> tuple[int, int] | None:
    """'## 협조 공문 초안'처럼 '공문'이 든 제목 줄 번호와, 같은 단계의 다음 제목 줄 번호(없으면 끝)."""
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+.*공문", line)
        if not m:
            continue
        level = len(m.group(1))
        end = len(lines)
        for j in range(i + 1, len(lines)):
            h = re.match(r"^(#{1,6})\s+", lines[j])
            if h and len(h.group(1)) <= level:
                end = j
                break
        return i, end
    return None


def _letter_section(md: str) -> str | None:
    """'## 협조 공문 초안'처럼 '공문'이 든 제목부터 같은 단계의 다음 제목 전까지."""
    lines = md.split("\n")
    span = _letter_span(lines)
    if span is None:
        return None
    return "\n".join(lines[span[0] + 1:span[1]]).strip("\n") + "\n"


def _outside_letter(md: str) -> str:
    """공문 구획(제목 줄 포함)을 뺀 나머지 원고."""
    lines = md.split("\n")
    span = _letter_span(lines)
    if span is None:
        return md
    return "\n".join(lines[:span[0]] + lines[span[1]:])


def _with_letter_numbering(md: str) -> str:
    """보고서형 본문 안의 공문 구획(venue '## 협조 공문 초안')만 공문 번호 서식으로 넘긴다.
    나머지(정리표·□ 항목)는 그대로 둔다."""
    lines = md.split("\n")
    span = _letter_span(lines)
    if span is None:
        return md
    start, end = span[0] + 1, span[1]
    body = mdprep.letter_numbering("\n".join(lines[start:end])).split("\n")
    return "\n".join(lines[:start] + body + lines[end:])


_BOX_OVERFLOW = re.compile(r'^□ 항목이 한 줄에 담기지 않아.*"(?P<head>.+?)…"$')


def _flat(md: str) -> str:
    return re.sub(r"\s+", " ", mdprep.unescape(mdprep.strip_comments(md)))


def _drop_letter_box_warnings(warnings: list[str], letter: str | None, rest: str | None = None) -> list[str]:
    """□ 한 줄 검사 경고 중 공문 구획 문장에서 나온 것을 뺀다(□ 항목에만 적용). 공문 문단은
    _with_letter_numbering으로 □ 항목이 되지 않지만, kordoc이 그래도 □로 읽은 경우를 막는 마지막 거름.

    rest(공문 구획 밖 원고)에도 같은 머리말이 있으면 남긴다. venue 지침은 정리 쪽 '□ 사용 목적:'과 공문
    '마. 사용 목적:'을 일부러 같은 문구로 쓰게 하므로, 그 경고가 정리 쪽 진짜 □ 항목에서 나왔을 수 있다."""
    if not letter:
        return warnings
    flat = _flat(letter)
    flat_rest = _flat(rest) if rest else ""
    out = []
    for w in warnings:
        m = _BOX_OVERFLOW.match(w)
        if m:
            head = re.sub(r"\s+", " ", m.group("head")).strip()
            if head in flat and head not in flat_rest:
                continue
        out.append(w)
    return out


_HEAD_LINE = re.compile(r"^\s*(?:#+\s*)?(수신|제목|\(경유\)|경유)\s*(.*)$")
_SUB_ITEM = re.compile(r"^[가-하]\.\s")
_NUM_ITEM = re.compile(r"^\d+\.\s")
_ATTACH = re.compile(r"^붙임\s*(\d+\.\s.*)?$")


def reread_plain(lines: list[str]) -> str:
    """편집본을 다시 읽은 글(문단마다 빈 줄, 들여쓰기 없음)을 전자결재 평문 모양으로: 빈 줄을 빼고
    가.·나. 항목은 세 칸, 붙임 뒤 번호 줄은 붙임 번호 자리에 맞춰 들여 쓴다. '붙임' 앞에는 빈 줄 하나."""
    out: list[str] = []
    in_attach = False
    for raw in lines:
        line = mdprep.to_plaintext(raw).strip() if raw.strip() else ""
        if not line:
            continue
        m = _ATTACH.match(line)
        if m:
            in_attach = True
            if out and out[-1] != "":
                out.append("")
            out.append(f"붙임  {m.group(1)}" if m.group(1) else "붙임")
            continue
        if in_attach and _NUM_ITEM.match(line):
            out.append("      " + line)
            continue
        out.append(("   " + line) if _SUB_ITEM.match(line) else line)
    text = "\n".join(out).strip("\n")
    return re.sub(r"\.\s*끝\.$", ".  끝.", text, flags=re.M) + "\n"   # 공문 규칙: '끝.' 앞 두 칸


def edited_letter_plaintext(md: str) -> str | None:
    """공문 편집본(기안문 미리보기 HWPX)을 다시 읽은 글 → 전자결재 본문 평문(초안 평문과 같은 모양).
    기관명 줄은 빼고 '수신  …'·'제목  …' 두 줄 뒤에 빈 줄, 그다음 본문. '제목' 줄이 없으면 None."""
    lines = md.split("\n")
    head: dict[str, str] = {}
    start = None
    for i, line in enumerate(lines):
        m = _HEAD_LINE.match(line)
        if m:
            key = "경유" if "경유" in m.group(1) else m.group(1)
            head[key] = m.group(2).strip()
            if key == "제목":
                start = i + 1
                break
    if start is None:
        return None
    if not any(x.strip() for x in lines[start:]):
        return None
    body = reread_plain(lines[start:])
    top = [f"수신  {head['수신']}"] if head.get("수신") else []
    if head.get("경유"):
        top.append(f"(경유)  {head['경유']}")
    top.append(f"제목  {head['제목']}")
    return "\n".join(top) + "\n\n" + body


def edited_plaintext(module_id: str, doc_kind: str | None, final_markdown: str) -> str | None:
    """편집본을 다시 읽은 글 → 전자결재 본문 평문. 공문은 '제목' 줄부터, 공문 구획 문서(venue)는 '공문'이 든
    제목 아래 구획에서. 찾지 못하면 None(그때는 초안 평문으로 대신 만들고 경고를 붙인다)."""
    if module_id in OFFICIAL_MODULES or doc_kind == "official":
        return edited_letter_plaintext(final_markdown)
    sec = _letter_section(final_markdown)
    if not sec or not sec.strip():
        return None
    return reread_plain(sec.split("\n"))


def _hwpx(k: Kordoc, md_text: str, out: Path, *, preset: str | None, template: Path | None,
          total_row: str, font: str, doc_head: dict[str, str] | None = None,
          end_mark: bool | None = None, image_dir: Path | None = None) -> list[str]:
    """준비된 Markdown → 후처리·검증까지 마친 HWPX. 경고 목록을 돌려준다."""
    title = mdprep.first_title(md_text)
    prepared = mdprep.prepare_for_kordoc(md_text)
    opts = build_generate_options(preset=preset, template=template, total_row=total_row,
                                  font=None if template else font, doc_head=doc_head, end_mark=end_mark)
    if image_dir is not None:
        opts += ["--image-dir", str(image_dir)]   # 없으면 67바이트 자리표시 그림만 들어간다(P-1 ①)
    res = k.generate(prepared, out, opts)
    rep = postfix_hwpx(out, title=title)
    issues = k.validate(out)
    if issues:
        out.unlink(missing_ok=True)
        raise ExporterError("만든 HWPX가 구조 검증을 통과하지 못했습니다: " + "; ".join(issues[:3]))
    return res.warnings + rep.warnings


def _pdf(k: Kordoc, hwpx: Path, out_pdf: Path, pages_dir: Path, browser: BrowserInfo | None,
         title: str = "") -> list[Path]:
    pages = k.render_svg(hwpx, pages_dir)
    svgs_to_pdf(pages, out_pdf, browser=browser, title=title)
    return pages


def doc_title(markdown: str, opts: ExportOptions) -> str:
    """PDF 문서 제목: opts.title(행사명 + 문서 종류) → 원고 첫 제목 → stem."""
    if opts.title and opts.title.strip():
        return re.sub(r"\s+", " ", opts.title).strip()
    return mdprep.first_title(markdown) or opts.stem


def export_document(markdown: str, out_dir: Path, opts: ExportOptions, *,
                    kordoc: Kordoc | None = None, node_path: str | None = None,
                    browser: BrowserInfo | None = None) -> ExportResult:
    """현재본 하나를 내보낸다.

    - 남은 고정 블록 표식이 있으면 ExportPrepError(파일을 만들지 않음).
    - opts.stem이 파일 이름 머리로 쓸 수 없으면 ValueError(경로 탈출 방지).
    - 모든 산출물을 out_dir 안 임시 폴더(.tmp-<uuid>)에서 만든 뒤, 전부 성공했을 때만 최종 이름으로 옮긴다.
      중간에 실패하면 임시 폴더를 지우고 예외를 올린다 — 같은 stem의 이전 산출물은 그대로 남는다.
    """
    # 표식 검사를 가장 먼저 — 하나라도 남았으면 어떤 파일도 만들지 않는다(5-1)
    _check_stem(opts.stem)
    if not opts.allow_markers:
        mdprep.ensure_no_markers(markdown)
    if opts.approval_body is not None:
        mdprep.ensure_no_markers(opts.approval_body)
    want = set(opts.formats)
    k = kordoc if kordoc is not None else (Kordoc.locate(node_path) if want & {"hwpx", "pdf"} else None)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f".tmp-{uuid.uuid4().hex}"
    tmp.mkdir()
    try:
        files, pages_dir = _build(markdown, tmp, opts, k, want, browser)
        result_files = _commit(files, pages_dir, tmp, out_dir)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    final_pages = out_dir / pages_dir.name if pages_dir is not None else None
    version = (installed_version(k.node_dir) if k is not None else installed_version()) or KORDOC_VERSION
    return ExportResult(files=result_files, kordoc_version=version, pages_dir=final_pages,
                        pages=count_pages(final_pages))


def count_pages(pages_dir: Path | None) -> int | None:
    """쪽별 SVG 폴더의 장수(쪽수). 폴더가 없으면 None."""
    if pages_dir is None or not pages_dir.is_dir():
        return None
    return sum(1 for p in pages_dir.iterdir() if p.suffix.lower() == ".svg")


def _commit(files: list[ExportedFile], pages_dir: Path | None, tmp: Path, out_dir: Path) -> list[ExportedFile]:
    """임시 폴더의 산출물을 최종 이름으로 옮긴다(파일은 os.replace, 쪽 SVG 폴더는 통째로 바꿈)."""
    out: list[ExportedFile] = []
    for f in files:
        dst = out_dir / f.path.relative_to(tmp)
        os.replace(f.path, dst)
        out.append(ExportedFile(f.format, f.role, dst, f.warnings, f.source))
    if pages_dir is not None:
        dst = out_dir / pages_dir.name
        if dst.exists():
            old = out_dir / f".old-{uuid.uuid4().hex}"
            os.replace(dst, old)
            os.replace(pages_dir, dst)
            shutil.rmtree(old, ignore_errors=True)
        else:
            os.replace(pages_dir, dst)
    return out


def _build(markdown: str, work: Path, opts: ExportOptions, k: Kordoc | None, want: set[str],
           browser: BrowserInfo | None) -> tuple[list[ExportedFile], Path | None]:
    """work 폴더에 산출물을 모두 만든다. (파일 목록, 쪽 SVG 폴더)"""
    files: list[ExportedFile] = []
    pages_dir: Path | None = None
    official = opts.official or OfficialHead()
    is_official = opts.module_id in OFFICIAL_MODULES or opts.doc_kind == "official"
    has_letter = is_official or opts.module_id in LETTER_SECTION_MODULES

    split = mdprep.split_attachment(markdown, ATTACHMENT_BLOCK) if has_letter else mdprep.SplitDoc(markdown, None)

    # ---- 1) 전자결재 본문 평문 ---------------------------------------------------------
    want_txt = opts.plaintext if opts.plaintext is not None else has_letter
    if want_txt:
        letter = split.body if is_official else _letter_section(split.body)
        plain: str | None = None
        txt_source: Source = "draft"
        txt_warn: list[str] = []
        if opts.final_markdown is not None:
            # 화면에서 고친 편집본이 있으면 전자결재 본문도 편집본 글에서(고친 내용과 복사 내용이 같게)
            plain = edited_plaintext(opts.module_id, opts.doc_kind, opts.final_markdown)
            if plain is not None:
                txt_source = "final"
            elif letter is not None:
                txt_warn.append(EDITED_PLAIN_FALLBACK)
        if plain is None and letter is not None:
            # 초안 평문(편집본이 있으면 대신 쓰는 것). to_plaintext가 남은 〔…〕 표식이면 막는다
            plain = mdprep.to_plaintext(letter)
        if plain is not None:
            p = work / f"{opts.stem}_본문.txt"
            p.write_text(plain, encoding="utf-8")
            files.append(ExportedFile("txt", "main", p, txt_warn, txt_source))
    if opts.approval_body is not None:
        p = work / f"{opts.stem}_내부결재_본문.txt"
        p.write_text(mdprep.to_plaintext(opts.approval_body), encoding="utf-8")
        files.append(ExportedFile("txt", "approval_body", p, [], "draft"))

    if k is None:
        return files, None

    # ---- 2) 붙임 1(독립 HWPX) ---------------------------------------------------------
    if has_letter and split.attachment and "hwpx" in want:
        heading = _attachment_heading(opts.module_id, split.attachment_title)
        att_md = f"# {heading}\n\n{split.attachment}"
        p = work / f"{opts.stem}_붙임1.hwpx"
        w = _hwpx(k, att_md, p, preset=ATTACHMENT_PRESET, template=opts.attachment_template,
                  total_row=opts.total_row, font=opts.font)
        files.append(ExportedFile("hwpx", "attachment", p, w, "draft"))   # 붙임 1은 원고(초안 MD)에서

    # ---- 3) 본문 HWPX(공문은 기안문 미리보기) + PDF ----------------------------------------
    if want & {"hwpx", "pdf"}:
        main = work / f"{opts.stem}.hwpx"
        if opts.final_hwpx is not None:
            shutil.copyfile(opts.final_hwpx, main)
            issues = k.validate(main)
            if issues:
                raise ExporterError("편집본 HWPX가 구조 검증을 통과하지 못했습니다: " + "; ".join(issues[:3])
                                    + " — 편집 화면에서 다시 저장해 보세요")
            w = []
        elif is_official:
            parts = mdprep.split_official_head(mdprep.strip_comments(split.body))
            title = parts.title or mdprep.first_title(split.body) or "제목 없음"
            body_md = f"# {title}\n\n{parts.body.strip()}\n"
            # 경유 줄은 kordoc 두문표 '(경유)' 칸으로 넘긴다(DOC_HEAD_KEYS에 via 있음, 4.24.80 확인)
            head = {"org": official.org, "to": parts.to or official.to_default, "via": parts.via or ""}
            # 결문은 넣지 않는다(전자결재가 붙임). '끝.'은 원고 그대로 보여 준다.
            w = _hwpx(k, body_md, main, preset=OFFICIAL_PRESET, template=None, total_row=opts.total_row,
                      font=opts.font, doc_head=head, end_mark=False)
        else:
            preset = PRESET_BY_MODULE.get(opts.module_id) or PRESET_BY_DOC_KIND.get(opts.doc_kind or "", "보고서")
            body = markdown
            letter = None
            if opts.module_id in LETTER_SECTION_MODULES:
                # 공문 구획은 공문 번호 서식으로(□ 항목·□ 한 줄 검사 대상이 아니다)
                body = _with_letter_numbering(markdown)
                letter = _letter_section(markdown)
            w = _hwpx(k, body, main, preset=preset, template=opts.template,
                      total_row=opts.total_row, font=opts.font, image_dir=opts.image_dir)
            w = _drop_letter_box_warnings(w, letter, _outside_letter(markdown) if letter else None)
        main_source: Source = "final" if opts.final_hwpx is not None else "draft"
        if "hwpx" in want:
            files.append(ExportedFile("hwpx", "main", main, w, main_source))
        if "pdf" in want:
            pages_dir = work / f"{opts.stem}_pages"
            pdf = work / f"{opts.stem}.pdf"
            _pdf(k, main, pdf, pages_dir, browser, title=doc_title(markdown, opts))
            files.append(ExportedFile("pdf", "main", pdf, [], main_source))
    return files, pages_dir


def to_export_records(result: ExportResult, *, from_sha256: str, bundle_id: str,
                      bundle_sha256: str | None = None, relative_to: Path | None = None,
                      at: datetime | None = None) -> list[ExportRecord]:
    """meta.exports에 넣을 기록. file은 relative_to(보통 산출물 폴더) 기준 상대 경로."""
    when = at or datetime.now(timezone.utc)
    out = []
    for f in result.files:
        rel = f.path.relative_to(relative_to).as_posix() if relative_to else f.path.name
        out.append(ExportRecord(format=f.format, role=f.role, file=rel, from_sha256=from_sha256,
                                bundle_id=bundle_id, bundle_sha256=bundle_sha256,
                                kordoc_version=result.kordoc_version, warnings=f.warnings, at=when,
                                pages=result.pages if (f.format == "pdf" and f.role == "main") else None))
    return out
