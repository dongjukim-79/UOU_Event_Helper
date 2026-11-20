"""4단계 글꼴(F) 시험 — docs/stage4-design.md 질문 10·11, 11-2의 2번, 9장 '글꼴'.

- 앱 동봉 Pretendard TTF 3종 + LICENSE가 원본 그대로 있다(고지 파일의 해시와 같다).
- 고르는 순서: 윤고딕(400·600·700) → 동봉 Pretendard → 설정 font_dirs → 시스템 → 맑은 고딕.
- vendor_font: "brand"(기본)는 윤고딕 먼저, "pretendard"는 resolve(include_brand=False).
- 가족 이름 'UEH Brand' + 별칭 'UEH Print', route용 주소·공급 이름.
- 통합(브라우저·pdffonts가 있을 때만): 동봉 TTF가 PDF에 Type 3가 아닌 CID TrueType으로 들어간다.
  3단계 명패도 윤고딕이 없으면 동봉 Pretendard로 같은 형식이 된다.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.contracts import PrintRequest, Settings
from app.exporter.pdf import find_browser
from app.printing import fonts
from app.printing import store as pst
from app.printing.html_pdf import html_to_pdf
from app.printing.service import run_print
from print_support import make_event, sample_people, write_roster

TTF = b"\x00\x01\x00\x00" + b"\x00" * 60
OTF = b"OTTO" + b"\x00" * 60

BUNDLED = Path(fonts.__file__).resolve().parents[1] / "assets" / "fonts" / "pretendard"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# =============================================================================
# 동봉 파일
# =============================================================================

def test_bundled_pretendard_files_are_original():
    assert fonts.BUNDLED_DIR == BUNDLED and fonts.bundled_dir() == BUNDLED
    names = sorted(p.name for p in BUNDLED.iterdir())
    assert names == ["LICENSE", "Pretendard-Bold.ttf", "Pretendard-Regular.ttf", "Pretendard-SemiBold.ttf",
                     "THIRD_PARTY_NOTICES.md"]
    notice = (BUNDLED / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    listed = dict(re.findall(r"\| `([^`]+)` \|[^\n]*\| `([0-9a-f]{64})` \|", notice))
    assert set(listed) == {"Pretendard-Regular.ttf", "Pretendard-SemiBold.ttf", "Pretendard-Bold.ttf", "LICENSE"}
    for name, sha in listed.items():
        assert _sha(BUNDLED / name) == sha, name                     # 원본 그대로(고치거나 서브셋하지 않음)
    for name in ("Pretendard-Regular.ttf", "Pretendard-SemiBold.ttf", "Pretendard-Bold.ttf"):
        assert (BUNDLED / name).read_bytes()[:4] == b"\x00\x01\x00\x00"   # TrueType
    lic = (BUNDLED / "LICENSE").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in lic and "Reserved Font Name Pretendard" in lic
    assert fonts.bundled_license() == BUNDLED / "LICENSE"


# =============================================================================
# 고르는 순서
# =============================================================================

@pytest.fixture
def no_system(monkeypatch):
    monkeypatch.setattr(fonts, "_system_dirs", lambda: [])
    fonts._SHA_CACHE.clear()


def _brand(tmp_path: Path, *, semibold: bool = True) -> Path:
    d = tmp_path / "brand"
    d.mkdir()
    (d / "YDYGO135.ttf").write_bytes(TTF)
    if semibold:
        (d / "YDYGO155.ttf").write_bytes(TTF + b"6")
    (d / "YDYGO165.ttf").write_bytes(TTF + b"7")
    return d


def test_brand_has_600_and_comes_first(tmp_path, no_system):
    got = fonts.resolve(Settings(brand_font_dir=str(_brand(tmp_path))))
    assert got.label.startswith("학교 서체") and got.kind == "brand" and got.source == "brand"
    assert [(p.name, w) for p, w in got.faces] == [("YDYGO135.ttf", 400), ("YDYGO155.ttf", 600),
                                                   ("YDYGO165.ttf", 700)]
    assert got.weights == [400, 600, 700] and got.license is None
    assert got.files() == {"brand-400.ttf": got.faces[0][0], "brand-600.ttf": got.faces[1][0],
                           "brand-700.ttf": got.faces[2][0]}


def test_brand_without_600_still_used(tmp_path, no_system):
    got = fonts.resolve(Settings(brand_font_dir=str(_brand(tmp_path, semibold=False))))
    assert got.kind == "brand" and got.weights == [400, 700]


def test_no_brand_uses_bundled_pretendard_before_user_and_system(tmp_path, monkeypatch, no_system):
    user = tmp_path / "user"
    user.mkdir()
    (user / "Pretendard-Regular.ttf").write_bytes(TTF)
    sysd = tmp_path / "sys"
    sysd.mkdir()
    (sysd / "Pretendard-Regular.otf").write_bytes(OTF)
    monkeypatch.setattr(fonts, "_system_dirs", lambda: [sysd])
    s = Settings(brand_font_dir=str(tmp_path / "없음"))
    s.exporter.font_dirs = [str(user)]
    got = fonts.resolve(s)
    assert got.label == "Pretendard" and got.kind == "pretendard" and got.source == "bundled"
    assert [(p.parent, p.name, w) for p, w in got.faces] == [
        (BUNDLED, "Pretendard-Regular.ttf", 400), (BUNDLED, "Pretendard-SemiBold.ttf", 600),
        (BUNDLED, "Pretendard-Bold.ttf", 700)]
    assert got.license == BUNDLED / "LICENSE"
    assert list(got.files()) == ["pretendard-400.ttf", "pretendard-600.ttf", "pretendard-700.ttf"]
    # 동봉이 없으면 설정 폴더 → 시스템
    monkeypatch.setattr(fonts, "BUNDLED_DIR", tmp_path / "동봉없음")
    got = fonts.resolve(s)
    assert got.source == "user" and got.faces == [(user / "Pretendard-Regular.ttf", 400)] and got.license is None
    s.exporter.font_dirs = []
    got = fonts.resolve(s)
    assert got.source == "system" and got.faces[0][0].suffix == ".otf"
    assert "format('opentype')" in got.css()


def test_user_dir_prefers_ttf_over_otf(tmp_path, monkeypatch, no_system):
    monkeypatch.setattr(fonts, "BUNDLED_DIR", tmp_path / "동봉없음")
    user = tmp_path / "user"
    user.mkdir()
    for stem in ("Regular", "SemiBold", "Bold"):
        (user / f"Pretendard-{stem}.otf").write_bytes(OTF + stem.encode())
        (user / f"Pretendard-{stem}.ttf").write_bytes(TTF + stem.encode())
    s = Settings(brand_font_dir=str(tmp_path / "없음"))
    s.exporter.font_dirs = [str(user)]
    got = fonts.resolve(s)
    assert [p.suffix for p, _ in got.faces] == [".ttf"] * 3 and got.weights == [400, 600, 700]


def test_bundled_missing_and_nothing_else_is_error(tmp_path, monkeypatch, no_system):
    monkeypatch.setattr(fonts, "BUNDLED_DIR", tmp_path / "동봉없음")
    assert fonts.bundled_dir() is None and fonts.bundled_license() is None
    with pytest.raises(fonts.FontNotFound):
        fonts.resolve(Settings(brand_font_dir=str(tmp_path / "없음")))
    # 맑은 고딕은 마지막
    win = tmp_path / "win"
    win.mkdir()
    (win / "malgun.ttf").write_bytes(TTF)
    monkeypatch.setattr(fonts, "_system_dirs", lambda: [win])
    got = fonts.resolve(Settings(brand_font_dir=str(tmp_path / "없음")))
    assert got.label == "맑은 고딕" and got.kind == "malgun" and got.license is None


def test_vendor_font_brand_default_and_pretendard(tmp_path, no_system):
    s = Settings(brand_font_dir=str(_brand(tmp_path)))
    assert s.promo.vendor_font == "brand"
    assert fonts.resolve_vendor(s).kind == "brand"                       # 질문 10 확정 (b): 모두 윤고딕
    s.promo.vendor_font = "pretendard"
    got = fonts.resolve_vendor(s)
    assert got.kind == "pretendard" and got.source == "bundled"           # resolve(include_brand=False)
    assert got.sha256 == fonts.resolve(s, include_brand=False).sha256
    # 윤고딕이 없는 PC: brand여도 동봉 Pretendard — 앱 안팎이 같은 글꼴
    s2 = Settings(brand_font_dir=str(tmp_path / "없음"))
    assert fonts.resolve_vendor(s2).sha256 == fonts.resolve(s2).sha256
    assert fonts.resolve_vendor(s2).source == "bundled"


def test_sha_changes_with_files_and_600(tmp_path, no_system):
    d = _brand(tmp_path, semibold=False)
    s = Settings(brand_font_dir=str(d))
    a = fonts.resolve(s).sha256
    (d / "YDYGO155.ttf").write_bytes(TTF + b"6")
    fonts._SHA_CACHE.clear()
    b = fonts.resolve(s).sha256
    assert a != b                                                         # 굵기가 늘면 '글꼴 다름'
    (d / "YDYGO155.ttf").write_bytes(TTF + b"x" * 9)
    fonts._SHA_CACHE.clear()
    assert fonts.resolve(s).sha256 != b                                   # 파일이 바뀌면 해시가 바뀐다


def test_css_family_alias_and_route_urls(tmp_path, no_system):
    got = fonts.resolve(Settings(brand_font_dir=str(_brand(tmp_path))))
    css = got.css()
    assert css.count("@font-face") == 6                                   # 3굵기 × (UEH Brand, UEH Print)
    assert css.count("font-family:'UEH Brand'") == 3 and css.count("font-family:'UEH Print'") == 3
    assert "file://" in css and "font-weight:600" in css
    assert got.stack == "'UEH Brand',sans-serif" and fonts.FAMILY == "UEH Brand"
    only = got.css(lambda p, w: f"fonts/{got.served_name(p, w)}", families=(fonts.FAMILY,))
    assert only.count("@font-face") == 3 and "file://" not in only
    assert "url('fonts/brand-400.ttf') format('truetype')" in only and "UEH Print" not in only


# =============================================================================
# 통합: 동봉 TTF의 PDF 글꼴 형식(브라우저·pdffonts가 있을 때만)
# =============================================================================

def _browser():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"PDF 인쇄 브라우저 없음: {b.detail}")
    return b


def _pdffonts(pdf: Path) -> list[str]:
    if not shutil.which("pdffonts"):
        pytest.skip("pdffonts 없음")
    out = subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True).stdout
    return [ln for ln in out.splitlines()[2:] if ln.strip()]


def _bundled_only(tmp_path) -> Settings:
    return Settings(brand_font_dir=str(tmp_path / "없음"))


def test_bundled_ttf_embeds_as_cid_truetype_not_type3(tmp_path, monkeypatch):
    monkeypatch.setattr(fonts, "_system_dirs", lambda: [])
    b = _browser()
    f = fonts.resolve(_bundled_only(tmp_path))
    assert f.source == "bundled"
    doc = (f"<!doctype html><html><head><meta charset='utf-8'><style>{f.css()}@page{{size:210mm 297mm;margin:0}}"
           f"body{{font-family:{f.stack}}}</style></head><body><p style='font-weight:400'>가상 연구성과 공유회</p>"
           "<p style='font-weight:600'>가상 홍보 포스터</p><p style='font-weight:700'>가상 행사 2026</p>"
           "</body></html>")
    res = html_to_pdf(doc, tmp_path / "p.pdf", title="글꼴 시험", browser=b)
    assert {"UEH Brand 400", "UEH Brand 600", "UEH Brand 700"} <= set(res.fonts)
    rows = _pdffonts(tmp_path / "p.pdf")
    assert len(rows) == 3, rows
    assert all("CID TrueType" in r and " yes " in r for r in rows), rows
    assert not any("Type 3" in r for r in rows)
    names = " ".join(rows)
    assert "Pretendard-Regular" in names and "Pretendard-SemiBold" in names and "Pretendard-Bold" in names


def test_nameplate_without_brand_uses_bundled_ttf(tmp_path, monkeypatch):
    """3단계 회귀: 윤고딕이 없는 PC의 명패가 동봉 Pretendard(Type 3 아님)로 나가고, 글꼴 해시가 고정된다."""
    monkeypatch.setattr(fonts, "_system_dirs", lambda: [])
    b = _browser()
    s = _bundled_only(tmp_path)
    store, event, folder = make_event(tmp_path)
    write_roster(folder, sample_people())
    out = run_print(event, folder, "nameplate", PrintRequest(), s, browser=b)
    meta = pst.read_meta(folder, "nameplate")
    assert meta.font_label == "Pretendard" and meta.font_sha256 == fonts.resolve(s).sha256
    assert pst.read_inputs(folder, "nameplate").font_sha256 == meta.font_sha256
    rows = _pdffonts(pst.files_dir(folder, "nameplate") / out.files[0])
    assert rows and not any("Type 3" in r for r in rows) and all("CID TrueType" in r for r in rows), rows
