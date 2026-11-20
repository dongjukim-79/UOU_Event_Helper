"""양식 묶음 단위 시험 — 정제·골격 검사·저장소·zip(docs/stage2-design.md 4장, 8장 '묶음').

kordoc 없이 돈다(역할 표 단계는 끈다). 실제 kordoc 실측 시험은 test_bundles_kordoc.py.
견본에 쓰는 이름·전화는 모두 지어낸 값이다.
"""
from __future__ import annotations

import io
import json
import stat
import zipfile
from pathlib import Path

import pytest

from app.bundles import kordoc_adapter, sanitize, skeleton
from app.bundles.models import BundleUpdate
from app.bundles.store import BUILTIN_ID, BundleError, BundleStore, tree_sha256
from app.contracts import BundleOptions, OfficialHead

# 견본에 심는 지어낸 개인정보·본문 — 정제본·zip 어디에도 남으면 안 된다
SECRETS = ["가상인물", "010-0000-1111", "9876", "비밀제목", "작성자가상", "2026-01-02T03:04:05",
           "미리보기글", "원본사진", "협업 과제", "FAKEPNG"]

HEADER_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
              '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" version="1.4" secCnt="1">'
              '<hh:refList><hh:fontfaces itemCnt="1"><hh:fontface lang="HANGUL" fontCnt="1">'
              '<hh:font id="0" face="맑은 고딕" type="TTF"/></hh:fontface></hh:fontfaces></hh:refList></hh:head>')

SECTION_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
    '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core">'
    '<hp:p paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0"><hp:secPr><hp:pagePr width="59528" height="84188">'
    '<hp:margin header="3600" footer="3600" gutter="0" left="8504" right="8504" top="5669" bottom="5669"/>'
    '</hp:pagePr></hp:secPr>'
    '<hp:ctrl><hp:header id="1" applyPageType="BOTH"><hp:subList><hp:p><hp:run>'
    '<hp:t>머리말 가상인물 010-0000-1111</hp:t></hp:run></hp:p></hp:subList></hp:header></hp:ctrl>'
    '<hp:ctrl><hp:footer id="2" applyPageType="BOTH"><hp:subList><hp:p><hp:run>'
    '<hp:t>꼬리말 내선 9876</hp:t></hp:run></hp:p></hp:subList></hp:footer></hp:ctrl>'
    '<hp:ctrl><hp:pageNum pos="BOTTOM_CENTER" formatType="DIGIT" sideChar="-"/></hp:ctrl>'
    '<hp:t>□ 협업 과제 발굴 계획</hp:t></hp:run></hp:p>'
    '<hp:p paraPrIDRef="1" styleIDRef="0"><hp:run charPrIDRef="1">'
    '<hp:pic id="5"><hc:img binaryItemIDRef="image1"/>'
    '<hp:shapeComment>그림입니다. 원본사진.png</hp:shapeComment></hp:pic>'
    '<hp:t>ㅇ 담당 가상인물 &amp; 합계 1,000원<hp:tab/>끝.</hp:t></hp:run></hp:p>'
    '</hs:sec>'
)

CONTENT_HPF = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
    '<opf:package xmlns:opf="http://www.idpf.org/2007/opf/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
    '<opf:metadata><opf:title>비밀제목</opf:title><opf:language>ko</opf:language>'
    '<opf:meta name="creator" content="text">작성자가상</opf:meta>'
    '<opf:meta name="lastsaveby" content="작성자가상"/>'
    '<opf:meta name="CreatedDate" content="text">2026-01-02T03:04:05Z</opf:meta>'
    '<dc:creator>작성자가상</dc:creator></opf:metadata>'
    '<opf:manifest><opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>'
    '<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>'
    '<opf:item id="image1" href="BinData/image1.png" media-type="image/png" isEmbeded="1"/></opf:manifest>'
    '<opf:spine><opf:itemref idref="header" linear="yes"/><opf:itemref idref="section0" linear="yes"/>'
    '<opf:itemref idref="image1" linear="no"/></opf:spine></opf:package>'
)


def make_hwpx(section: str = SECTION_XML, extra: dict[str, bytes] | None = None,
              mimetype: str = "application/hwp+zip") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        files = {
            "version.xml": b'<?xml version="1.0" encoding="UTF-8"?><hv:HCFVersion xmlns:hv="urn:x" major="5"/>',
            "META-INF/container.xml": b'<?xml version="1.0" encoding="UTF-8"?><ocf:container xmlns:ocf="urn:y"/>',
            "Contents/content.hpf": CONTENT_HPF.encode(),
            "Contents/header.xml": HEADER_XML.encode(),
            "Contents/section0.xml": section.encode(),
            "Preview/PrvText.txt": "미리보기글 가상인물".encode(),
            "Preview/PrvImage.png": b"\x89PNG FAKEPNG",
            "BinData/image1.png": b"\x89PNG FAKEPNG",
            "Scripts/headerScripts": b"function x(){}",
        }
        files.update(extra or {})
        for n, b in files.items():
            z.writestr(n, b, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def all_text(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    return "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


@pytest.fixture(autouse=True)
def no_kordoc(monkeypatch):
    """단위 시험은 실제 kordoc을 부르지 않는다."""
    monkeypatch.setattr(kordoc_adapter, "available", lambda node_path=None: False)


@pytest.fixture
def store(tmp_path: Path) -> BundleStore:
    return BundleStore(tmp_path / "config")


# ---- 정제 ------------------------------------------------------------------------

def test_sanitize_removes_body_metadata_and_attachments():
    r = sanitize.sanitize_hwpx(make_hwpx())
    text = all_text(r.data)
    for s in SECRETS:
        assert s not in text, s
    names = zipfile.ZipFile(io.BytesIO(r.data)).namelist()
    assert names[0] == "mimetype"
    assert zipfile.ZipFile(io.BytesIO(r.data)).getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    assert "BinData/image1.png" in r.dropped and "Preview/PrvImage.png" in r.dropped
    assert "Scripts/headerScripts" in r.dropped
    assert not any(n.startswith(("BinData/", "Scripts/")) for n in names)
    assert r.removed_elements == {"header": 1, "footer": 1, "pic": 1}
    hpf = zipfile.ZipFile(io.BytesIO(r.data)).read("Contents/content.hpf").decode()
    assert "image1" not in hpf          # 버린 파일의 manifest·spine 항목도 지움
    assert "<opf:title/>" in hpf


def test_sanitize_keeps_format_and_markers():
    src = make_hwpx()
    r = sanitize.sanitize_hwpx(src)
    z = zipfile.ZipFile(io.BytesIO(r.data))
    assert z.read("Contents/header.xml") == HEADER_XML.encode()       # 서식은 그대로
    sec = z.read("Contents/section0.xml").decode()
    assert 'left="8504" right="8504" top="5669"' in sec                 # 쪽 여백 그대로
    assert "pageNum" in sec                                             # 쪽 번호는 남김
    texts = sanitize.visible_texts(r.data)
    assert texts[0].startswith("□ ") and texts[1].startswith("ㅇ ")    # 항목 기호는 남김
    assert "합계" in texts[1] and "&amp;" in sec and "0,000" in texts[1] and "끝." in texts[1]
    assert "담당" in texts[1]                                           # 서식 낱말은 남김
    assert sanitize.leftover_texts(r.data) == []
    assert sanitize.leftover_texts(src) != []


def test_sanitize_is_idempotent():
    once = sanitize.sanitize_hwpx(make_hwpx()).data
    assert sanitize.sanitize_hwpx(once).data == once


@pytest.mark.parametrize("data,msg", [
    (b"not a zip", "HWPX 파일이 아닙니다"),
    (make_hwpx(mimetype="application/zip"), "mimetype"),
    (make_hwpx(extra={"../evil.xml": b"<a/>"}), "경로"),
    (make_hwpx(section='<!DOCTYPE x [<!ENTITY a "b">]><hs:sec/>'), "DOCTYPE"),
    (make_hwpx(section="<hs:sec><hp:p>"), "XML"),
])
def test_sanitize_rejects_bad_files(data, msg):
    with pytest.raises(sanitize.SanitizeError, match=msg):
        sanitize.sanitize_hwpx(data)


def test_mask_text():
    assert sanitize.mask_text("□ 붙임 1. 가상 2부.") == "□ 붙임 0. ○○ 0○."
    assert sanitize.mask_text("Ⅱ. 합계 ※ 참고") == "Ⅱ. 합계 ※ 참고"


# ---- 골격(D 단위 app.prompting.skeleton과 같은 규칙) ------------------------------

from app.prompting import assembler as d_assembler          # noqa: E402
from app.prompting import skeleton as d_skeleton            # noqa: E402

SK_MODULES = list(d_skeleton.SKELETON_MODULES)


@pytest.mark.parametrize("module", SK_MODULES)
def test_default_skeleton_is_ds(module):
    # 기본 골격은 D의 prompts/<모듈>/skeleton.md 그대로다(사본을 따로 두지 않는다)
    assert skeleton.default_skeleton(module) == d_skeleton.default_skeleton(module)
    assert skeleton.check_skeleton(module, skeleton.default_skeleton(module)) == []
    assert skeleton.locked_reason(module) is None


def _plan_renamed() -> str:
    return (skeleton.default_skeleton("plan")
            .replace("## 1. 행사 개요", "## Ⅰ. 개요")
            .replace("## 3. 소요 예산", "## Ⅲ. 예산"))


def test_skeleton_rename_ok_and_passes_assembler():
    text = _plan_renamed()
    assert skeleton.check_skeleton("plan", text) == []
    d_skeleton.check_skeleton("plan", text)                  # D도 통과


def test_skeleton_reorder_ok():
    base = skeleton.default_skeleton("plan")
    budget = "## 3. 소요 예산\n〔표:예산〕\n\n"
    assert budget in base
    text = base.replace(budget, "").replace("## 1. 행사 개요", budget + "## 1. 행사 개요")
    assert skeleton.check_skeleton("plan", text) == []


@pytest.mark.parametrize("edit,needle", [
    (lambda t: t.replace("〔표:예산〕", ""), "〔표:예산〕"),
    (lambda t: t + "\n자유롭게 쓴 지침 문장\n", "기본 골격에 없는 줄"),
    (lambda t: t.replace("〔표:개요〕", "〔표:개요〕\n〔표:개요〕"), "두 번 이상"),
    (lambda t: t.replace("# {{title}} 계획(안)", "# {{담당자}} 계획(안)"), "자리표시자"),
    (lambda t: t + "\n〔연락처〕\n", "기본 골격에 없는 표식"),
])
def test_skeleton_rejects(edit, needle):
    errors = skeleton.check_skeleton("plan", edit(skeleton.default_skeleton("plan")))
    assert any(needle in e for e in errors), errors


def test_skeleton_locked_and_limits():
    assert skeleton.check_skeleton("budget_table", "# 아무거나") != []
    assert skeleton.locked_reason("budget_table") and skeleton.default_skeleton("budget_table") is None
    assert skeleton.check_skeleton("plan", "#" * 9000) != []
    assert skeleton.check_skeleton("plan", "<!-- section: kind:세미나") != []    # 깨진 구획 줄도 목록으로


@pytest.mark.parametrize("module", SK_MODULES)
def test_skeleton_accepts_exactly_what_assembler_accepts(module, store: BundleStore):
    """교차 시험: G가 받아 저장한 골격은 D의 render_skeleton도 통과하고, G가 거부한 골격은 D도 거부한다."""
    base = skeleton.default_skeleton(module)
    first_heading = next((ln for ln in base.splitlines() if ln.startswith("#")), None)
    good = base.replace(first_heading, first_heading + " (부서판)") if first_heading else base
    bad = base + "\n새로 넣은 지침 문장\n"
    b = store.create("교차")
    store.put_skeleton(b.id, module, good)
    saved = store.resolve(b.id).skeleton(module)
    assert saved == good
    d_skeleton.check_skeleton(module, saved)
    assert d_assembler.render_skeleton is not None
    with pytest.raises(BundleError):
        store.put_skeleton(b.id, module, bad)
    with pytest.raises(d_skeleton.SkeletonError):
        d_skeleton.check_skeleton(module, bad)


# ---- 저장소 ----------------------------------------------------------------------

def test_list_has_builtin_first(store: BundleStore):
    views = store.list()
    assert views[0].id == BUILTIN_ID and views[0].builtin
    assert views[0].sha256 == store.sha256(BUILTIN_ID)


def test_builtin_is_read_only(store: BundleStore):
    for call in (lambda: store.update(BUILTIN_ID, BundleUpdate(name="x")),
                 lambda: store.delete(BUILTIN_ID),
                 lambda: store.put_kind(BUILTIN_ID, "plan", make_hwpx(), "a.hwpx"),
                 lambda: store.put_guide(BUILTIN_ID, "plan", "x"),
                 lambda: store.put_skeleton(BUILTIN_ID, "plan", skeleton.default_skeleton("plan")),
                 lambda: store.delete_kind(BUILTIN_ID, "plan")):
        with pytest.raises(BundleError) as ei:
            call()
        assert ei.value.status == 403


def test_create_clone_update_delete(store: BundleStore):
    empty = store.create("빈 묶음")
    assert not empty.builtin and empty.kinds == [] and (store.root / empty.id / "bundle.json").is_file()
    clone = store.create("복제본", BUILTIN_ID)
    assert clone.options.coop_presets == store.get(BUILTIN_ID).options.coop_presets
    assert clone.id != BUILTIN_ID and not clone.builtin
    opts = BundleOptions(unit_limits={"다과비": 7000})
    store.update(clone.id, BundleUpdate(name="고친 이름", options=opts, official=OfficialHead(org="예시기관")))
    got = store.get(clone.id)
    assert got.name == "고친 이름" and got.options.unit_limits == {"다과비": 7000}
    assert store.official(clone.id).org == "예시기관" and store.view(clone.id).has_official
    store.update(clone.id, BundleUpdate(clear_official=True))
    assert store.official(clone.id) is None
    store.delete(clone.id)
    with pytest.raises(BundleError) as ei:
        store.get(clone.id)
    assert ei.value.status == 404


def test_put_kind_stores_only_sanitized(store: BundleStore):
    b = store.create("견본")
    r = store.put_kind(b.id, "plan", make_hwpx(), "가상 계획서.hwpx")
    assert any("kordoc" in w for w in r.warnings)          # 역할 표는 못 만들었다고 알림
    assert r.removed_elements.get("header") == 1
    assert store.get(b.id).kinds == ["plan"]
    stored = (store.root / b.id / "kinds" / "plan.hwpx").read_bytes()
    for s in SECRETS:
        assert s not in all_text(stored), s
    # 원본이나 임시 파일이 묶음 폴더에 남지 않는다
    files = sorted(p.relative_to(store.root / b.id).as_posix() for p in (store.root / b.id).rglob("*") if p.is_file())
    assert files == ["bundle.json", "kinds/plan.hwpx"]
    assert store.template_path(b.id, "plan") is not None
    store.delete_kind(b.id, "plan")
    assert store.get(b.id).kinds == [] and store.template_path(b.id, "plan") is None


def test_put_kind_rejects(store: BundleStore, monkeypatch):
    b = store.create("견본")
    with pytest.raises(BundleError, match="HWP 3.x"):
        store.put_kind(b.id, "plan", b"HWP Document File V3.00 \x1a\x01\x02", "옛.hwp")
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "plan", b"%PDF-1.7", "a.pdf")
    assert ei.value.status == 422
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "plan", b"PK\x03\x04" + b"0" * (20 * 1024 * 1024), "big.hwpx")
    assert ei.value.status == 413
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "unknown_module", make_hwpx(), "a.hwpx")
    assert ei.value.status == 404
    # 기안문 꼴 견본 거부
    gian = SECTION_XML.replace("□ 협업 과제 발굴 계획", "수신").replace(
        "ㅇ 담당 가상인물 &amp; 합계 1,000원<hp:tab/>끝.", "제목")
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "coop_letter", make_hwpx(section=gian), "기안.hwpx")
    assert ei.value.code == "official_form"


def test_put_kind_hwp5_converts_or_explains(store: BundleStore, monkeypatch):
    b = store.create("견본")
    ole = bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 64

    def unavailable(data, node_path=None):
        raise kordoc_adapter.KordocUnavailable("kordoc이 설치되어 있지 않아")

    monkeypatch.setattr(kordoc_adapter, "to_hwpx", unavailable)
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "plan", ole, "옛 계획서.hwp")
    assert ei.value.status == 503 and ei.value.code == "exporter"

    seen = {}

    def fake_to_hwpx(data, node_path=None):
        seen["data"] = data
        return make_hwpx()

    monkeypatch.setattr(kordoc_adapter, "to_hwpx", fake_to_hwpx)
    r = store.put_kind(b.id, "plan", ole, "옛 계획서.hwp")
    assert seen["data"] == ole and any("HWPX로 바꿔" in w for w in r.warnings)
    stored = (store.root / b.id / "kinds" / "plan.hwpx").read_bytes()
    assert "가상인물" not in all_text(stored)


def test_guide_and_skeleton(store: BundleStore):
    b = store.create("지침")
    before = store.sha256(b.id)
    store.put_guide(b.id, "press", "배포 부서 이름은 줄여 쓰지 않는다.")
    assert store.get_guide(b.id, "press").startswith("배포 부서")
    assert store.view(b.id).guidance == ["press"]
    assert store.sha256(b.id) != before                     # 묶음이 바뀌면 해시가 바뀐다
    store.put_guide(b.id, "press", "  ")
    assert store.get_guide(b.id, "press") == "" and store.view(b.id).guidance == []
    with pytest.raises(BundleError):
        store.put_guide(b.id, "press", "가" * 5000)
    store.put_skeleton(b.id, "plan", _plan_renamed())
    assert store.view(b.id).skeleton_overrides == ["plan"]
    with pytest.raises(BundleError) as ei:
        store.put_skeleton(b.id, "plan", "# 계획\n## 개요\n〔표:개요〕\n")
    assert ei.value.status == 422 and "〔표:진행〕" in ei.value.message
    store.delete_skeleton(b.id, "plan")
    assert store.get_skeleton(b.id, "plan") is None


def test_resolve_falls_back_to_builtin(store: BundleStore):
    r = store.resolve("no-such-bundle")
    assert r.id == BUILTIN_ID and r.fallback and "no-such-bundle" in r.fallback_message
    assert r.template_path("plan") is None and r.skeleton("plan") is None and r.guide("plan") == ""
    b = store.create("내 묶음")
    store.put_guide(b.id, "plan", "덧붙임")
    r2 = store.resolve(b.id)
    assert not r2.fallback and r2.guide("plan") == "덧붙임" and r2.sha256 == tree_sha256(store.root / b.id)
    assert store.resolve(None).id == BUILTIN_ID and not store.resolve(None).fallback


# ---- zip -------------------------------------------------------------------------

def test_zip_roundtrip(store: BundleStore):
    b = store.create("보낼 묶음", BUILTIN_ID)
    store.put_kind(b.id, "plan", make_hwpx(), "a.hwpx")
    store.put_guide(b.id, "plan", "덧붙임 지침")
    store.put_skeleton(b.id, "plan", skeleton.default_skeleton("plan"))
    store.update(b.id, BundleUpdate(official=OfficialHead(org="예시기관")))
    data = store.export_zip(b.id)
    for s in SECRETS:
        assert s not in all_text(data), s
    names = sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert names == ["bundle.json", "guide/plan.md", "kinds/plan.hwpx", "official.json", "skeleton/plan.md"]

    other = BundleStore(store.root.parent / "other-pc")
    imported, warnings = other.import_zip(data)
    assert imported.id == b.id and warnings == []
    assert imported.kinds == ["plan"] and other.get_guide(imported.id, "plan") == "덧붙임 지침"
    assert other.official(imported.id).org == "예시기관"
    assert imported.options == store.get(b.id).options

    # 같은 PC로 다시 가져오면 새 id
    again, warnings = store.import_zip(data)
    assert again.id != b.id and any("새 id" in w for w in warnings)


def _zip(files: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, "/etc/passwd")
    return buf.getvalue()


BUNDLE_JSON = json.dumps({"id": "from-peer", "name": "동료 묶음"}).encode()


@pytest.mark.parametrize("files,symlink,needle", [
    ({"bundle.json": BUNDLE_JSON, "../evil.md": b"x"}, None, "밖을 가리킵니다"),
    ({"bundle.json": BUNDLE_JSON, "guide/../../evil.md": b"x"}, None, "밖을 가리킵니다"),
    ({"bundle.json": BUNDLE_JSON, "/abs/guide.md": b"x"}, None, "밖을 가리킵니다"),
    ({"bundle.json": BUNDLE_JSON, "C:/guide.md": b"x"}, None, "밖을 가리킵니다"),
    ({"bundle.json": BUNDLE_JSON}, "guide/plan.md", "링크"),
    ({"guide/plan.md": b"x"}, None, "bundle.json이 없습니다"),
    ({"bundle.json": b"{broken"}, None, "읽지 못했습니다"),
    ({"bundle.json": BUNDLE_JSON, "skeleton/plan.md": "# 계획\n".encode()}, None, "골격 검사 실패"),
    ({"bundle.json": BUNDLE_JSON, "assets/logo.svg": b"<svg><script>alert(1)</script></svg>"}, None, "스크립트"),
    ({"bundle.json": BUNDLE_JSON, "kinds/plan.hwpx": b"PK\x03\x04broken"}, None, "kinds/plan.hwpx"),
])
def test_import_rejects(store: BundleStore, files, symlink, needle):
    with pytest.raises(BundleError) as ei:
        store.import_zip(_zip(files, symlink))
    assert needle in ei.value.message
    # 실패한 가져오기는 흔적을 남기지 않는다
    assert not store.root.exists() or [p for p in store.root.iterdir() if not p.name.startswith(".")] == []


def test_import_size_limit(store: BundleStore):
    with pytest.raises(BundleError) as ei:
        store.import_zip(b"PK\x03\x04" + b"0" * (50 * 1024 * 1024))
    assert ei.value.status == 413


def test_import_sanitizes_templates_and_strips_folder(store: BundleStore):
    data = _zip({
        "내 묶음/bundle.json": BUNDLE_JSON,
        "내 묶음/kinds/plan.hwpx": make_hwpx(),          # 정제 안 된 견본이 들어와도
        "내 묶음/roles/plan.json": json.dumps({"roles": ["L0"], "missing": ["contact"]}).encode(),
        "내 묶음/notes.txt": b"x",
        "__MACOSX/._bundle.json": b"junk",
        "내 묶음/guide/unknown_mod.md": b"x",
    })
    b, warnings = store.import_zip(data)
    assert b.id == "from-peer" and b.kinds == ["plan"]
    stored = (store.root / b.id / "kinds" / "plan.hwpx").read_bytes()
    for s in SECRETS:
        assert s not in all_text(stored), s
    assert store.view(b.id).missing_roles == {"plan": ["담당 칸"]}
    assert any("notes.txt" in w for w in warnings) and any("unknown_mod" in w for w in warnings)


# ---- 검토 지적 보강: 정제 빈틈·악성 역할 표·손상 파일·동시성·가져오기 기안문 판정 ---------------

LEAK_SECTION = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
    '<!-- 작성 메모: 주석가상인물 -->'
    '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" '
    'xmlns:p2="http://www.hancom.co.kr/hwpml/2011/paragraph">'
    '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
    '<hp:t><![CDATA[씨데이터가상인물 & 내선]]></hp:t>'
    '<hp:equation id="3" version="Equation Version 60"><hp:script>수식가상인물 over 2</hp:script></hp:equation>'
    '<hp:textart id="4" text="글맵시가상인물"/>'
    '<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="필드가상인물">'
    '<hp:parameters cnt="1"><hp:stringParam name="Command">링크가상인물</hp:stringParam>'
    '<hp:booleanParam name="Editable">true</hp:booleanParam></hp:parameters></hp:fieldBegin></hp:ctrl>'
    '<p2:t>접두어가상인물</p2:t>'
    '<hp:t>□ 본문 가상인물</hp:t>'
    '</hp:run></hp:p></hs:sec>'
)
LEAK_HEADER = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
    '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" version="1.4" secCnt="1">'
    '<hh:refList><hh:fontfaces itemCnt="1"><hh:fontface lang="HANGUL" fontCnt="1">'
    '<hh:font id="0" face="맑은 고딕" type="TTF"/></hh:fontface></hh:fontfaces>'
    '<hh:trackChanges itemCnt="1"><hh:trackChange type="Insert" date="2026-01-02T03:04:05Z" authorID="1"/>'
    '</hh:trackChanges>'
    '<hh:trackChangeAuthors itemCnt="1"><hh:trackChangeAuthor id="1" name="변경추적가상인물" mark="1"/>'
    '</hh:trackChangeAuthors></hh:refList>'
    '<hh:docOption><hh:linkinfo path="C:\\Users\\가상사용자\\문서\\원본.hwp" pageInherit="0" footnoteInherit="0"/>'
    '</hh:docOption></hh:head>'
)
LEAK_SETTINGS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
    '<ha:HWPApplicationSetting xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">'
    '<ha:CaretPosition listIDRef="0" paraIDRef="3" pos="16"/>'
    '<config:config-item-set name="PrintInfo"><config:config-item name="PrinterName" type="string">'
    '설정가상인물 프린터</config:config-item></config:config-item-set></ha:HWPApplicationSetting>'
)
LEAK_WORDS = ["주석가상인물", "씨데이터가상인물", "수식가상인물", "글맵시가상인물", "필드가상인물", "링크가상인물",
              "접두어가상인물", "본문 가상인물", "변경추적가상인물", "가상사용자", "설정가상인물", "2026-01-02"]


def _leaky() -> bytes:
    return make_hwpx(section=LEAK_SECTION, extra={"Contents/header.xml": LEAK_HEADER.encode(),
                                                  "settings.xml": LEAK_SETTINGS.encode()})


def test_sanitize_covers_all_text_carriers():
    src = _leaky()
    left_before = sanitize.leftover_texts(src)
    # 독립 잔여 검사는 정제 전 파일에서 각 빈틈을 모두 잡는다
    for w in ("주석", "CDATA", "header.xml trackChangeAuthor@name", "header.xml linkinfo@path",
              "settings.xml", "textart@text", "fieldBegin@name", "script", "stringParam"):
        assert any(w in x for x in left_before), (w, left_before)
    r = sanitize.sanitize_hwpx(src)
    text = all_text(r.data)
    for w in LEAK_WORDS:
        assert w not in text, w
    assert "<!--" not in text and "CDATA" not in text
    assert sanitize.leftover_texts(r.data) == []
    z = zipfile.ZipFile(io.BytesIO(r.data))
    sec = z.read("Contents/section0.xml").decode()
    assert 'name="Command"' in sec and ">true<" in sec          # 매개변수 이름·참거짓은 남김
    assert 'face="맑은 고딕"' in z.read("Contents/header.xml").decode()   # 글꼴 이름은 서식이라 남김
    assert sanitize.sanitize_hwpx(r.data).data == r.data        # 여러 번 돌려도 같다


def test_sanitize_keeps_kordoc_role_names():
    sec = SECTION_XML.replace("<hp:t>□ 협업", '<hp:tbl><hp:tc name="__kordoc_h1"/></hp:tbl><hp:t>□ 협업')
    r = sanitize.sanitize_hwpx(make_hwpx(section=sec))
    assert 'name="__kordoc_h1"' in all_text(r.data) and sanitize.leftover_texts(r.data) == []


def test_put_kind_with_leaky_template_stores_clean(store: BundleStore):
    b = store.create("빈틈")
    store.put_kind(b.id, "plan", _leaky(), "a.hwpx")
    stored = (store.root / b.id / "kinds" / "plan.hwpx").read_bytes()
    for w in LEAK_WORDS:
        assert w not in all_text(stored), w


def _corrupt_member(data: bytes, member: str) -> bytes:
    """zip 안 한 항목의 압축 데이터를 1바이트 망가뜨린다."""
    z = zipfile.ZipFile(io.BytesIO(data))
    info = z.getinfo(member)
    off = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra) + 2
    buf = bytearray(data)
    buf[off] ^= 0xFF
    return bytes(buf)


def test_corrupt_template_is_422_not_500(store: BundleStore):
    b = store.create("손상")
    bad = _corrupt_member(make_hwpx(), "Contents/section0.xml")
    with pytest.raises(sanitize.SanitizeError, match="손상"):
        sanitize.sanitize_hwpx(bad)
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "plan", bad, "a.hwpx")
    assert ei.value.status == 422
    # 가져오기: zip 항목 손상(CRC·deflate)
    zbad = _corrupt_member(_zip({"bundle.json": BUNDLE_JSON, "guide/plan.md": "덧붙임 지침".encode() * 50}),
                           "guide/plan.md")
    with pytest.raises(BundleError) as ei:
        store.import_zip(zbad)
    assert ei.value.status == 422 and "손상" in ei.value.message


@pytest.mark.parametrize("roles", [
    {"roles": [], "missing": [{"a": 1}]},
    {"roles": [], "missing": [3, None, "contact"]},
    {"roles": "L0", "missing": []},
    ["not", "a", "dict"],
])
def test_import_malicious_roles_does_not_break_list(store: BundleStore, roles):
    data = _zip({"bundle.json": BUNDLE_JSON, "kinds/plan.hwpx": make_hwpx(),
                 "roles/plan.json": json.dumps(roles).encode()})
    b, _ = store.import_zip(data)
    assert any(v.id == b.id for v in store.list())               # 목록이 500으로 막히지 않는다
    missing = store.view(b.id).missing_roles.get("plan", [])
    assert all(isinstance(x, str) for x in missing)
    saved = store.root / b.id / "roles" / "plan.json"
    if saved.is_file():
        got = json.loads(saved.read_text(encoding="utf-8"))
        assert all(isinstance(x, str) for x in got.get("missing", []))


def test_hand_broken_roles_file_is_ignored(store: BundleStore):
    b = store.create("손상 역할 표")
    store.put_kind(b.id, "plan", make_hwpx(), "a.hwpx")
    (store.root / b.id / "roles").mkdir(exist_ok=True)
    (store.root / b.id / "roles" / "plan.json").write_text('{"missing": [{"x": 1}]}', encoding="utf-8")
    assert any(v.id == b.id for v in store.list())


def test_write_after_concurrent_delete_is_404_and_leaves_nothing(store: BundleStore, monkeypatch):
    from app.bundles import store as store_mod
    b = store.create("곧 지움")
    path = store.root / b.id
    real = store_mod._lock_for
    done = {"deleted": False}

    def lock_then_delete(p):
        # put_kind가 잠금을 잡기 직전에 다른 요청이 묶음을 지운 상황
        if p == path and not done["deleted"]:
            done["deleted"] = True
            store.delete(b.id)
        return real(p)

    monkeypatch.setattr(store_mod, "_lock_for", lock_then_delete)
    with pytest.raises(BundleError) as ei:
        store.put_kind(b.id, "plan", make_hwpx(), "a.hwpx")
    assert ei.value.status == 404
    assert not path.exists()                                    # 고아 폴더가 되살아나지 않는다


def test_import_retries_when_id_taken_concurrently(store: BundleStore, monkeypatch):
    from app.bundles import store as store_mod
    real_replace = store_mod.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        if Path(dst).parent == store.root and calls["n"] == 0:
            calls["n"] += 1
            raise OSError(66, "Directory not empty")             # 같은 id가 그사이 생김
        return real_replace(src, dst)

    monkeypatch.setattr(store_mod.os, "replace", flaky)
    b, warnings = store.import_zip(_zip({"bundle.json": BUNDLE_JSON}))
    assert b.id != "from-peer" and any("새 id" in w for w in warnings)
    assert [p.name for p in store.root.iterdir() if not p.name.startswith(".")] == [b.id]


def test_import_drops_official_form_template(store: BundleStore):
    gian = SECTION_XML.replace("□ 협업 과제 발굴 계획", "수신").replace(
        "ㅇ 담당 가상인물 &amp; 합계 1,000원<hp:tab/>끝.", "제목")
    b, warnings = store.import_zip(_zip({"bundle.json": BUNDLE_JSON, "kinds/coop_letter.hwpx": make_hwpx(section=gian),
                                         "kinds/plan.hwpx": make_hwpx()}))
    assert b.kinds == ["plan"] and any("기안문" in w for w in warnings)
