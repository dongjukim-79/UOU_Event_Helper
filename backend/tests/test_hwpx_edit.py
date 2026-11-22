"""화면 편집기 편집본(HWPX) 저장소·경로 시험(결정 42, docs/hwpx-edit-design.md).

kordoc 없이 돈다 — 다시 읽기(_reread)와 초안 HWPX 만들기(export_document)는 바꿔 끼운다.
"""
from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient

from app import settings as settings_mod
from app.contracts import Settings
from app.docs import hwpx_api, hwpx_edit as he
from app.docs import store as ds
from app.main import HEADER, create_app

from tests.test_docstore_api import BASE, EVENT, TOKEN, MemoryKeyring


def hwpx_bytes(text: str = "본문") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", f"<sec>{text}</sec>")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 11, 2)
    # 다시 읽기: 바이트 안 글을 그대로 MD로(kordoc 대신)
    def fake_reread(_req, data: bytes) -> str:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return z.read("Contents/section0.xml").decode().replace("<sec>", "").replace("</sec>", "")
    monkeypatch.setattr(hwpx_api, "_reread", fake_reread)
    c = TestClient(app, base_url=BASE, headers={HEADER: TOKEN})
    c.root = root
    return c


@pytest.fixture
def eid(client):
    r = client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    return r.json()["event"]["id"]


def _folder(client, eid) -> Path:
    return next(p for p in client.root.iterdir() if p.is_dir())


def _save_md(client, eid, text="# 계획\n\n본문 초안\n"):
    v = client.get(f"/api/events/{eid}/docs/plan").json()
    r = client.put(f"/api/events/{eid}/docs/plan", json={"markdown": text, "base_sha256": v["sha256"]})
    assert r.status_code == 200, r.text
    return r.json()


def _put(client, eid, data: bytes, base: str = "", from_md: str = ""):
    return client.put(f"/api/events/{eid}/docs/plan/editor/file?base={base}&from_md={from_md}",
                      content=data, headers={"Content-Type": "application/octet-stream"})


# ---- 저장소 ----------------------------------------------------------------------------------

def test_check_hwpx_rejects_non_hwpx():
    with pytest.raises(he.HwpxInvalid):
        he.check_hwpx(b"hello")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/zip")
        z.writestr("Contents/section0.xml", "x")
    with pytest.raises(he.HwpxInvalid):
        he.check_hwpx(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("../evil", "x")
        z.writestr("Contents/section0.xml", "x")
    with pytest.raises(he.HwpxInvalid):
        he.check_hwpx(buf.getvalue())
    he.check_hwpx(hwpx_bytes())


def test_check_hwpx_too_large(monkeypatch):
    monkeypatch.setattr(he, "MAX_HWPX_BYTES", 10)
    with pytest.raises(he.HwpxInvalid) as e:
        he.check_hwpx(hwpx_bytes())
    assert e.value.status == 413


# ---- 경로 ------------------------------------------------------------------------------------

def test_save_edited_then_view_and_conflict(client, eid):
    doc = _save_md(client, eid)
    md_sha = doc["sha256"]
    assert doc["edited"] is None

    r = _put(client, eid, hwpx_bytes("# 계획\n\n고친 본문\n"), from_md=md_sha)
    assert r.status_code == 200, r.text
    v = r.json()
    ed = v["edited"]
    assert ed["from_md_sha256"] == md_sha
    assert ed["draft_changed"] is False
    assert "고친 본문" in ed["markdown"]
    # 초안 MD는 그대로
    assert v["markdown"] == "# 계획\n\n본문 초안\n"

    # 편집본을 그대로 돌려준다
    f = client.get(f"/api/events/{eid}/docs/plan/editor/file")
    assert f.status_code == 200
    assert f.headers["x-doc-source"] == "edited"
    assert f.headers["x-doc-sha"] == ed["sha256"]
    assert f.content.startswith(b"PK")

    # 처음 저장인 척(base 비움) 다시 올리면 409
    r = _put(client, eid, hwpx_bytes("다른 곳"), from_md=md_sha)
    assert r.status_code == 409
    assert r.json()["code"] == "doc_conflict"
    # 맞는 base면 저장
    r = _put(client, eid, hwpx_bytes("두 번째"), base=ed["sha256"], from_md=md_sha)
    assert r.status_code == 200, r.text
    assert "두 번째" in r.json()["edited"]["markdown"]


def test_put_rejects_non_hwpx(client, eid):
    _save_md(client, eid)
    r = _put(client, eid, b"not a zip")
    assert r.status_code == 422


def test_draft_changed_keep_and_discard(client, eid):
    doc = _save_md(client, eid)
    r = _put(client, eid, hwpx_bytes("편집"), from_md=doc["sha256"])
    ed = r.json()["edited"]
    # 초안 MD를 바꾸면 '초안이 바뀜'
    doc2 = _save_md(client, eid, "# 계획\n\n새 초안\n")
    assert doc2["edited"]["draft_changed"] is True
    # 계속 쓰기 → 알림 꺼짐
    r = client.post(f"/api/events/{eid}/docs/plan/editor/keep", json={"base_sha256": ed["sha256"]})
    assert r.status_code == 200, r.text
    assert r.json()["edited"]["draft_changed"] is False
    # 다른 base로 치우기는 409
    r = client.post(f"/api/events/{eid}/docs/plan/editor/discard", json={"base_sha256": "x" * 64})
    assert r.status_code == 409
    # 치우기 → 편집본 없음, 보관함에 남음
    r = client.post(f"/api/events/{eid}/docs/plan/editor/discard", json={"base_sha256": ed["sha256"]})
    assert r.status_code == 200, r.text
    assert r.json()["edited"] is None
    folder = _folder(client, eid)
    olds = list(ds.artifact_dir(folder, "plan").joinpath(he.EDITED_OLD_DIR).glob("*.hwpx"))
    assert len(olds) == 1


def test_findings_come_from_edited_text(client, eid):
    """검사는 편집본을 다시 읽은 글로 한다 — 초안에 없던 틀린 날짜가 편집본에 들어가면 잡힌다."""
    doc = _save_md(client, eid, "# 계획\n\n일시: 2026. 12. 4.(금) 14:00\n")
    def has_date_missing(fs):
        return any("행사일" in f["message"] for f in fs)
    assert not has_date_missing(doc["findings"])
    r = _put(client, eid, hwpx_bytes("# 계획\n\n일시: 2026. 12. 9.(수) 14:00\n"), from_md=doc["sha256"])
    v = r.json()
    assert has_date_missing(v["findings"])   # 편집본에서 행사일을 바꿔 '행사일 없음'이 잡힌다


def test_draft_file_built_and_cached(client, eid, monkeypatch):
    _save_md(client, eid)
    calls = []

    def fake_export(md, out_dir, opts, **kw):
        from app.exporter.service import ExportedFile, ExportResult
        calls.append(opts)
        p = Path(out_dir) / f"{opts.stem}.hwpx"
        p.write_bytes(hwpx_bytes(md))
        return ExportResult(files=[ExportedFile("hwpx", "main", p)], kordoc_version="t")

    import app.exporter as exp
    monkeypatch.setattr(exp, "export_document", fake_export)
    f = client.get(f"/api/events/{eid}/docs/plan/editor/file")
    assert f.status_code == 200, f.text
    assert f.headers["x-doc-source"] == "draft"
    assert calls and calls[0].allow_markers is True and calls[0].formats == ["hwpx"]
    f2 = client.get(f"/api/events/{eid}/docs/plan/editor/file?source=draft")
    assert f2.status_code == 200
    assert len(calls) == 1   # 같은 초안이면 캐시


def test_draft_file_404_without_doc(client, eid):
    r = client.get(f"/api/events/{eid}/docs/plan/editor/file")
    assert r.status_code == 404


def test_export_uses_edited_hwpx(tmp_path):
    """내보내기 서비스: final_hwpx가 있으면 본문 HWPX는 그 파일 그대로."""
    from app.exporter.service import ExportOptions, export_document

    class K:
        node_dir = None

        def validate(self, p):
            return []

        def render_svg(self, p, d):
            d.mkdir(parents=True, exist_ok=True)
            return []

        def generate(self, *a, **k):
            raise AssertionError("편집본이 있으면 본문을 다시 만들지 않는다")

    src = tmp_path / "edited.hwpx"
    src.write_bytes(hwpx_bytes("편집본"))
    res = export_document("# 초안\n\n〔표:예산〕\n", tmp_path / "out",
                          ExportOptions(module_id="plan", stem="plan_1", formats=["hwpx"], final_hwpx=src,
                                        allow_markers=True),
                          kordoc=K())
    main = next(f for f in res.files if f.role == "main" and f.format == "hwpx")
    assert main.path.read_bytes() == src.read_bytes()


def test_inline_floating_tables_keeps_zip_and_flips_only_para_tables():
    """편집 시작용: 문단에 붙어 떠 있는 표만 '글자처럼 취급'으로 바꾸고 mimetype은 맨 앞·무압축 그대로."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/hwp+zip")   # 무압축
        z.writestr("Contents/section0.xml",
                   '<a><hp:pos treatAsChar="0" affectLSpacing="0" vertRelTo="PARA" horzRelTo="COLUMN"/>'
                   '<hp:pos treatAsChar="0" vertRelTo="PAPER"/><hp:pos treatAsChar="1" vertRelTo="PARA"/></a>',
                   compress_type=zipfile.ZIP_DEFLATED)
    data, n = he.inline_floating_tables(buf.getvalue())
    assert n == 1
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        assert infos[0].filename == "mimetype" and infos[0].compress_type == zipfile.ZIP_STORED
        xml = z.read("Contents/section0.xml").decode()
    assert 'treatAsChar="1" affectLSpacing="0" vertRelTo="PARA"' in xml
    assert 'treatAsChar="0" vertRelTo="PAPER"' in xml   # 쪽 기준 표는 그대로
    # 바꿀 것이 없으면 바이트 그대로
    same, n2 = he.inline_floating_tables(data)
    assert n2 == 0 and same == data


def test_get_font_file_only_listed_names(tmp_path):
    from app.printing import userfonts as uf
    cfg = tmp_path / "config"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(tmp_path / "ev")), cfg)
    (tmp_path / "ev").mkdir()
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    c = TestClient(app, base_url=BASE, headers={HEADER: TOKEN})
    assert c.get("/api/fonts/none.ttf/file").status_code == 404
    assert c.get("/api/fonts/..%2F..%2Fsettings.json/file").status_code == 404
    d = uf.fonts_dir(cfg)
    assert d is not None


def test_rhwp_studio_route(tmp_path):
    studio = tmp_path / "studio"
    (studio / "assets").mkdir(parents=True)
    (studio / "index.html").write_text("<html>rhwp</html>", encoding="utf-8")
    (studio / "assets" / "x.wasm").write_bytes(b"\0asm")
    cfg = tmp_path / "config"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(tmp_path / "ev")), cfg)
    (tmp_path / "ev").mkdir()
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist", rhwp_dir=studio)
    c = TestClient(app, base_url=BASE)
    r = c.get("/rhwp/")
    assert r.status_code == 200 and "rhwp" in r.text
    r = c.get("/rhwp/assets/x.wasm")
    assert r.headers["content-type"] == "application/wasm"
    assert "immutable" in r.headers["cache-control"]
    assert c.get("/rhwp/../config/settings.json").status_code == 404
    assert c.get("/rhwp/%2e%2e/%2e%2e/etc/passwd").status_code == 404
    # 없으면 안내 404
    app2 = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist", rhwp_dir=tmp_path / "none")
    assert TestClient(app2, base_url=BASE).get("/rhwp/").status_code == 404


REREAD_LETTER = """가상대학교

수신 수신자 참조

(경유)

제목 가상 공유회 개최에 따른 업무 협조 요청

1. 관련: 가상팀-1(2027. 2. 10.)

2. 아래와 같이 개최하고자 합니다.

가. 행사명: 가상 공유회

나. 일시: 2027. 3. 18.(목) 14:00

붙임 1. 협조 요청 내용 1부.

2. 계획(안) 1부. 끝.
"""


def test_edited_letter_plaintext_matches_draft_shape():
    from app.exporter.service import edited_letter_plaintext
    got = edited_letter_plaintext(REREAD_LETTER)
    assert got == (
        "수신  수신자 참조\n제목  가상 공유회 개최에 따른 업무 협조 요청\n\n"
        "1. 관련: 가상팀-1(2027. 2. 10.)\n2. 아래와 같이 개최하고자 합니다.\n"
        "   가. 행사명: 가상 공유회\n   나. 일시: 2027. 3. 18.(목) 14:00\n\n"
        "붙임  1. 협조 요청 내용 1부.\n      2. 계획(안) 1부.  끝.\n")
    assert edited_letter_plaintext("수신 학내\n\n본문만 있는 글\n") is None
    assert edited_letter_plaintext("제목 본문 없는 공문\n\n") is None


def test_export_plaintext_from_edited(tmp_path):
    """공문 편집본이 있으면 전자결재 본문 평문은 편집본 글에서 만든다."""
    from app.exporter.service import ExportOptions, export_document

    class K:
        node_dir = None

        def validate(self, p):
            return []

        def render_svg(self, p, d):
            d.mkdir(parents=True, exist_ok=True)
            return []

        def generate(self, md, out, opts):
            from app.exporter.kordoc import GenerateResult
            Path(out).write_bytes(hwpx_bytes(md))
            return GenerateResult(warnings=[]) if "warnings" in GenerateResult.__dataclass_fields__ else GenerateResult()

    src = tmp_path / "edited.hwpx"
    src.write_bytes(hwpx_bytes("편집본"))
    draft = "수신  수신자 참조\n제목  예전 제목\n\n1. 예전 본문.  끝.\n"
    res = export_document(draft, tmp_path / "out",
                          ExportOptions(module_id="coop_letter", stem="c_1", formats=["hwpx"], final_hwpx=src,
                                        final_markdown=REREAD_LETTER), kordoc=K())
    txt = next(f for f in res.files if f.format == "txt" and f.role == "main")
    body = txt.path.read_text(encoding="utf-8")
    assert "가상 공유회 개최에 따른" in body and "예전 제목" not in body


# ---- 편집본 해시·스냅숏 ----------------------------------------------------------------------

def _plain_folder(tmp_path) -> Path:
    f = tmp_path / "ev"
    f.mkdir()
    return f


def test_edited_sha_and_snapshot(tmp_path):
    folder = _plain_folder(tmp_path)
    assert he.edited_sha(folder, "plan") is None
    data = hwpx_bytes("편집본")
    st = he.save_edited(folder, "plan", data, base_sha256=None, from_md_sha256=None, markdown="# 편집본\n")
    assert he.edited_sha(folder, "plan") == st.sha256
    snap = tmp_path / "snap"
    ed = he.snapshot_edited(folder, "plan", snap)
    assert ed is not None and ed.hwpx.parent == snap
    assert ed.hwpx.read_bytes() == data and ed.markdown == "# 편집본\n" and ed.state.sha256 == st.sha256
    # 바깥에서 edited.hwpx를 바꾸면(기록과 다름) 내보내지 않는다
    he.edited_path(folder, "plan").write_bytes(hwpx_bytes("몰래 바꿈"))
    with pytest.raises(ds.DocConflict):
        he.snapshot_edited(folder, "plan", snap)
    # 치운 뒤에는 None
    he.edited_path(folder, "plan").write_bytes(data)
    he.discard_edited(folder, "plan", st.sha256)
    assert he.snapshot_edited(folder, "plan", snap) is None
    assert he.edited_sha(folder, "plan") is None


# ---- 편집 시작용 캐시 키 ---------------------------------------------------------------------

def test_draft_cache_key_covers_generation_options(tmp_path):
    from types import SimpleNamespace

    from app.contracts import OfficialHead
    from app.exporter.service import ExportOptions

    tpl = tmp_path / "kinds.hwpx"
    tpl.write_bytes(b"tpl-1")
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "ph_1.jpg").write_bytes(b"a")

    def key(bundle_sha="b1", org="가상대학교", font="신명조", total_row="bottom"):
        ctx = SimpleNamespace(bundle=SimpleNamespace(id="bundle", sha256=bundle_sha))
        opts = ExportOptions(module_id="report", stem="draft", official=OfficialHead(org=org), font=font,
                             total_row=total_row, template=tpl, image_dir=photos)
        return hwpx_api._draft_key(ctx, "m" * 64, opts)

    base = key()
    assert key() == base
    assert key(bundle_sha="b2") != base
    assert key(org="다른대학교") != base
    assert key(font="함초롬바탕") != base
    assert key(total_row="top") != base
    tpl.write_bytes(b"tpl-2")
    k2 = key()
    assert k2 != base
    (photos / "ph_2.jpg").write_bytes(b"b")
    assert key() != k2


def test_draft_cache_rebuilds_when_settings_font_changes(client, eid, monkeypatch):
    """같은 초안이라도 기본 글꼴(설정)이 바뀌면 편집 시작용 HWPX를 새로 만든다."""
    _save_md(client, eid)
    calls = []

    def fake_export(md, out_dir, opts, **kw):
        from app.exporter.service import ExportedFile, ExportResult
        calls.append(opts.font)
        p = Path(out_dir) / f"{opts.stem}.hwpx"
        p.write_bytes(hwpx_bytes(md + opts.font))
        return ExportResult(files=[ExportedFile("hwpx", "main", p)], kordoc_version="t")

    import app.exporter as exp
    monkeypatch.setattr(exp, "export_document", fake_export)
    assert client.get(f"/api/events/{eid}/docs/plan/editor/file").status_code == 200
    assert client.get(f"/api/events/{eid}/docs/plan/editor/file").status_code == 200
    assert len(calls) == 1
    from app.pipeline import export as export_mod
    real = export_mod.export_options

    def other_font(*a, **k):
        o = real(*a, **k)
        o.font = "다른글꼴"
        return o

    monkeypatch.setattr(export_mod, "export_options", other_font)
    f = client.get(f"/api/events/{eid}/docs/plan/editor/file")
    assert f.status_code == 200
    assert len(calls) == 2 and calls[-1] == "다른글꼴"


# ---- 공문 편집본 내보내기: 표식·기록 해시·평문 대체 경고 ------------------------------------------

LETTER_DRAFT = """수신  수신자 참조
제목  가상 공유회 개최에 따른 업무 협조 요청

1. 담당: 〔소속:1〕
2. 아래와 같이 개최하고자 합니다.

붙임  1. 협조 요청 내용 1부.  끝.

## 붙임 1 부서별 업무 협조 요청 내용

<!-- block:협조 -->
| 부서 | 요청 |
|---|---|
| 가상팀 | 장소 |
<!-- /block -->
"""


class _K:
    """kordoc 대역: 만든 HWPX는 MD 글을 그대로 담는다."""
    node_dir = None

    def validate(self, p):
        return []

    def render_svg(self, p, d):
        d.mkdir(parents=True, exist_ok=True)
        return []

    def generate(self, md, out, opts):
        from app.exporter.kordoc import GenerateResult
        Path(out).write_bytes(hwpx_bytes(md))
        return GenerateResult(output=Path(out))


@pytest.fixture
def letter_ctx(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.exporter.service import export_document
    from app.pipeline import export as export_mod

    folder = _plain_folder(tmp_path)
    ctx = SimpleNamespace(
        folder=folder, module_id="coop_letter",
        module=SimpleNamespace(doc_kind="official", name="협조 공문"),
        event=SimpleNamespace(id="e1", title="가상 행사"),
        bundle=SimpleNamespace(id="bundle", sha256="bsha", template_path=lambda m: None, official=lambda: None,
                               fallback_message=None),
        options=SimpleNamespace(total_row="bottom", font_fallback="신명조"),
        settings=SimpleNamespace(exporter=SimpleNamespace(node_path=None)),
        inputs=None,
    )
    recorded = []
    monkeypatch.setattr(ds, "record_export", lambda ev, f, mid, r: recorded.append(r))
    monkeypatch.setattr(export_mod, "EXPORT_FN",
                        lambda md, out, opts, **kw: export_document(md, out, opts, kordoc=_K()))
    ctx.recorded = recorded

    def write_draft(text):
        p = ds.part_path(folder, "coop_letter")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return ds.read_part(folder, "coop_letter").sha256

    ctx.write_draft = write_draft
    return ctx


def _letter_edited(ctx, md=REREAD_LETTER):
    return he.save_edited(ctx.folder, "coop_letter", hwpx_bytes("편집본"), base_sha256=None,
                          from_md_sha256=None, markdown=md)


def test_letter_export_ignores_body_markers_filled_in_editor(letter_ctx):
    """초안 본문 〔소속:1〕를 편집기에서 채웠으면 내보낸다. 기록 해시는 공유 규칙대로:
    본문 HWPX·편집본 평문 = 편집본 해시, 붙임 1 = 초안 해시."""
    from app.contracts import ExportRequest
    from app.pipeline import export as export_mod

    draft_sha = letter_ctx.write_draft(LETTER_DRAFT)
    st = _letter_edited(letter_ctx)
    prep = export_mod.prepare_export(letter_ctx, ExportRequest(formats=["hwpx"]))
    assert prep.edited_sha256 == st.sha256
    recs = export_mod._export_sync(prep)
    by = {(r.format, r.role): r for r in recs}
    assert by[("hwpx", "main")].from_sha256 == st.sha256
    assert by[("txt", "main")].from_sha256 == st.sha256
    assert by[("txt", "main")].warnings == []
    assert by[("hwpx", "attachment")].from_sha256 == draft_sha
    out = ds.exports_dir(letter_ctx.folder, "coop_letter")
    assert (out / by[("hwpx", "main")].file).read_bytes() == hwpx_bytes("편집본")


def test_letter_export_still_blocks_markers_in_attachment(letter_ctx):
    from app.contracts import ExportRequest
    from app.pipeline import export as export_mod
    from app.pipeline.generate import PipelineError

    letter_ctx.write_draft(LETTER_DRAFT.replace("| 가상팀 | 장소 |", "| 가상팀 | 〔표:예산〕 |"))
    _letter_edited(letter_ctx)
    with pytest.raises(PipelineError) as e:
        export_mod.prepare_export(letter_ctx, ExportRequest(formats=["hwpx"]))
    assert "〔표:예산〕" in str(e.value)


def test_letter_export_plaintext_fallback_warns_and_uses_draft_sha(letter_ctx):
    """편집본에서 '제목' 줄을 찾지 못하면 초안 평문으로 만들되 경고를 붙이고 초안 해시로 기록한다.
    대신 쓰는 초안 본문에 표식이 남았으면 막는다."""
    from app.contracts import ExportRequest
    from app.exporter.service import EDITED_PLAIN_FALLBACK
    from app.pipeline import export as export_mod
    from app.pipeline.generate import PipelineError

    no_title = "가상대학교\n\n본문만 남긴 편집본\n"
    letter_ctx.write_draft(LETTER_DRAFT)
    _letter_edited(letter_ctx, no_title)
    with pytest.raises(PipelineError) as e:   # 대체 평문(초안 본문)에 〔소속:1〕
        export_mod.prepare_export(letter_ctx, ExportRequest(formats=["hwpx"]))
    assert "〔소속:1〕" in str(e.value)

    draft_sha = letter_ctx.write_draft(LETTER_DRAFT.replace("〔소속:1〕", "가상팀 김가상"))
    st = he.read_state(letter_ctx.folder, "coop_letter")
    recs = export_mod._export_sync(export_mod.prepare_export(letter_ctx, ExportRequest(formats=["hwpx"])))
    by = {(r.format, r.role): r for r in recs}
    assert by[("txt", "main")].from_sha256 == draft_sha
    assert EDITED_PLAIN_FALLBACK in by[("txt", "main")].warnings
    assert by[("hwpx", "main")].from_sha256 == st.sha256


def test_export_fails_clearly_when_edited_discarded_midway(letter_ctx):
    from app.contracts import ExportRequest
    from app.pipeline import export as export_mod
    from app.pipeline.generate import PipelineError

    letter_ctx.write_draft(LETTER_DRAFT.replace("〔소속:1〕", "가상팀 김가상"))
    st = _letter_edited(letter_ctx)
    prep = export_mod.prepare_export(letter_ctx, ExportRequest(formats=["hwpx"]))
    he.discard_edited(letter_ctx.folder, "coop_letter", st.sha256)   # [AI 초안으로 다시 시작]과 겹침
    with pytest.raises(PipelineError) as e:
        export_mod._export_sync(prep)
    assert "편집본이 치워졌습니다" in str(e.value)
    assert letter_ctx.recorded == []


def test_export_uses_snapshot_even_if_saved_again(letter_ctx, monkeypatch):
    """내보내는 도중 다른 탭에서 다시 저장해도, 복사한 HWPX와 기록 해시·평문은 스냅숏 한 판에서 나온다."""
    from app.contracts import ExportRequest
    from app.exporter.service import export_document
    from app.pipeline import export as export_mod

    letter_ctx.write_draft(LETTER_DRAFT.replace("〔소속:1〕", "가상팀 김가상"))
    st = _letter_edited(letter_ctx)
    prep = export_mod.prepare_export(letter_ctx, ExportRequest(formats=["hwpx"]))

    def racing(md, out, opts, **kw):
        # 스냅숏을 뜬 뒤 편집본이 다시 저장된다
        he.save_edited(letter_ctx.folder, "coop_letter", hwpx_bytes("새 판"), base_sha256=st.sha256,
                       from_md_sha256=None, markdown=REREAD_LETTER.replace("가상 공유회 개최", "새 판 개최"))
        return export_document(md, out, opts, kordoc=_K())

    monkeypatch.setattr(export_mod, "EXPORT_FN", racing)
    recs = export_mod._export_sync(prep)
    by = {(r.format, r.role): r for r in recs}
    out = ds.exports_dir(letter_ctx.folder, "coop_letter")
    assert by[("hwpx", "main")].from_sha256 == st.sha256
    assert (out / by[("hwpx", "main")].file).read_bytes() == hwpx_bytes("편집본")
    assert "새 판" not in (out / by[("txt", "main")].file).read_text(encoding="utf-8")


# ---- 결과보고 내보내기 문: 편집본 글로 이름 검사 ------------------------------------------------

def test_report_gate_checks_edited_text(letter_ctx, monkeypatch):
    from app.contracts import ExportRequest
    from app.pipeline import export as export_mod
    from app.report import checks as report_checks

    seen = []

    def fake_findings(event, folder, part, text, inputs):
        seen.append((part, text))
        return []

    monkeypatch.setattr(report_checks, "report_findings", fake_findings)
    ctx = letter_ctx
    ctx.module_id = "report"
    ctx.module = SimpleNamespaceModule()
    p = ds.part_path(ctx.folder, "report")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# 결과보고\n\n초안 글\n", encoding="utf-8")
    he.save_edited(ctx.folder, "report", hwpx_bytes("x"), base_sha256=None, from_md_sha256=None,
                   markdown="# 결과보고\n\n편집본 글\n")
    export_mod.prepare_export(ctx, ExportRequest(formats=["hwpx"]))
    main = [t for part, t in seen if part == ds.MAIN]
    assert main and "편집본 글" in main[0] and "초안 글" not in main[0]


class SimpleNamespaceModule:
    doc_kind = "report"
    name = "결과보고"


# ---- 다시 읽은 공문 '끝.' 검사 -----------------------------------------------------------------

def test_end_mark_on_reread_letter_with_multi_line_attachments():
    """다시 읽은 글은 붙임 줄 사이에 빈 줄이 들어간다 — '끝.'이 있는 마지막 붙임 줄을 본다."""
    from app.checks.format_rules import check_format
    reread = "본문입니다.\n\n붙임 1. 협조 요청 내용 1부.\n\n2. 계획(안) 1부. 끝.\n"
    draft = "본문입니다.\n\n붙임  1. 협조 요청 내용 1부.\n      2. 계획(안) 1부.  끝.\n"
    assert not [f for f in check_format(reread) if f.kind == "끝 표시"]
    assert not [f for f in check_format(draft) if f.kind == "끝 표시"]
    # 정말 '끝.'이 없으면 여전히 잡는다(마지막 붙임 줄)
    miss = [f for f in check_format(reread.replace(" 끝.", "")) if f.kind == "끝 표시"]
    assert miss and miss[0].line == 5
    # 붙임 뒤 빈 줄 다음이 번호 항목이 아니면 붙임 목록은 거기서 끝난다(초안 동작 그대로)
    other = "본문.\n\n붙임  1. 내용 1부.  끝.\n\n덧붙인 글\n"
    assert not [f for f in check_format(other) if f.kind == "끝 표시"]
