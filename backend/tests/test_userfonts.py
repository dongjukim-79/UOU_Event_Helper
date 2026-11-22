"""설정 > 글꼴(피드백 1.6) — 글꼴 넣기·빼기 API, 학교 서체 알아보기, 인쇄·HWPX→PDF 반영, 내장 공휴일 API.

진짜 상용 글꼴 대신 name·OS/2 표만 든 가짜 TTF를 만들어 쓴다(글자 모양은 없다 — 브라우저로 그리지 않는다).
"""
from __future__ import annotations

import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_mod
from app.api import brand as brand_api
from app.contracts import ExporterSettings, Settings
from app.exporter import pdf as pdf_mod
from app.main import HEADER, create_app
from app.printing import fonts as pfonts
from app.printing import userfonts as uf

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


def fake_ttf(families: dict[int, str], *, weight: int = 400, italic: bool = False,
             magic: bytes = b"\x00\x01\x00\x00", pad: bytes = b"") -> bytes:
    """name 표(언어 코드 → 가족 이름, Windows 유니코드)와 OS/2 표만 든 TTF."""
    recs, strs = [], b""
    for lang, fam in families.items():
        raw = fam.encode("utf-16-be")
        recs.append((3, 1, lang, 1, len(raw), len(strs)))
        strs += raw
    name = struct.pack(">HHH", 0, len(recs), 6 + 12 * len(recs))
    for r in recs:
        name += struct.pack(">HHHHHH", *r)
    name += strs
    os2 = bytearray(78)
    struct.pack_into(">H", os2, 4, weight)
    struct.pack_into(">H", os2, 62, 1 if italic else 0x40)
    tables = [(b"OS/2", bytes(os2)), (b"name", name)]
    head = magic + struct.pack(">HHHH", len(tables), 0, 0, 0)
    off = len(head) + 16 * len(tables)
    dir_, body = b"", b""
    for tag, data in tables:
        dir_ += tag + struct.pack(">III", 0, off + len(body), len(data))
        body += data + b"\x00" * ((4 - len(data) % 4) % 4)
    return head + dir_ + body + pad


HCR = fake_ttf({0x0412: "함초롬바탕", 0x0409: "HCR Batang"})


@pytest.fixture(autouse=True)
def no_repo_fonts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brand_api, "DEFAULT_FONT_DIR", tmp_path / "no-repo-fonts")


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


def client(cfg: Path, s: Settings | None = None) -> TestClient:
    settings_mod.save(s or Settings(), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


def put(c: TestClient, name: str, data: bytes):
    return c.post("/api/fonts", files={"file": (name, data, "font/ttf")})


# ---- 글꼴 파일 읽기 ----------------------------------------------------------------------------

def test_read_meta_families_weight_italic():
    m = uf.read_meta(fake_ttf({0x0412: "함초롬바탕", 0x0409: "HCR Batang"}, weight=700, italic=True))
    assert m.families == ["함초롬바탕", "HCR Batang"]
    assert m.weight == 700 and m.italic


def test_read_meta_bundled_pretendard():
    p = pfonts.BUNDLED_DIR / "Pretendard-Bold.ttf"
    if not p.is_file():
        pytest.skip("동봉 Pretendard 없음")
    m = uf.read_meta(p.read_bytes())
    assert "Pretendard" in m.families and m.weight == 700


def test_read_meta_broken_is_empty():
    assert uf.read_meta(b"\x00\x01\x00\x00").families == []
    assert uf.read_meta(b"").families == []


# ---- 넣기·빼기 API ------------------------------------------------------------------------------

def test_upload_list_delete(cfg: Path):
    c = client(cfg)
    r = put(c, "HCRBatang.ttf", HCR)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "added" and body["name"] == "HCRBatang.ttf"
    assert (cfg / "fonts" / "HCRBatang.ttf").read_bytes() == HCR
    fonts = c.get("/api/fonts").json()["fonts"]
    assert fonts[0]["families"] == ["함초롬바탕", "HCR Batang"]
    assert c.delete("/api/fonts/HCRBatang.ttf").status_code == 204
    assert c.get("/api/fonts").json()["fonts"] == []
    assert c.delete("/api/fonts/HCRBatang.ttf").status_code == 404


def test_upload_rejects_wrong_type_and_magic(cfg: Path):
    c = client(cfg)
    r = put(c, "readme.txt", b"hello")
    assert r.status_code == 422 and "글꼴 파일" in r.json()["error"]
    r = put(c, "fake.ttf", b"PK\x03\x04zip")
    assert r.status_code == 422 and "글꼴 파일이 아닙니다" in r.json()["error"]
    assert not (cfg / "fonts" / "fake.ttf").exists()


def fake_ttc(*fonts: bytes) -> bytes:
    """TTF 여러 개를 .ttc로 묶는다(표 위치를 묶음 안 위치로 고친다)."""
    head_len = 12 + 4 * len(fonts)
    out, offs = b"", []
    for f in fonts:
        base = head_len + len(out)
        offs.append(base)
        num = struct.unpack_from(">H", f, 4)[0]
        fb = bytearray(f)
        for i in range(num):
            rec = 12 + i * 16
            off = struct.unpack_from(">I", fb, rec + 8)[0]
            struct.pack_into(">I", fb, rec + 8, off + base)
        out += bytes(fb)
    return b"ttcf" + struct.pack(">HHI", 1, 0, len(fonts)) + b"".join(struct.pack(">I", o) for o in offs) + out


def test_upload_rejects_junk_with_font_magic(cfg: Path):
    """매직 바이트만 맞는 쓰레기 파일은 표 목록·name 표를 읽어 보고 거부한다."""
    c = client(cfg)
    for name, data in [
        ("junk.ttf", b"\x00\x01\x00\x00" + b"\xff" * 400),            # 표 개수가 엉터리
        ("junk.otf", b"OTTO" + b"\x00" * 400),                         # 표 0개
        ("tiny.ttf", b"\x00\x01\x00\x00" + b"\x00" * 20),              # 최소 크기 미만
        ("noname.ttf", fake_ttf({})),                                  # name 표에 가족 이름이 없음
        ("cut.ttf", HCR[:60] + b"\x00" * 60),                          # 표가 파일 밖을 가리킨다
        ("junk.ttc", b"ttcf" + b"\x00\x01\x00\x00" + b"\x00\x00\x00\x01" + b"\x00\x00\x03\xe8" + b"\x00" * 200),
    ]:
        r = put(c, name, data)
        assert r.status_code == 422, (name, r.text)
        assert "글꼴 파일이 아니거나 손상됐습니다" in r.json()["error"], name
        assert not (cfg / "fonts" / name).exists()
    with pytest.raises(uf.FontUploadError):
        uf.validate_font(b"")


def test_upload_ttc_reads_first_font(cfg: Path):
    c = client(cfg)
    ttc = fake_ttc(fake_ttf({0x0412: "가상바탕", 0x0409: "Gasang Batang"}), fake_ttf({0x409: "Second"}))
    assert uf.validate_font(ttc).families == ["가상바탕", "Gasang Batang"]
    r = put(c, "Gasang.ttc", ttc)
    assert r.status_code == 200, r.text
    assert c.get("/api/fonts").json()["fonts"][0]["families"] == ["가상바탕", "Gasang Batang"]


def test_long_korean_name_cut_by_utf8_bytes_keeps_ext(cfg: Path):
    """긴 한글 이름은 글자 수가 아니라 UTF-8 바이트(200 이하)로 자르고 확장자를 지킨다."""
    long = "가" * 150 + ".TTF"                       # 450바이트 + 확장자
    got = uf.clean_name(long)
    assert got.endswith(".ttf")
    assert len(got.encode("utf-8")) <= uf.MAX_NAME_BYTES
    assert got == "가" * 65 + ".ttf"                  # 196 + 4 = 200바이트, 글자 중간에서 끊지 않는다
    mixed = "a" + "한" * 100 + ".otf"
    m = uf.clean_name(mixed)
    assert len(m.encode("utf-8")) <= uf.MAX_NAME_BYTES and m.endswith(".otf")
    m.encode("utf-8").decode("utf-8")                # 깨진 글자 없음
    assert uf.clean_name("짧은이름.ttf") == "짧은이름.ttf"
    c = client(cfg)
    r = put(c, long, HCR)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == got and (cfg / "fonts" / got).is_file()
    # 같은 이름의 다른 글꼴은 ' (2)'가 붙어도 파일 시스템 한도 안
    r2 = put(c, long, fake_ttf({0x409: "Other"})).json()
    assert r2["status"] == "renamed" and len(r2["name"].encode("utf-8")) <= 255


def test_upload_size_cap(cfg: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(uf, "MAX_FONT_BYTES", 1000)
    c = client(cfg)
    r = put(c, "big.ttf", fake_ttf({0x409: "Big"}, pad=b"\x00" * 2000))
    assert r.status_code == 413
    assert not (cfg / "fonts" / "big.ttf").exists()


def test_upload_folder_path_keeps_only_name(cfg: Path):
    c = client(cfg)
    r = put(c, "../../etc/HCR.ttf", HCR)
    assert r.status_code == 200 and r.json()["name"] == "HCR.ttf"
    assert (cfg / "fonts" / "HCR.ttf").is_file()


def test_same_name_same_bytes_and_different_bytes(cfg: Path):
    c = client(cfg)
    put(c, "A.ttf", HCR)
    assert put(c, "A.ttf", HCR).json()["status"] == "same"
    other = fake_ttf({0x409: "Other"})
    r = put(c, "A.ttf", other).json()
    assert r["status"] == "renamed" and r["name"] == "A (2).ttf"
    assert put(c, "A.ttf", other).json()["status"] == "same"


def test_brand_by_name_replaces_and_feeds_brand_css(cfg: Path):
    c = client(cfg)
    one = fake_ttf({0x409: "YDYGO135"})
    assert put(c, "YDYGO135.ttf", one).json()["status"] == "added"
    lst = c.get("/api/fonts").json()
    assert lst["brand_ready"] and lst["brand_source"] == "fonts"
    assert lst["fonts"][0]["brand_weight"] == 400
    two = fake_ttf({0x409: "YDYGO135 new"})
    r = put(c, "YDYGO135.ttf", two).json()
    assert r["status"] == "replaced" and r["name"] == "YDYGO135.ttf"
    css = c.get("/api/brand/fonts.css").text
    assert 'url("/api/brand/fonts/YDYGO135.ttf")' in css
    assert c.get("/api/brand/fonts/YDYGO135.ttf").content == two


def test_legacy_brand_dir_wins_and_is_reported(cfg: Path, tmp_path: Path):
    old = tmp_path / "old-brand"
    old.mkdir()
    (old / "YDYGO135.ttf").write_bytes(b"\x00\x01\x00\x00old")
    c = client(cfg, Settings(brand_font_dir=str(old), exporter=ExporterSettings(font_dirs=[str(tmp_path / "x")])))
    put(c, "YDYGO135.ttf", fake_ttf({0x409: "new"}))
    lst = c.get("/api/fonts").json()
    assert lst["legacy_brand_dir"] == str(old) and lst["brand_source"] == "legacy"
    assert lst["legacy_font_dirs"] == [str(tmp_path / "x")]
    assert c.get("/api/brand/fonts/YDYGO135.ttf").content == b"\x00\x01\x00\x00old"


def test_empty_legacy_brand_dir_yields_to_uploaded(cfg: Path, tmp_path: Path):
    """예전 폴더에 윤고딕이 없고 설정 > 글꼴에 넣었으면 넣은 것을 쓴다(넣었는데 안 쓰이는 일이 없게)."""
    old = tmp_path / "old-empty"
    old.mkdir()
    c = client(cfg, Settings(brand_font_dir=str(old)))
    assert c.get("/api/fonts").json()["brand_source"] == "legacy"
    data = fake_ttf({0x409: "new"})
    put(c, "YDYGO135.ttf", data)
    lst = c.get("/api/fonts").json()
    assert lst["brand_source"] == "fonts" and lst["legacy_brand_dir"] == str(old)
    assert c.get("/api/brand/fonts/YDYGO135.ttf").content == data


def test_print_resolve_finds_brand_in_fonts_dir(cfg: Path):
    c = client(cfg)
    for n in ("YDYGO135.ttf", "YDYGO165.ttf"):
        put(c, n, fake_ttf({0x409: n}))
    got = pfonts.resolve(Settings())
    assert got.kind == "brand" and got.faces[0][0].parent == cfg / "fonts"


def test_delete_rejects_paths(cfg: Path):
    c = client(cfg)
    (cfg / "secret.ttf").write_bytes(HCR)
    assert c.delete("/api/fonts/..%2Fsecret.ttf").status_code in (404, 405)
    assert c.delete("/api/fonts/.secret.ttf").status_code == 404
    assert (cfg / "secret.ttf").is_file()


# ---- HWPX → PDF: 넣은 글꼴을 SVG의 글꼴 이름으로 선언 --------------------------------------------

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" font-family="\'Pretendard\', sans-serif">'
       '<text font-family="&apos;함초롬바탕&apos;,&apos;HCR Batang&apos;,&apos;Batang&apos;,serif">가</text></svg>')


def test_svg_pages_html_declares_user_fonts_matching_svg(cfg: Path, tmp_path: Path):
    client(cfg)            # create_app이 설정 폴더를 알려 준다
    uf.save_font(cfg, "HCRBatang.ttf", HCR)
    uf.save_font(cfg, "Bold.ttf", fake_ttf({0x409: "HCR Batang"}, weight=700))
    svg = tmp_path / "p1.svg"
    svg.write_text(SVG, encoding="utf-8")
    html = pdf_mod.svg_pages_html([svg], "제목")
    assert "@font-face{font-family:'함초롬바탕'" in html
    assert (cfg / "fonts" / "HCRBatang.ttf").resolve().as_uri() in html
    assert "font-weight:700" in html
    declared = {"함초롬바탕", "HCR Batang"}
    assert declared <= uf.svg_families(SVG)


def test_svg_pages_html_without_user_fonts_is_unchanged(tmp_path: Path):
    svg = tmp_path / "p1.svg"
    svg.write_text(SVG, encoding="utf-8")
    assert "@font-face" not in pdf_mod.svg_pages_html([svg], "제목")


def test_font_face_css_drops_unsafe_names(cfg: Path):
    uf.save_font(cfg, "x.ttf", fake_ttf({0x409: "a</style><script>"}))
    assert "<script>" not in uf.font_face_css(cfg)


# ---- 내장 공휴일 API ---------------------------------------------------------------------------

def test_holidays_api(cfg: Path):
    body = client(cfg).get("/api/holidays").json()
    assert body["covered_years"] == [2026, 2027]
    names = {i["date"]: i["name"] for i in body["items"]}
    assert names["2026-07-17"] == "제헌절" and names["2027-05-03"] == "대체공휴일(노동절)"
