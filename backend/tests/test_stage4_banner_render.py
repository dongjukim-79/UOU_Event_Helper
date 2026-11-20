"""현수막·배너(B) 렌더 통합 시험 — docs/stage4-design.md 3-2 '출력'(질문 17), 4-5 축척 PDF, 9장 '발주 지시서'.

헤드리스 Chromium(find_browser)과 앱 밖 글꼴(fonts.resolve_vendor — 윤고딕 또는 앱 동봉 Pretendard)이 있어야 돈다.
없으면 건너뛴다(3단계 렌더 시험과 같은 규칙). pdfinfo·pdffonts가 없으면 그 단언만 건너뛴다. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import re
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from app.contracts import BannerInputs, PromoInputs, Settings
from app.exporter.pdf import find_browser
from app.promo import banner as bn
from app.promo import order as po
from app.promo import store as ps
from test_stage4_banner import POSTER, _order, item, make_event, write_items, write_poster

MM_PT = 72 / 25.4


@pytest.fixture(scope="module")
def font():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    from app.printing import fonts as pfonts
    from app.promo import render as R
    try:
        return R.RenderFont.of(pfonts.resolve_vendor(Settings()))
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def pdf_pages(path: Path) -> tuple[int, float, float] | None:
    exe = shutil.which("pdfinfo")
    if not exe:
        return None
    out = subprocess.run([exe, str(path)], capture_output=True, text=True, timeout=30).stdout
    pages = int(re.search(r"Pages:\s+(\d+)", out).group(1))
    w, h = (float(x) for x in re.search(r"Page size:\s+([\d.]+) x ([\d.]+) pts", out).groups())
    return pages, w, h


def test_items_render_scale_pdf_png_txt(tmp_path, font):
    """가로 현수막 1:10 PDF(500×90mm)·X배너 1:1 PDF(600×1800mm)·확인용 PNG 긴 변 4,000px·문구 txt."""
    _, event, folder = make_event(tmp_path)
    write_poster(folder, POSTER, qr_url="https://forms.gle/AbCdEfGh1234567")
    write_items(folder, item(id="s"), item(id="x", kind="X배너", w=600, h=1800, show_qr=True),
                item(id="p", kind="포토존", w=2400, h=2400))
    inputs: BannerInputs = ps.read_inputs(folder, "banner")
    targets = bn.draft_items(inputs)
    assert [n for n, _ in targets] == [1, 2]                     # 포토존은 지시서 행만
    snap = ps.take_snapshot(event, folder, "banner")
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    res = bn.render_items(event, folder, Settings(), targets, tmp, font=font)
    meta = bn.commit_renders(event, folder, res, snap, font.sha256)
    exp = ps.exports_dir(folder, "banner")
    names = sorted(p.name for p in exp.iterdir())
    assert names == sorted(["현수막_01_5000x900_1-10.pdf", "현수막_01_5000x900.png", "현수막_01_5000x900_문구.txt",
                            "X배너_02_600x1800_1-1.pdf", "X배너_02_600x1800.png", "X배너_02_600x1800_문구.txt"])
    assert max(png_size(exp / "현수막_01_5000x900.png")) == pytest.approx(4000, abs=2)
    assert max(png_size(exp / "X배너_02_600x1800.png")) == pytest.approx(4000, abs=2)
    for name, (w_mm, h_mm) in (("현수막_01_5000x900_1-10.pdf", (500, 90)), ("X배너_02_600x1800_1-1.pdf", (600, 1800))):
        got = pdf_pages(exp / name)
        if got is None:
            break
        pages, w, h = got
        assert pages == 1 and abs(w / MM_PT - w_mm) <= 0.5 and abs(h / MM_PT - h_mm) <= 0.5, (name, got)
    txt = (exp / "현수막_01_5000x900_문구.txt").read_text(encoding="utf-8")
    assert "가상 연구성과 공유회" in txt and "2026. 12. 4.(금) 14:00~17:00" in txt
    # 측정: 맞춤 고리 뒤 넘침·겹침·슬롯 오류 없음, QR 켠 X배너는 QR 자리를 잼
    for r in res:
        bad = [f for f in r.findings if f.level == "오류"]
        assert not bad, [f.message for f in bad]
    assert res[1].render.result.issues is not None and res[1].built.slots == ["logo", "qr"]
    # 기록: 출력·판형 결과·바뀜 기준
    assert {e.format for e in meta.promo_exports} == {"pdf", "png", "txt"}
    pdfs = {e.file: e.scale for e in meta.promo_exports if e.format == "pdf"}
    assert pdfs == {"현수막_01_5000x900_1-10.pdf": 0.1, "X배너_02_600x1800_1-1.pdf": 1.0}
    assert all(e.from_sha256 == ps.current_sha(folder, "poster") for e in meta.promo_exports)
    assert len(meta.format_results) == 2 and all((ps.artifact_dir(folder, "banner") / f).is_file()
                                                  for f in meta.format_results)
    assert "@inputs" in meta.field_hashes and meta.artifact_hashes["poster"] == ps.current_sha(folder, "poster")
    assert set(meta.finding_counts) == {"오류", "주의", "정보"}
    assert not list(tmp.iterdir()) or all(p.suffix == ".png" and "thumb" in p.name for p in tmp.iterdir())
    # 다시 내면 덮어쓰지 않는다
    res2 = bn.render_items(event, folder, Settings(), targets[:1], tmp, font=font)
    bn.commit_renders(event, folder, res2, snap, font.sha256)
    assert (exp / "현수막_01_5000x900_1-10_02.pdf").is_file()
    # 지시서: 붙임에 마지막 출력만
    files = [p.name for p in po._attachment_files(folder, ps.read_inputs(folder, "banner"))]
    assert "현수막_01_5000x900_1-10_02.pdf" in files and "현수막_01_5000x900_1-10.pdf" not in files


def test_order_pdf_font_and_zip(tmp_path, font):
    """지시서 PDF(A4)·글꼴이 앱 밖 글꼴(Type 3 아님)·메일 본문·붙임 zip(Pretendard면 fonts/LICENSE)."""
    _, event, folder = make_event(tmp_path)
    write_items(folder, item(outdoor=True, mount="지주", w=700, h=1500), item(id="p", kind="바닥 스티커", w=1000, h=1000))
    bn.write_order(folder, _order())
    tmp = tmp_path / "o"
    tmp.mkdir()
    out = po.render_order(event, folder, Settings(), tmp)
    assert out.pdf.name == "발주지시서_2026-12-04.pdf" and out.pdf.stat().st_size > 1000
    assert out.font_sha == font.sha256
    assert not [f for f in out.findings if f.level == "오류"], [f.message for f in out.findings]
    got = pdf_pages(out.pdf)
    if got is not None:
        _, w, h = got
        assert abs(w / MM_PT - 210) <= 0.5 and abs(h / MM_PT - 297) <= 0.5
    t3 = po.pdf_type3_fonts(out.pdf)
    if t3 is not None:
        assert t3 == []
        listing = subprocess.run([shutil.which("pdffonts"), str(out.pdf)], capture_output=True, text=True).stdout
        fam = {"brand": "YD", "pretendard": "Pretendard"}.get(out.font_kind)   # 윤고딕 PS 이름은 YDVYGO…
        if fam:
            assert fam in listing
            # 앱 글꼴에 없는 글자가 시스템 글꼴로 대체되지 않는다(E2E 2026-11-17: 제목의 '—'가 윤고딕에 없어
            # Helvetica-Bold가 실렸다)
            embedded = [ln.split()[0] for ln in listing.splitlines()[2:] if ln.strip()]
            assert embedded and all(fam in n for n in embedded), embedded
    mail = out.mail.read_text(encoding="utf-8")
    assert "지정게시대" in mail and "조명(전기)" in mail and "DIC 643" in mail
    names = zipfile.ZipFile(out.zip).namelist()
    assert names[0] == "발주지시서_2026-12-04.pdf"
    assert ("fonts/LICENSE" in names) is (out.font_kind == "pretendard")
    # 붙임으로 묶은 PDF 원문에 스크립트·외부 주소가 없다
    assert b"/JavaScript" not in out.pdf.read_bytes()
    assert PromoInputs  # 포스터 입력 없이도 지시서는 나간다
