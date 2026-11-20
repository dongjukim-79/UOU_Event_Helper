"""F 내보내기 시험(docs/stage2-design.md 5장·8장).

- 위쪽: Node 없이 도는 단위 시험(원고 손질, 평문, 붙임 분리, 후처리, 점검 API).
- 아래쪽 `@pytest.mark.exporter`: 고정 설치 kordoc이 있어야 도는 통합 시험. Node·kordoc이 없으면 건너뛴다.
  PDF 시험은 인쇄 브라우저(Playwright Chromium 또는 설치된 Chrome·Edge)가 없으면 건너뛴다.
모든 원고 값은 지어낸 것이다.
"""
from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.contracts import ExportRecord, OfficialHead
from app.exporter import kordoc as kd
from app.exporter import markdown as mdp
from app.exporter import samples
from app.exporter.check import ExporterCheck, run_check
from app.exporter.pdf import find_browser, pdf_page_boxes
from app.exporter.postfix import _spans, _text, postfix_hwpx
from app.exporter.service import ExportOptions, export_document, to_export_records

# =============================================================================
# 원고 손질 (Node 없이)
# =============================================================================


def test_strip_comments_removes_block_boundaries():
    md = ("앞\n<!-- block:예산 sha=3f9a01 -->\n| a | b |\n|---|---|\n| 1 | 2 |\n<!-- /block -->\n"
          "- 담당: <!-- block:연락처 sha=aa11bb -->가상팀 000-0000<!-- /block -->\n뒤\n")
    out = mdp.strip_comments(md)
    assert "<!--" not in out and "-->" not in out
    assert "| 1 | 2 |" in out
    assert "- 담당: 가상팀 000-0000" in out
    # 주석만 있던 줄은 줄째 사라진다(표 앞뒤에 빈 글줄이 생기지 않게)
    assert out.split("\n")[0:2] == ["앞", "| a | b |"]


def test_leftover_markers_excludes_page_break():
    md = "가\n〔쪽나눔〕\n〔표:예산〕\n〔연락처〕 〔내빈:2〕 〔사회자〕 〔표:예산〕\n[확인 필요]\n"
    assert mdp.leftover_markers(md) == ["〔표:예산〕", "〔연락처〕", "〔내빈:2〕", "〔사회자〕"]
    assert mdp.leftover_markers("본문\n〔쪽나눔〕\n끝") == []
    with pytest.raises(mdp.ExportPrepError) as ei:
        mdp.ensure_no_markers("〔표:협조〕")
    assert ei.value.markers == ["〔표:협조〕"]
    assert "표 다시 채우기" in str(ei.value)


@pytest.mark.parametrize("src, want", [
    ("2027. 3. 18.(목) 행사", "2027\\. 3. 18.(목) 행사"),
    ("- 2027. 3. 18. 목록 안 날짜", "- 2027\\. 3. 18. 목록 안 날짜"),
    ("  - 2027. 3. 19.(금) 둘째", "  - 2027\\. 3. 19.(금) 둘째"),
    ("1. 2027. 2. 1. 번호 뒤 날짜", "1. 2027\\. 2. 1. 번호 뒤 날짜"),
    ("> 2027. 3. 1. 인용", "> 2027\\. 3. 1. 인용"),
    ("2027.3.1. 붙여 쓴 날짜", "2027\\.3.1. 붙여 쓴 날짜"),
    ("2027. 3월 중 개최", "2027\\. 3월 중 개최"),
    ("- 2027. 10월 예정", "- 2027\\. 10월 예정"),
    # 연도 없는 월·일: 이스케이프 + 표지 글자(kordoc 개요 번호로 읽히지 않게, postfix가 지움)
    ("3. 18.(목) 행사 개최", "3\\.\ue000 18.(목) 행사 개최"),
    ("10. 5.(화) 마감", "10\\.\ue000 5.(화) 마감"),
    ("- 3. 17.(수) 리허설", "- 3\\.\ue000 17.(수) 리허설"),
    ("1. 3. 17.(수) 번호 뒤", "1. 3\\.\ue000 17.(수) 번호 뒤"),
    ("3\\. 18. 사용자가 이스케이프", "3\\.\ue000 18. 사용자가 이스케이프"),
    # 바꾸지 않는 것
    ("| 가 | 2027. 3. 1. |", "| 가 | 2027. 3. 1. |"),
    ("일시: 2027. 3. 18.(목)", "일시: 2027. 3. 18.(목)"),
    ("1. 관련: 가상팀-1", "1. 관련: 가상팀-1"),
    ("2027\\. 3. 18. 이미 이스케이프", "2027\\. 3. 18. 이미 이스케이프"),
    ("2027년 3월 18일", "2027년 3월 18일"),
    ("2. 목적", "2. 목적"),
    ("10. 5.5% 증가", "10. 5.5% 증가"),                    # 소수는 날짜 아님
    ("13. 5. 진행", "13. 5. 진행"),                        # 13월은 날짜 아님
    ("1. 32. 진행", "1. 32. 진행"),
    ("가. 3. 17. 리허설", "가. 3. 17. 리허설"),             # 줄 가운데
    ("| 3. 18. | 가 |", "| 3. 18. | 가 |"),
])
def test_escape_dates(src, want):
    assert mdp.escape_dates(src) == want


def test_escape_dates_skips_code_fence_and_is_idempotent():
    md = "```\n2027. 3. 1.\n```\n2027. 3. 1. 밖\n3. 18. 월일\n"
    once = mdp.escape_dates(md)
    assert once == "```\n2027. 3. 1.\n```\n2027\\. 3. 1. 밖\n3\\.\ue000 18. 월일\n"
    assert mdp.escape_dates(once) == once


def test_leftover_markers_follow_block_marker_list():
    """I 단위 표식 목록(app.blocks.markers.MARKERS)의 모든 표식을 남은 표식으로 잡는다."""
    from app.blocks.markers import MARKERS, marker
    for key in MARKERS:
        k = {"내빈": "내빈:1", "소속": "소속:1"}.get(key, key)   # 번호를 붙여 쓰는 표식
        assert mdp.leftover_markers(f"# 가\n\n{marker(k)}\n") == [marker(k)], key
    # 확장 표식·긴 표 이름·번호 없는 내빈도 막는다
    md = "# a\n\n〔머리〕\n〔붙임〕\n본문 〔관련〕 〔회신〕\n〔표:아주아주긴가상표이름열세자〕\n〔내빈〕\n"
    assert mdp.leftover_markers(md) == ["〔머리〕", "〔붙임〕", "〔관련〕", "〔회신〕", "〔표:아주아주긴가상표이름열세자〕", "〔내빈〕"]
    with pytest.raises(mdp.ExportPrepError):
        mdp.prepare_for_kordoc("# 가\n\n〔머리〕\n")
    # 표식이 아닌 괄호 글과 〔쪽나눔〕은 통과
    assert mdp.leftover_markers("〔별표 1〕 서식\n〔쪽나눔〕\n") == []


def test_prepare_for_kordoc_order_and_page_break_paragraph():
    md = ("# 제목\n문단 끝\n- 〔쪽나눔〕\n2027. 3. 1. 다음 쪽\n"
          "<!-- block:예산 sha=abcdef -->\n| a |\n|---|\n| 1 |\n<!-- /block -->\n")
    out = mdp.prepare_for_kordoc(md)
    assert "<!--" not in out
    assert "\n\n〔쪽나눔〕\n\n" in out          # 앞뒤 빈 줄을 둔 독립 문단
    assert "- 〔쪽나눔〕" not in out
    assert "2027\\. 3. 1. 다음 쪽" in out
    with pytest.raises(mdp.ExportPrepError):
        mdp.prepare_for_kordoc("본문 〔표:개요〕")


# ---- 전자결재 본문 평문 ---------------------------------------------------------------

def test_plaintext_strips_markdown_keeps_numbering_and_indent():
    split = mdp.split_attachment(samples.COOP)
    txt = mdp.to_plaintext(split.body)
    for bad in ("#", "**", "<!--", "-->", "|", "\\", "〔"):
        assert bad not in txt, bad
    lines = txt.split("\n")
    assert lines[0] == "수신  수신자 참조"
    assert any(line.startswith("1. 관련: 가상연구지원팀-123(2027. 2. 10.)") for line in lines)
    assert "   가. 행사명: 2027학년도 가상 연구성과 공유회" in lines       # 들여쓰기 유지
    assert "   마. 협조 요청 사항: 붙임 1 참고" in lines
    assert "가상연구지원팀 000-0000" in txt                               # 경계 주석 안 값은 남김
    assert txt.rstrip().endswith("1부.  끝.")                            # '끝.' 앞 띄움 유지
    assert "가상시설팀" not in txt                                      # 붙임 표는 본문에서 빠짐


def test_plaintext_markdown_symbols():
    md = ("# 제목\n\n## 1. 개요\n\n**굵게** 글과 `코드`와 [링크](https://example.invalid)\n\n"
          "> 인용 줄\n\n* 별 목록\n  + 더하기 목록\n- 줄표 목록\n\n---\n\n| 가 | 나 |\n|---|---:|\n| 1 | 2 |\n\n"
          "2027\\. 3. 1. 이스케이프\n\n〔쪽나눔〕\n\n끝 줄 \\\n")
    txt = mdp.to_plaintext(md)
    assert txt.split("\n")[:3] == ["제목", "", "1. 개요"]
    assert "굵게 글과 코드와 링크" in txt
    assert "인용 줄" in txt and "> " not in txt
    assert "- 별 목록" in txt and "  - 더하기 목록" in txt and "- 줄표 목록" in txt
    assert "가  나" in txt and "1  2" in txt and "---" not in txt
    assert "2027. 3. 1. 이스케이프" in txt
    assert "〔쪽나눔〕" not in txt
    assert txt.endswith("끝 줄\n")
    with pytest.raises(mdp.ExportPrepError):
        mdp.to_plaintext("본문 〔연락처〕")


def test_plaintext_single_emphasis_strike_html():
    md = ("1. *강조* 문장 _밑줄강조_ ~~취소~~\n줄<br>다음 줄\n<span class=\"x\">감싼 글</span>\n"
          "| 가<br>나 | 다 |\n|---|---|\n| 1 | 2 |\n"
          "- 곱셈 2*3*4 와 3 * 4, 이름_붙임_말, 〈행사명〉 <행사명>\n")
    txt = mdp.to_plaintext(md)
    assert "1. 강조 문장 밑줄강조 취소" in txt
    assert "*강조*" not in txt and "~~" not in txt and "<br>" not in txt and "<span" not in txt
    assert "줄\n다음 줄" in txt and "감싼 글" in txt
    assert "가 나  다" in txt                                   # 표 칸 안 <br>은 띄어쓰기
    assert "- 곱셈 2*3*4 와 3 * 4, 이름_붙임_말, 〈행사명〉 <행사명>" in txt   # 곱셈·밑줄 이름·한글 자리표시 보존


def test_split_attachment():
    s = mdp.split_attachment(samples.COOP)
    assert s.attachment is not None
    assert "가상시설팀" in s.attachment and "<!--" not in s.attachment
    assert s.attachment_title.startswith("붙임 1")
    assert "붙임 1 (별도 파일)" not in s.body and "가상시설팀" not in s.body
    assert "block:연락처" in s.body                                # 다른 블록은 그대로
    none = mdp.split_attachment("본문만\n")
    assert none.attachment is None and none.body == "본문만\n"


def test_split_official_head():
    parts = mdp.split_official_head(mdp.strip_comments(mdp.split_attachment(samples.COOP).body))
    assert parts.to == "수신자 참조"
    assert parts.title == "2027학년도 가상 연구성과 공유회 개최에 따른 업무 협조 요청"
    assert parts.body.lstrip().startswith("1. 관련:")
    via = mdp.split_official_head("수신  가상시설팀장\n(경유)  가상단과대학장\n제목  가상 요청\n\n1. 본문\n")
    assert (via.to, via.via, via.title) == ("가상시설팀장", "가상단과대학장", "가상 요청")
    assert via.body.lstrip().startswith("1. 본문")
    assert mdp.first_title(samples.PLAN) == "2027학년도 가상 연구성과 공유회 계획(안)"
    assert mdp.first_title(samples.COOP) == "2027학년도 가상 연구성과 공유회 개최에 따른 업무 협조 요청"


# ---- kordoc 옵션 --------------------------------------------------------------------

def test_generate_options():
    o = kd.build_generate_options(preset="계획서", total_row="bottom", font="신명조")
    assert o[:2] == ["--preset", "계획서"]
    assert "--fonts" in o and o[o.index("--fonts") + 1].startswith("body=신명조")
    assert o[o.index("--total-row") + 1] == "bottom"
    # 견본이 있으면 프리셋·글꼴을 함께 주지 않는다(견본 서식을 따름)
    t = kd.build_generate_options(preset="계획서", template=Path("/x/plan.hwpx"), font="신명조")
    assert "--preset" not in t and "--fonts" not in t and t[:2] == ["--template", "/x/plan.hwpx"]
    # 두문 값의 쉼표·등호는 spec 구분자와 섞이지 않게 바꾼다
    h = kd.build_generate_options(preset="기안문", doc_head={"org": "가상대학교", "to": "가팀장, 나팀장"}, end_mark=False)
    spec = h[h.index("--doc-head") + 1]
    assert spec == "org=가상대학교,to=가팀장， 나팀장"
    assert "--no-end-mark" in h


def test_pinned_version_matches_package_json():
    pkg = json.loads((kd.NODE_DIR / "package.json").read_text(encoding="utf-8"))
    assert pkg["dependencies"]["kordoc"] == kd.KORDOC_VERSION
    reg = json.loads(samples.REGRESS_FILE.read_text(encoding="utf-8"))
    assert reg["kordoc"] == kd.KORDOC_VERSION


# =============================================================================
# 후처리 (Node 없이 — 손으로 만든 최소 HWPX)
# =============================================================================

_HEADER = """<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head"><hh:refList>
<hh:paraProperties itemCnt="2">
<hh:paraPr id="0" tabPrIDRef="0"><hh:align horizontal="JUSTIFY" vertical="BASELINE"/></hh:paraPr>
<hh:paraPr id="1" tabPrIDRef="0"><hh:align horizontal="CENTER" vertical="BASELINE"/></hh:paraPr>
</hh:paraProperties></hh:refList></hh:head>"""


def _cell(r: int, c: int, text: str) -> str:
    return (f'<hp:tc name="" header="0"><hp:subList id=""><hp:p paraPrIDRef="1" styleIDRef="0">'
            f'<hp:run charPrIDRef="0"><hp:t>{text}</hp:t></hp:run></hp:p></hp:subList>'
            f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>')


def _para(text: str, extra: str = "") -> str:
    return f'<hp:p paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0">{extra}<hp:t>{text}</hp:t></hp:run></hp:p>'


def _table(rows: list[list[str]]) -> str:
    body = "".join("<hp:tr>" + "".join(_cell(r, c, t) for c, t in enumerate(row)) + "</hp:tr>"
                   for r, row in enumerate(rows))
    return f'<hp:p paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0"><hp:tbl rowCnt="{len(rows)}">{body}</hp:tbl></hp:run></hp:p>'


def _fake_hwpx(path: Path, section_body: str, hpf_meta: str = "") -> Path:
    section = ('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
               '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
               'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">' + section_body + "</hs:sec>")
    hpf = ('<?xml version="1.0" encoding="UTF-8"?><opf:package xmlns:opf="http://www.idpf.org/2007/opf/">'
           f'<opf:metadata>{hpf_meta}</opf:metadata><opf:manifest>'
           '<opf:item id="prv" href="Preview/PrvImage.png" media-type="image/png"/></opf:manifest></opf:package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/hwp+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("Contents/header.xml", _HEADER)
        z.writestr("Contents/section0.xml", section)
        z.writestr("Contents/content.hpf", hpf)
        z.writestr("Preview/PrvText.txt", "2027\\. 3. 1. **원고**")
        z.writestr("Preview/PrvImage.png", b"\x89PNG fake")
    return path


def _read(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n).decode("utf-8", "replace") for n in z.namelist()}


def _right_ids(header: str) -> set[str]:
    return set(re.findall(r'<hh:paraPr id="(\d+)"[^>]*>\s*<hh:align horizontal="RIGHT"', header))


def test_postfix_right_aligns_money_columns_only(tmp_path):
    rows = [["연번", "항목", "수량", "금액(원)", "비고"],
            ["1", "다과비", "40", "200,000", ""],
            ["2", "현수막", "2", "120,000", "실내"],
            ["합계", "", "", "320,000", ""]]
    src = _fake_hwpx(tmp_path / "a.hwpx", _para("제목") + _table(rows))
    rep = postfix_hwpx(src, title="가상 예산표")
    files = _read(src)
    right = _right_ids(files["Contents/header.xml"])
    assert len(right) == 1 and rep.new_para_props == 1
    assert 'itemCnt="3"' in files["Contents/header.xml"]
    sec = files["Contents/section0.xml"]
    aligned = [_text(sec[s:e]).strip() for s, e, _ in _spans(sec, "hp:tc")
               if re.search(r'paraPrIDRef="(\d+)"', sec[s:e]).group(1) in right]
    assert aligned == ["200,000", "120,000", "320,000"]          # 연번·수량은 가운데 그대로
    assert rep.right_aligned_cells == 3
    # zip 규칙: mimetype이 맨 앞, 무압축
    with zipfile.ZipFile(src) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED


def test_postfix_money_hangul_and_unit_cells(tmp_path):
    """money_hangul.in_tables 합계 칸('금…원(금…원)')·단위 붙은 칸('…원')도 금액 열로 보고 정렬한다."""
    rows = [["비목", "산출", "금액"],
            ["다과비", "5,000원×40명", "200,000원"],
            ["현수막", "80,000원×2개", "160,000"],
            ["합계", "", "금360,000원(금삼십육만원)"]]
    src = _fake_hwpx(tmp_path / "m.hwpx", _table(rows))
    rep = postfix_hwpx(src)
    files = _read(src)
    right = _right_ids(files["Contents/header.xml"])
    sec = files["Contents/section0.xml"]
    aligned = [_text(sec[s:e]).strip() for s, e, _ in _spans(sec, "hp:tc")
               if re.search(r'paraPrIDRef="(\d+)"', sec[s:e]).group(1) in right]
    assert aligned == ["200,000원", "160,000", "금360,000원(금삼십육만원)"]
    assert rep.right_aligned_cells == 3 and rep.new_para_props == 1


def test_postfix_removes_date_guard(tmp_path):
    src = _fake_hwpx(tmp_path / "g.hwpx", _para(f"3.{mdp.DATE_GUARD} 18.(목) 행사"))
    postfix_hwpx(src, right_align=False, page_breaks=False, metadata=False)
    files = _read(src)
    assert mdp.DATE_GUARD not in files["Contents/section0.xml"]
    assert "3. 18.(목) 행사" in files["Contents/section0.xml"]


def test_postfix_page_break_marks_next_paragraph(tmp_path):
    body = (_para("첫 쪽", extra="<hp:secPr/>") + _para("본문") + _para("〔쪽나눔〕")
            + _table([["가", "나"], ["1", "2"]]) + _para("셋째 쪽 앞") + _para("〔쪽나눔〕") + _para("셋째 쪽"))
    src = _fake_hwpx(tmp_path / "b.hwpx", body)
    rep = postfix_hwpx(src, title="쪽 나눔")
    sec = _read(src)["Contents/section0.xml"]
    assert "〔쪽나눔〕" not in sec
    assert rep.page_breaks == 2 and sec.count('pageBreak="1"') == 2
    top = [sec[s:e] for s, e, d in _spans(sec, "hp:p") if d == 0]
    texts = [_text(p).strip() for p in top]
    assert texts == ["첫 쪽", "본문", "가나12", "셋째 쪽 앞", "셋째 쪽"]
    assert 'pageBreak="1"' in top[2] and 'pageBreak="1"' in top[4]  # 표 문단과 '셋째 쪽'
    assert 'pageBreak' not in top[3]


def test_postfix_page_break_at_end_and_in_first_paragraph(tmp_path):
    src = _fake_hwpx(tmp_path / "c.hwpx", _para("〔쪽나눔〕", extra="<hp:secPr/>") + _para("둘") + _para("〔쪽나눔〕"))
    rep = postfix_hwpx(src)
    sec = _read(src)["Contents/section0.xml"]
    assert "〔쪽나눔〕" not in sec and "<hp:secPr/>" in sec        # 구역 정의 문단은 지우지 않음
    assert rep.page_breaks == 1
    assert any("문서 끝" in w for w in rep.warnings)


def test_postfix_cleans_metadata(tmp_path):
    meta = ('<opf:title>견본 원래 제목</opf:title><opf:meta name="creator" content="text">견본작성자</opf:meta>'
            '<opf:meta name="CreatedDate" content="text">2020-01-01T00:00:00Z</opf:meta>'
            '<opf:meta name="ModifiedDate" content="text">2020-01-02T00:00:00Z</opf:meta>'
            '<opf:meta name="lastsaveby" content="text">견본작성자</opf:meta>')
    src = _fake_hwpx(tmp_path / "d.hwpx", _para("2027. 3. 1. 본문"), hpf_meta=meta)
    out = tmp_path / "d2.hwpx"
    postfix_hwpx(src, out, title="새 제목 <안>")
    files = _read(out)
    hpf = files["Contents/content.hpf"]
    assert "견본작성자" not in hpf and "2020-01" not in hpf and "견본 원래 제목" not in hpf
    assert "<opf:title>새 제목 &lt;안&gt;</opf:title>" in hpf
    assert "PrvImage" not in hpf and "Preview/PrvImage.png" not in files
    assert files["Preview/PrvText.txt"] == "2027. 3. 1. 본문"     # 원고 이스케이프·** 없음


# =============================================================================
# 내보내기(평문만 — Node 없이) · 기록
# =============================================================================

def test_export_plaintext_only_without_node(tmp_path):
    res = export_document(samples.COOP, tmp_path, ExportOptions(module_id="coop_letter", stem="coop_letter_1", formats=[]))
    assert [(f.format, f.role, f.path.name) for f in res.files] == [("txt", "main", "coop_letter_1_본문.txt")]
    plan = export_document(samples.PLAN, tmp_path, ExportOptions(module_id="plan", stem="plan_1", formats=[],
                                                                 approval_body="수신  내부결재\n제목  **가상** 계획\n\n1. 운영기간: 2027. 3. 18.\n붙임  1. 계획(안) 1부.  끝.\n"))
    assert [(f.format, f.role) for f in plan.files] == [("txt", "approval_body")]
    txt = plan.files[0].path.read_text(encoding="utf-8")
    assert "제목  가상 계획" in txt and "**" not in txt


def test_export_refuses_leftover_markers_before_any_file(tmp_path):
    out = tmp_path / "exports"
    with pytest.raises(mdp.ExportPrepError):
        export_document("# 제목\n\n〔표:예산〕\n", out, ExportOptions(module_id="plan", stem="plan_1", formats=[]))
    assert not out.exists() or not any(out.iterdir())


def test_venue_letter_section_plaintext(tmp_path):
    md = ("# 가상관 101호 사용 신청 내용\n\n| 항목 | 내용 |\n|---|---|\n| 시설 | 가상관 101호 |\n\n"
          "## 협조 공문 초안\n\n수신  가상시설팀장\n제목  장소 사용 협조 요청\n\n1. 위 행사를 아래와 같이 개최하고자 합니다.\n"
          "   가. 일시: 2027. 3. 18.(목)\n\n붙임  1. 장비 요청 1부.  끝.\n\n## 붙임 1 장비·집기 요청\n\n"
          "<!-- block:협조 sha=abcdef -->\n| 부서 | 요청 |\n|---|---|\n| 가상시설팀 | 의자 40개 |\n<!-- /block -->\n")
    res = export_document(md, tmp_path, ExportOptions(module_id="venue", stem="venue_1", formats=[]))
    txt = res.files[0].path.read_text(encoding="utf-8")
    assert txt.startswith("수신  가상시설팀장\n제목  장소 사용 협조 요청")
    assert "사용 신청 내용" not in txt and "의자 40개" not in txt and "#" not in txt


VENUE_MD = """# 가상관 101호 사용 신청 내용

□ 사용 목적: 가상 연구성과를 공유하기 위함
□ 사용 내용: 발표회와 포스터 전시

<!-- block:장소 sha=0a1b2c -->
| 항목 | 내용 |
|---|---|
| 시설 | 가상관 101호 |
| 일시 | 2027. 3. 18.(목) 13:00~17:00 |
<!-- /block -->

## 협조 공문 초안

수신  가상시설팀장
제목  2027학년도 가상 연구성과 공유회 개최에 따른 가상관 101호 사용 협조 요청

1. 2027학년도 가상 연구성과 공유회를 아래와 같이 개최하고자 하니 장소 사용에 협조하여 주시기 바랍니다.
  가. 행사명: 2027학년도 가상 연구성과 공유회
  나. 사용 일시: 2027. 3. 18.(목) 13:00~17:00
  다. 사용 장소: 가상관 101호
  라. 참석 대상·인원: 가상학과 구성원 40명
  마. 지원 요청: 붙임 장비·집기 요청 내용 참고

붙임  장비·집기 요청 내용 1부.  끝.

# 붙임 장비·집기 요청 내용
<!-- block:협조 sha=abcdef -->
| 부서 | 요청 내용 | 수량 |
|---|---|---|
| 가상시설팀 | 의자 | 40 |
| 가상시설팀 | 빔 프로젝터 | 1 |
<!-- /block -->
"""


def test_venue_skeleton_split_and_plaintext(tmp_path):
    """실제 venue 골격 꼴(번호 없는 '# 붙임 …' 머리, 경계 주석)으로 붙임 제목·평문을 확인한다."""
    s = mdp.split_attachment(VENUE_MD)
    assert s.attachment_title == "붙임 장비·집기 요청 내용"
    assert "의자" in s.attachment and "의자" not in s.body and "# 붙임" not in s.body
    from app.exporter.service import _attachment_heading
    assert _attachment_heading("venue", s.attachment_title) == "붙임 장비·집기 요청 내용"
    assert _attachment_heading("venue", "") == "붙임 장비·집기 요청 내용"
    assert _attachment_heading("coop_letter", "붙임 1 (별도 파일)") == "붙임 1 부서별 업무 협조 요청 내용"
    assert _attachment_heading("coop_letter", "붙임 1 가상 요청 내용") == "붙임 1 가상 요청 내용"
    res = export_document(VENUE_MD, tmp_path, ExportOptions(module_id="venue", stem="venue_2", formats=[]))
    txt = res.files[0].path.read_text(encoding="utf-8")
    assert txt.startswith("수신  가상시설팀장\n제목  2027학년도")
    assert txt.rstrip().endswith("붙임  장비·집기 요청 내용 1부.  끝.")
    assert "의자" not in txt and "사용 신청 내용" not in txt and "<!--" not in txt and "#" not in txt


@pytest.mark.parametrize("stem", ["../../escaped", "a/b", "..", "", "a b", "x\\y", ".hidden"])
def test_export_rejects_bad_stem(tmp_path, stem):
    out = tmp_path / "a" / "b" / "exports"
    with pytest.raises(ValueError):
        export_document(samples.COOP, out, ExportOptions(module_id="coop_letter", stem=stem, formats=[]))
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


class _StubKordoc:
    """Node 없이 내보내기 흐름을 보는 가짜 kordoc. render_svg에서 실패한다(PDF 단계 실패 재현)."""
    node_dir = Path("/nonexistent-node-dir")

    def __init__(self, fail_validate: bool = False):
        self.fail_validate = fail_validate

    def generate(self, md, output, options):
        _fake_hwpx(Path(output), _para("새 판"))
        return kd.GenerateResult(output=Path(output))

    def validate(self, path):
        return ["가짜 구조 오류"] if self.fail_validate else []

    def render_svg(self, path, out_dir):
        raise kd.ExporterError("가짜 렌더 실패")


@pytest.mark.parametrize("fail_validate, formats", [(False, ["hwpx", "pdf"]), (True, ["hwpx"])])
def test_export_failure_keeps_previous_files(tmp_path, fail_validate, formats):
    stem = "coop_letter_9"
    old = {f"{stem}_본문.txt": "옛 본문", f"{stem}_붙임1.hwpx": "옛 붙임", f"{stem}.hwpx": "옛 본문 hwpx",
           f"{stem}.pdf": "옛 pdf"}
    for name, body in old.items():
        (tmp_path / name).write_text(body, encoding="utf-8")
    with pytest.raises(kd.ExporterError):
        export_document(samples.COOP, tmp_path, ExportOptions(module_id="coop_letter", stem=stem, formats=formats),
                        kordoc=_StubKordoc(fail_validate))
    for name, body in old.items():
        assert (tmp_path / name).read_text(encoding="utf-8") == body, name
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(old)      # 임시 폴더도 남지 않음


def test_export_success_replaces_atomically(tmp_path):
    stem = "plan_9"
    (tmp_path / f"{stem}.hwpx").write_text("옛 판", encoding="utf-8")
    res = export_document(samples.PLAN, tmp_path, ExportOptions(module_id="plan", stem=stem, formats=["hwpx"]),
                          kordoc=_StubKordoc())
    (main,) = res.files
    assert main.path == tmp_path / f"{stem}.hwpx" and zipfile.is_zipfile(main.path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{stem}.hwpx"]


# ---- 장소 확보: 공문 구획은 공문 번호 서식으로(□ 항목·□ 한 줄 검사 대상 아님) ----------------------

@pytest.mark.parametrize("src, want", [
    ("1. 위 행사를 개최하고자 합니다.", "1\\. 위 행사를 개최하고자 합니다."),
    ("  가. 행사명: 가상 공유회", "가. 행사명: 가상 공유회"),
    ("   나. 일시: 2027. 3. 18.(목)", "나. 일시: 2027. 3. 18.(목)"),
    ("    1) 세부: 가상", "1\\) 세부: 가상"),
    ("(1) 괄호 번호", "(1) 괄호 번호"),
    ("2. 회신: 2027. 3. 4.(목)까지", "2\\. 회신: 2027. 3. 4.(목)까지"),
    # 월·일 날짜 줄, 이미 이스케이프된 줄, 번호 아닌 줄, 표 줄은 그대로
    ("3. 18.(목) 행사 개최", "3. 18.(목) 행사 개최"),
    ("1\\. 이미 이스케이프", "1\\. 이미 이스케이프"),
    ("붙임  장비·집기 요청 내용 1부.  끝.", "붙임  장비·집기 요청 내용 1부.  끝."),
    ("| 1. 칸 | 가. 칸 |", "| 1. 칸 | 가. 칸 |"),
    ("수신  가상시설팀장", "수신  가상시설팀장"),
])
def test_letter_numbering_lines(src, want):
    assert mdp.letter_numbering(src) == want


def test_letter_numbering_skips_fence():
    md = "```\n1. 코드 안\n```\n1. 밖"
    assert mdp.letter_numbering(md) == "```\n1. 코드 안\n```\n1\\. 밖"


def test_venue_letter_numbering_only_in_letter_section():
    from app.exporter.service import _with_letter_numbering
    md = "# 신청 내용\n\n1. 정리 쪽 번호 목록\n\n## 협조 공문 초안\n\n1. 공문 첫 항목\n  가. 세부\n\n# 붙임 장비\n\n1. 붙임 쪽\n"
    out = _with_letter_numbering(md)
    assert "1. 정리 쪽 번호 목록" in out and "1. 붙임 쪽" in out          # 공문 구획 밖은 그대로
    assert "1\\. 공문 첫 항목\n가. 세부" in out
    assert _with_letter_numbering("# 신청 내용만\n\n1. 항목\n") == "# 신청 내용만\n\n1. 항목\n"


def test_drop_letter_box_warnings_only_letter_text():
    from app.exporter.service import _drop_letter_box_warnings
    letter = "수신  가상시설팀장\n\n1. 2027학년도 가상 연구성과 공유회를 아래와 같이 개최하고자 하니 협조 바랍니다.\n"
    w_letter = ('□ 항목이 한 줄에 담기지 않아 두 줄로 꺾입니다 — 문장을 줄이세요(장평 90%·자간 -5 로도 초과): '
                '"2027학년도 가상 연구성과 공유회를 아래와 같이 개최…"')
    w_box = ('□ 항목이 한 줄에 담기지 않아 두 줄로 꺾입니다 — 문장을 줄이세요(장평 90%·자간 -5 로도 초과): '
             '"사용 목적: 가상 연구성과를 공유하고 협업 과제를 발…"')
    other = "다른 경고"
    assert _drop_letter_box_warnings([w_letter, w_box, other], letter) == [w_box, other]
    assert _drop_letter_box_warnings([w_letter], None) == [w_letter]


class _RecordingKordoc(_StubKordoc):
    """generate에 넘어온 Markdown을 적고, 정해 둔 경고를 돌려준다."""

    def __init__(self, warnings: list[str]):
        super().__init__()
        self.inputs: list[str] = []
        self.warnings = warnings

    def generate(self, md, output, options):
        self.inputs.append(md)
        res = super().generate(md, output, options)
        return kd.GenerateResult(output=res.output, warnings=list(self.warnings))


def test_export_venue_letter_as_official_numbering(tmp_path):
    w_letter = ('□ 항목이 한 줄에 담기지 않아 두 줄로 꺾입니다 — 문장을 줄이세요(장평 90%·자간 -5 로도 초과): '
                '"2027학년도 가상 연구성과 공유회를 아래와 같이 개최…"')
    w_box = '□ 항목이 한 줄에 담기지 않아 두 줄로 꺾입니다 — 문장을 줄이세요: "사용 목적: 가상 연구성과를…"'
    k = _RecordingKordoc([w_letter, w_box])
    res = export_document(VENUE_MD, tmp_path, ExportOptions(module_id="venue", stem="venue_4", formats=["hwpx"]),
                          kordoc=k)
    main_md = k.inputs[-1]                                    # 붙임 다음에 본문
    assert "1\\. 2027학년도 가상 연구성과 공유회를" in main_md
    assert "\n가. 행사명: 2027학년도" in main_md and "\n나. 사용 일시: 2027. 3. 18.(목)" in main_md
    assert "□ 사용 목적" in main_md                          # 정리표 □ 항목은 그대로
    main = next(f for f in res.files if f.format == "hwpx" and f.role == "main")
    assert main.warnings == [w_box]                           # 공문 문장 경고만 빠지고 □ 항목 경고는 남음


def test_export_non_venue_keeps_numbered_list(tmp_path):
    k = _RecordingKordoc([])
    export_document("# 가상 계획\n\n## 공문 관련 정리\n\n1. 항목\n", tmp_path,
                    ExportOptions(module_id="plan", stem="plan_8", formats=["hwpx"]), kordoc=k)
    assert "1\\." not in k.inputs[-1]


# ---- PDF 문서 제목(탭 제목) -------------------------------------------------------------

def test_svg_pages_html_title(tmp_path):
    from app.exporter.pdf import svg_pages_html
    svg = tmp_path / "page_001.svg"
    svg.write_text('<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
    html = svg_pages_html([svg], "2027 가상 <공유회>\n 장소 확보")
    assert "<title>2027 가상 &lt;공유회&gt; 장소 확보</title>" in html
    assert "pages.html" not in html
    assert "<title>문서</title>" in svg_pages_html([svg])


def test_doc_title_fallbacks():
    from app.exporter.service import doc_title
    assert doc_title("# 원고 제목\n", ExportOptions(module_id="plan", stem="plan_1", title=" 가상 행사  계획(안) ")) \
        == "가상 행사 계획(안)"
    assert doc_title("# 원고 제목\n", ExportOptions(module_id="plan", stem="plan_1")) == "원고 제목"
    assert doc_title("", ExportOptions(module_id="plan", stem="plan_1")) == "plan_1"


def test_to_export_records(tmp_path):
    res = export_document(samples.COOP, tmp_path / "exports", ExportOptions(module_id="coop_letter", stem="c_2", formats=[]))
    at = datetime(2027, 3, 1, tzinfo=timezone.utc)
    recs = to_export_records(res, from_sha256="ab" * 32, bundle_id="example-default", relative_to=tmp_path, at=at)
    assert recs == [ExportRecord(format="txt", role="main", file="exports/c_2_본문.txt", from_sha256="ab" * 32,
                                 bundle_id="example-default", kordoc_version=kd.KORDOC_VERSION, at=at)]


# =============================================================================
# 점검 API
# =============================================================================

def _api_client(cfg: Path) -> TestClient:
    from app.exporter.api import router
    app = FastAPI()
    app.state.config_dir = cfg
    app.include_router(router)
    return TestClient(app)


def test_check_api_shape(tmp_path):
    r = _api_client(tmp_path).get("/api/exporter/check")
    assert r.status_code == 200
    body = ExporterCheck.model_validate(r.json())
    assert body.kordoc_expected == kd.KORDOC_VERSION
    assert body.pdf_ok <= body.hwpx_ok


def test_check_reports_missing_node(monkeypatch):
    monkeypatch.setattr(kd, "find_node", lambda node_path=None: None)
    c = run_check()
    assert not c.node.ok and not c.hwpx_ok and not c.ok
    assert any("Node.js가 없습니다" in m for m in c.messages)


def test_check_reports_missing_kordoc(monkeypatch):
    monkeypatch.setattr(kd, "installed_version", lambda node_dir=None: None)
    c = run_check()
    assert not c.kordoc.ok and not c.hwpx_ok
    assert any("install_exporter" in m for m in c.messages)


# =============================================================================
# 통합: 고정 설치 kordoc (Node가 없으면 건너뜀)
# =============================================================================

def _kordoc() -> kd.Kordoc:
    try:
        return kd.Kordoc.locate()
    except kd.ExporterError as e:
        pytest.skip(f"내보내기 도구 없음(Node·kordoc): {e}")


def _browser():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"PDF 인쇄 브라우저 없음: {b.detail}")
    return b


def _section(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read("Contents/section0.xml").decode("utf-8")


def _paras(sec: str) -> list[str]:
    return [_text(sec[s:e]).strip() for s, e, d in _spans(sec, "hp:p") if d == 0]


@pytest.mark.exporter
def test_kordoc_pinned_and_regression():
    k = _kordoc()
    assert k.version() == kd.KORDOC_VERSION
    reg = json.loads(samples.REGRESS_FILE.read_text(encoding="utf-8"))
    assert samples.compute_fingerprints(k) == reg["fingerprints"], \
        "kordoc 출력이 회귀 표본과 다릅니다 — 버전을 올리기 전 결과를 사람이 확인하고 지문을 다시 쓰세요"


@pytest.mark.exporter
def test_export_plan_hwpx_structure(tmp_path):
    k = _kordoc()
    res = export_document(samples.PLAN, tmp_path, ExportOptions(module_id="plan", stem="plan_1", formats=["hwpx"]), kordoc=k)
    (main,) = [f for f in res.files if f.format == "hwpx"]
    assert k.validate(main.path) == []
    files = _read(main.path)
    sec = files["Contents/section0.xml"]
    text = "\n".join(_paras(sec))
    assert "<!--" not in text and "block:" not in text and "\\" not in text
    # 줄 머리 날짜가 번호 목록으로 먹히지 않고 연도까지 남는다
    assert "2027. 2. 4.(목) 내부결재 상신" in text
    # 금액 열만 오른쪽 정렬
    right = _right_ids(files["Contents/header.xml"])
    aligned = [_text(sec[s:e]).strip() for s, e, _ in _spans(sec, "hp:tc")
               if re.search(r'paraPrIDRef="(\d+)"', sec[s:e]).group(1) in right]
    assert aligned == ["200,000", "120,000", "160,000", "600,000", "1,080,000"]
    # 합계 행은 아래(total_row=bottom)
    cells = [_text(sec[s:e]).strip() for s, e, _ in _spans(sec, "hp:tc")]
    assert cells.index("합계") > cells.index("600,000")
    # 기본 서체 신명조, 메타데이터 제목
    assert 'face="신명조"' in files["Contents/header.xml"]
    assert "<opf:title>2027학년도 가상 연구성과 공유회 계획(안)</opf:title>" in files["Contents/content.hpf"]
    assert res.kordoc_version == kd.KORDOC_VERSION


@pytest.mark.exporter
def test_export_page_breaks(tmp_path):
    k = _kordoc()
    res = export_document(samples.PAGEBREAK, tmp_path, ExportOptions(module_id="scenario", stem="s_1", formats=["hwpx"]), kordoc=k)
    sec = _section(res.files[0].path)
    assert "〔쪽나눔〕" not in sec
    assert sec.count('pageBreak="1"') == 2
    top = [sec[s:e] for s, e, d in _spans(sec, "hp:p") if d == 0]
    broken = [_text(p).strip() for p in top if 'pageBreak="1"' in p[:120]]
    assert [t.lstrip("ⅠⅡⅢⅣ") for t in broken] == ["사회자 대본", "준비물 점검"]
    assert k.validate(res.files[0].path) == []


@pytest.mark.exporter
def test_export_official_outputs(tmp_path):
    k = _kordoc()
    res = export_document(samples.COOP, tmp_path,
                          ExportOptions(module_id="coop_letter", stem="coop_letter_1", formats=["hwpx"],
                                        official=OfficialHead(org="가상대학교")), kordoc=k)
    by = {(f.format, f.role): f.path for f in res.files}
    assert set(by) == {("txt", "main"), ("hwpx", "attachment"), ("hwpx", "main")}
    # 붙임 1은 독립 HWPX, 본문 미리보기에는 붙임 표가 없다
    att = "\n".join(_paras(_section(by[("hwpx", "attachment")])))
    assert "붙임 1 부서별 업무 협조 요청 내용" in att and "가상시설팀" in att
    main_paras = _paras(_section(by[("hwpx", "main")]))
    main = "\n".join(main_paras)
    assert "가상시설팀" not in main
    # 공문 두문(기관명·수신·제목)은 있고 결문(발신 명의·시행번호 등)은 없다
    assert "가  상  대  학  교" in main and "수신자 참조" in main
    assert "2027학년도 가상 연구성과 공유회 개최에 따른 업무 협조 요청" in main
    for foot in ("시행", "접수", "우편번호", "홈페이지", "공개구분"):
        assert foot not in main, foot
    # 원고의 '끝.'은 한 번만(기안문 프리셋이 덧붙이지 않음)
    assert main.count("끝.") == 1
    assert "수신  수신자 참조" not in main                     # 두문 줄이 본문에 두 번 찍히지 않음
    for p in by.values():
        if p.suffix == ".hwpx":
            assert k.validate(p) == []


@pytest.mark.exporter
def test_export_with_template(tmp_path):
    k = _kordoc()
    first = export_document(samples.PLAN, tmp_path / "t", ExportOptions(module_id="plan", stem="tmpl", formats=["hwpx"]), kordoc=k)
    tmpl = first.files[0].path
    res = export_document(samples.BUDGET, tmp_path, ExportOptions(module_id="budget_table", stem="b_1", formats=["hwpx"],
                                                                  template=tmpl), kordoc=k)
    files = _read(res.files[0].path)
    assert k.validate(res.files[0].path) == []
    assert "1,080,000" in "\n".join(_paras(files["Contents/section0.xml"]))
    assert "<opf:title>2027학년도 가상 연구성과 공유회 예산표</opf:title>" in files["Contents/content.hpf"]


@pytest.mark.exporter
def test_export_pdf_a4_and_last_line(tmp_path):
    k = _kordoc()
    b = _browser()
    res = export_document(samples.PAGEBREAK, tmp_path, ExportOptions(module_id="scenario", stem="s_2", formats=["hwpx", "pdf"]),
                          kordoc=k, browser=b)
    pdf = next(f.path for f in res.files if f.format == "pdf")
    boxes = pdf_page_boxes(pdf)
    svgs = sorted(res.pages_dir.glob("page_*.svg"))
    assert len(boxes) >= 1 and len(boxes) == len(svgs) == 3     # 쪽 나눔 2곳 → 3쪽
    for w, h in boxes:
        assert abs(w - 595.3) < 2 and abs(h - 841.9) < 2         # A4(pt)
    # 마지막 줄 문구가 마지막 쪽 그림에 있다(잘림 방지 — PDF는 같은 SVG를 인쇄)
    assert "2027. 3. 17.까지" in svgs[-1].read_text(encoding="utf-8").replace(" ", " ")
    assert pdf.read_bytes()[:5] == b"%PDF-"
    # PDF 글 자체에서도 확인(pdftotext가 있을 때만 — 없으면 위 SVG 확인으로 갈음)
    import shutil
    import subprocess
    tool = shutil.which("pdftotext")
    if tool:
        out = subprocess.run([tool, str(pdf), "-"], capture_output=True, text=True, timeout=60).stdout
        last_page = [pg for pg in out.split("\f") if pg.strip()][-1]
        # 글자 간격 때문에 띄어쓰기가 달라질 수 있어 공백을 빼고 비교한다
        assert "2027.3.17.까지" in re.sub(r"\s+", "", last_page)


DATE_LINES_MD = """# 2027학년도 가상 일정 안내

3. 18.(목) 행사 개최

10. 5.(화) 신청 마감

2027. 3월 중 개최

- 3. 17.(수) 리허설

1. 관련: 가상팀-1(2027. 2. 10.)

2. 목적
"""


@pytest.mark.exporter
@pytest.mark.parametrize("module_id", ["plan", "coop_letter"])
def test_export_month_day_lines_keep_numbers(tmp_path, module_id):
    """연도 없는 월·일 줄과 '연도. 월' 줄이 번호로 먹히지 않고 HWPX 본문에 그대로 남는다(보고서형·기안문)."""
    k = _kordoc()
    res = export_document(DATE_LINES_MD, tmp_path, ExportOptions(module_id=module_id, stem="d_1", formats=["hwpx"]),
                          kordoc=k)
    main = next(f.path for f in res.files if f.format == "hwpx" and f.role == "main")
    files = _read(main)
    sec = files["Contents/section0.xml"]
    assert mdp.DATE_GUARD not in sec and mdp.DATE_GUARD not in files["Preview/PrvText.txt"]
    paras = _paras(sec)
    for want in ("3. 18.(목) 행사 개최", "10. 5.(화) 신청 마감", "2027. 3월 중 개최", "3. 17.(수) 리허설"):
        assert any(p.replace("\t", " ").endswith(want) for p in paras), (want, paras)
    assert "\\" not in "\n".join(paras)
    assert k.validate(main) == []


@pytest.mark.exporter
def test_export_venue_skeleton_attachment_title(tmp_path):
    k = _kordoc()
    res = export_document(VENUE_MD, tmp_path, ExportOptions(module_id="venue", stem="venue_3", formats=["hwpx"]), kordoc=k)
    by = {(f.format, f.role): f.path for f in res.files}
    assert set(by) == {("txt", "main"), ("hwpx", "attachment"), ("hwpx", "main")}
    att_files = _read(by[("hwpx", "attachment")])
    att = "\n".join(_paras(att_files["Contents/section0.xml"]))
    assert "붙임 장비·집기 요청 내용" in att and "붙임 1" not in att and "부서별" not in att
    assert "의자" in att
    assert "<opf:title>붙임 장비·집기 요청 내용</opf:title>" in att_files["Contents/content.hpf"]


@pytest.mark.exporter
def test_export_money_hangul_total_right_aligned(tmp_path):
    k = _kordoc()
    md = ("# 가상 예산표\n\n| 비목 | 산출 | 금액(원) |\n|---|---|---|\n| 다과비 | 5,000원×40명 | 200,000 |\n"
          "| 현수막 | 80,000원×2개 | 160,000 |\n| 합계 | | 금360,000원(금삼십육만원) |\n")
    res = export_document(md, tmp_path, ExportOptions(module_id="budget_table", stem="b_9", formats=["hwpx"]), kordoc=k)
    files = _read(res.files[0].path)
    right = _right_ids(files["Contents/header.xml"])
    sec = files["Contents/section0.xml"]
    aligned = [_text(sec[s:e]).strip() for s, e, _ in _spans(sec, "hp:tc")
               if re.search(r'paraPrIDRef="(\d+)"', sec[s:e]).group(1) in right]
    assert aligned == ["200,000", "160,000", "금360,000원(금삼십육만원)"]


@pytest.mark.exporter
def test_export_official_via_line_goes_to_doc_head(tmp_path):
    k = _kordoc()
    md = ("수신  가상시설팀장\n(경유)  가상단과대학장\n제목  가상 장소 사용 협조 요청\n\n"
          "1. 가상 행사를 개최하고자 합니다.  끝.\n")
    res = export_document(md, tmp_path, ExportOptions(module_id="coop_letter", stem="v_1", formats=["hwpx"],
                                                      official=OfficialHead(org="가상대학교")), kordoc=k)
    main = next(f.path for f in res.files if f.format == "hwpx")
    paras = _paras(_section(main))
    text = "\n".join(paras)
    assert "(경유)" in text and "가상단과대학장" in text
    assert text.count("가상단과대학장") == 1                       # 두문에만, 본문에 다시 찍히지 않음
    assert not any(p.startswith("(경유)") and "가상단과대학장" in p for p in paras)   # 원고 줄 그대로가 아님
    assert text.count("가상 장소 사용 협조 요청") == 1


@pytest.mark.exporter
def test_export_venue_letter_no_box_overflow(tmp_path):
    """venue 공문 문단이 □ 항목으로 찍혀 □ 한 줄 경고가 나던 문제: 공문 번호(1. 가.)로 찍히고 경고가 없다."""
    k = _kordoc()
    res = export_document(VENUE_MD, tmp_path, ExportOptions(module_id="venue", stem="venue_5", formats=["hwpx"]), kordoc=k)
    main = next(f for f in res.files if f.format == "hwpx" and f.role == "main")
    assert not any("□ 항목" in w for w in main.warnings), main.warnings
    paras = [p.replace("\t", " ") for p in _paras(_section(main.path))]
    assert any(p.startswith("1. 2027학년도 가상 연구성과 공유회를") for p in paras), paras
    assert any(p.startswith("가. 행사명:") for p in paras) and any(p.startswith("마. 지원 요청:") for p in paras)
    assert k.validate(main.path) == []


@pytest.mark.exporter
def test_export_pdf_title(tmp_path):
    k = _kordoc()
    b = _browser()
    res = export_document(samples.PLAN, tmp_path, ExportOptions(module_id="plan", stem="plan_t", formats=["pdf"],
                                                                 title="가상 공유회 계획(안)"), kordoc=k, browser=b)
    pdf = next(f.path for f in res.files if f.format == "pdf")
    data = pdf.read_bytes()
    want = "가상 공유회 계획(안)".encode("utf-16-be").hex().upper()
    m = re.search(rb"/Title\s*<FEFF([0-9A-Fa-f]+)>", data)
    assert m and m.group(1).decode().upper() == want, data[:0]
    assert b"pages.html" not in data
