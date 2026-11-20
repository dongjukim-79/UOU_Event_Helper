"""4단계 안내 표시판(docs/stage4-design.md 3-3, 9장 '표시판', 질문 27) 시험.

단위: 화살표 8방향 각도·놓는 자리, 위계(용도 큰 글씨 / 장소 괄호), 종류 기본 주제어, 부수만큼 쪽 반복,
판형별 묶음, 주제어 하한(설정 덮어쓰기), 포스터 테마 이어받기, 시간 줄, 입력 검사, 출력 파일 이름·경로 탈출.
통합(브라우저·글꼴이 있을 때만): 실제 렌더로 주제어 하한·위계·화살표 회전·쪽 수·쪽 크기·Type 3 아님.
API: 플래그로만 열림, 입력 저장 검사, 출력 작업(가짜 렌더) → exports·meta·일정 '진행 중', 파일 내려받기.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app import settings as settings_mod
from app.contracts import PROMO_FORMATS, PromoSettings, Settings, SignageInputs, SignItem
from app.events.schema import Event
from app.exporter.pdf import find_browser
from app.promo import render as R
from app.promo import signage as S
from app.promo import store as ps

KST = timezone(timedelta(hours=9))


def make_event(**kw) -> Event:
    base = dict(id="e_virtual01", title="가상01 업무 활용 사례 공유회", kind="기타",
                created_at=datetime(2026, 11, 1, tzinfo=KST), updated_at=datetime(2026, 11, 1, tzinfo=KST),
                starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
                venue={"name": "가상관 101호"}, organizer={"department": "가상지원팀"},
                program=[{"start": "14:00", "end": "14:10", "title": "개회"},
                         {"start": "15:30", "end": "15:50", "title": "휴식"}])
    base.update(kw)
    return Event.model_validate(base)


def item(id: str = "s1", **kw) -> SignItem:
    d = dict(id=id, kind="등록", main="등록", sub="가상관 로비")
    d.update(kw)
    return SignItem.model_validate(d)


# ---- 화살표 ---------------------------------------------------------------------------------

def test_arrow_angles_cover_eight_directions():
    assert set(S.ARROW_ANGLE) == {"←", "↑", "→", "↓", "↖", "↗", "↙", "↘"}
    assert sorted(S.ARROW_ANGLE.values()) == [0, 45, 90, 135, 180, 225, 270, 315]
    # CSS rotate 양수 = 시계 방향: → 0, ↓ 90, ← 180, ↑ 270
    assert (S.ARROW_ANGLE["→"], S.ARROW_ANGLE["↓"], S.ARROW_ANGLE["←"], S.ARROW_ANGLE["↑"]) == (0, 90, 180, 270)


def test_arrow_place_by_orientation():
    assert S.arrow_place("→", "landscape") == "end" and S.arrow_place("↗", "landscape") == "end"
    assert S.arrow_place("←", "landscape") == "start" and S.arrow_place("↑", "landscape") == "start"
    assert S.arrow_place("↓", "portrait") == "end" and S.arrow_place("↙", "portrait") == "end"
    assert S.arrow_place("↑", "portrait") == "start" and S.arrow_place("", "portrait") == "start"


def test_one_svg_rotated_per_item():
    ev = make_event()
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[item("a", arrow="↗"), item("b", arrow="")]))
    a, b = sheets[0].main, sheets[1].main
    assert a.count("<svg") == 1 and 'data-angle="315"' in a and "--sg-angle:315deg" in a
    assert 'class="sg-arrow"' not in b and "<svg" not in b


# ---- 위계·기본 주제어 ---------------------------------------------------------------------------

def test_hierarchy_main_big_sub_parenthesized():
    ev = make_event()
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[item(main="학위복 대여", sub="가상체육관")]))
    m = sheets[0].main
    assert re.search(r'data-role="title"[^>]*>.*학위복 대여', m)
    assert '<p class="sg-sub" data-role="subtitle">(가상체육관)</p>' in m
    assert S.sub_text(item(sub="(가상체육관)")) == "(가상체육관)"     # 괄호를 두 번 붙이지 않음
    assert S.sub_text(item(sub="")) == ""
    z = S.SIZES["landscape"]
    assert z["main"] > z["sub"] > z["time"]


def test_kind_default_main_and_entrance_uses_title():
    ev = make_event()
    sheets, _, pre = S.build_sheets(ev, SignageInputs(items=[
        item("a", kind="입구", main="", sub=""), item("b", kind="화장실", main="", sub=""),
        item("c", kind="자유", main="  ", sub="")]))
    assert 'data-fact="행사명"' in sheets[0].main and "data-wrap" in sheets[0].main
    assert 'class="sg-head" data-role="deco"' in sheets[0].main            # 행사명을 두 번 쓰지 않음
    assert ">화장실<" in sheets[1].main
    assert any(f.kind == "슬롯" and "3번 표시판" in f.message and f.level == "오류" for f in pre)


def test_head_title_optional():
    ev = make_event()
    on, _, _ = S.build_sheets(ev, SignageInputs(items=[item(show_title=True)]))
    off, _, _ = S.build_sheets(ev, SignageInputs(items=[item(show_title=False)]))
    assert 'data-role="eyebrow"' in on[0].main and ev.title in on[0].main
    assert ev.title not in off[0].main


def test_time_line_from_program_or_event():
    ev = make_event()
    assert S.time_text(ev, item(main="휴식", sub="")) == "15:30~15:50"
    assert S.time_text(ev, item(main="등록", sub="")) == "14:00~17:00"
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[item(main="휴식", show_time=True)]))
    assert 'data-fact="시간">15:30~15:50<' in sheets[0].main


# ---- 판형·하한·묶음 ---------------------------------------------------------------------------

def test_formats_and_main_min():
    assert set(S.SIGN_FORMATS) == {"a4_p", "a4_l", "a3_p", "a3_l"}
    assert S.main_min_pt("a4_l") == 60 and S.main_min_pt("a3_p") == 85
    st = Settings(promo=PromoSettings(min_pt={"signage": 70, "signage:a3_l": 100}))
    assert S.main_min_pt("a4_p", st) == 70 and S.main_min_pt("a3_l", st) == 100
    # FIT_JS 하한 비율 = 하한 / 기본 크기 → 주제어는 하한 아래로 줄지 않는다
    ev = make_event()
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[item(format_id="a4_l")]))
    u_px = 2.1 * R.MM_PX
    ratio = float(re.search(r'data-fit-id="main:1"', sheets[0].main) and
                  re.search(r'class="sg-main-t fit" data-min="([0-9.]+)"', sheets[0].main).group(1))
    assert ratio == pytest.approx(60 * R.PT_PX / (S.SIZES["landscape"]["main"] * u_px), abs=1e-3)


def test_copies_repeat_pages_and_group_by_format():
    ev = make_event()
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[
        item("a", copies=3), item("b", format_id="a3_p", copies=2), item("c")]))
    groups = S.group_by_format(sheets)
    assert list(groups) == ["a4_l", "a3_p"]
    doc = S.bundle_doc(groups["a4_l"], ev)
    assert doc.content.count("<main ") == 4                      # 3부 + 1부
    assert S.bundle_doc(groups["a3_p"], ev).content.count("<main ") == 2
    assert "break-after:page" in S.SIGN_CSS


def test_validate_inputs():
    with pytest.raises(S.SignageError, match="겹칩"):
        S.validate(SignageInputs(items=[item("a"), item("a")]))
    with pytest.raises(S.SignageError, match="id"):
        S.validate(SignageInputs(items=[item("../x")]))
    with pytest.raises(S.SignageError, match="쪽"):
        S.validate(SignageInputs(items=[item(f"i{n}", copies=50) for n in range(7)]))
    from app.contracts import PromoSignature
    with pytest.raises(S.SignageError, match="시그니처"):
        S.validate(SignageInputs(items=[item()], signature=PromoSignature(file="../../x.svg", section="기본",
                                                                       matched="user")))


def test_css_uses_tokens_only():
    css = S.SIGN_CSS
    assert not re.search(r"\d(mm|pt|px|cm|in)\b", css.replace("50px 50px", ""))   # 회전 중심(viewBox 단위)만 예외
    assert "@keyframes" not in css and "animation" not in css


# ---- 테마 -----------------------------------------------------------------------------------

def test_theme_from_poster_and_fallback(tmp_path):
    ev = make_event()
    d = ps.artifact_dir(tmp_path, "poster")
    d.mkdir(parents=True)
    (d / "current.html").write_text(
        "<style>:root{--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:bar}"
        "</style><main data-role=\"poster\"><h1 data-role=\"title\">{{행사명}}</h1></main>", encoding="utf-8")
    th = S.resolve_theme(tmp_path, SignageInputs())
    assert th.pair == "green" and th.from_poster and not th.replaced
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[item()]), folder=tmp_path)
    assert "--sg-band:var(--c-primary-deep)" in sheets[0].main and 'data-theme="green"' in sheets[0].main
    assert sheets[0].logo.white in ("official", "box")              # 짙은 바탕 로고(질문 13)
    # 끄면 학교 기본
    assert S.resolve_theme(tmp_path, SignageInputs(theme_from_poster=False)).pair == "light"
    # 허용 짝 밖이면 학교 기본 + '토큰' 주의
    (d / "current.html").write_text("<style>:root{--t-bg:var(--c-gray);--t-fg:var(--c-accent)}</style><main></main>",
                                    encoding="utf-8")
    _, th2, pre = S.build_sheets(ev, SignageInputs(items=[item()]), folder=tmp_path)
    assert th2.pair == "light" and th2.replaced and any(f.kind == "토큰" for f in pre)
    # 포스터 없음 → 기본, 주의 없음
    _, th3, pre3 = S.build_sheets(ev, SignageInputs(items=[item()]), folder=tmp_path / "none")
    assert th3.pair == "light" and not th3.from_poster and not any(f.kind == "토큰" for f in pre3)


def test_signature_fallback_warns():
    ev = make_event()
    _, _, pre = S.build_sheets(ev, SignageInputs(items=[item()]))
    assert any(f.kind == "로고" for f in pre)                     # '가상지원팀' 시그니처 없음 → 학교 기본
    sheets, _, _ = S.build_sheets(ev, SignageInputs(items=[item(format_id="a4_p"), item("b", format_id="a4_l")]))
    assert sheets[0].logo.orientation == "vertical" and sheets[1].logo.orientation == "horizontal"


# ---- 저장·이름 ------------------------------------------------------------------------------

def _fake_result(tmp: Path, ev: Event, inputs: SignageInputs) -> S.SignageRender:
    from app.contracts import PromoFormatResult, PromoIssue
    sheets, theme, pre = S.build_sheets(ev, inputs)
    res = S.SignageRender(font_sha256="f" * 64, source_sha256=S.source_sha(sheets), theme=theme, pre_findings=pre)
    tmp.mkdir(parents=True, exist_ok=True)
    for s in sheets:
        png = tmp / f"sheet_{s.no:03d}.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        r = PromoFormatResult(format_id=f"{s.fmt.id}@{s.item.id}", frame=s.fmt.frame, font_sha256="f" * 64,
                              source_sha256=res.source_sha256, fit_steps=0, fs_scale=1.0,
                              issues=[PromoIssue(check="sign_squeezed", where="title", value=0.8, limit=1)])
        res.sheets.append(S.SheetRender(sheet=s, result=r, measure={}, png=png))
    for fid, grp in S.group_by_format(sheets).items():
        p = tmp / f"bundle_{fid}.pdf"
        p.write_bytes(b"%PDF-1.4 fake")
        res.bundles[fid] = p
        res.pages[fid] = sum(x.item.copies for x in grp)
    return res


def test_commit_names_meta_and_no_overwrite(tmp_path):
    ev = make_event()
    inputs = SignageInputs(items=[item("a", copies=2), item("b", kind="화장실", main="화장실", format_id="a3_p")])
    ps.write_inputs(tmp_path, "signage", inputs)
    meta = S.commit(ev, tmp_path, _fake_result(tmp_path / "t1", ev, inputs))
    assert "표시판_A4가로_01.pdf" in meta.files and "표시판_A3세로_01.pdf" in meta.files
    assert "표시판_02_화장실_A3세로_01.png" in meta.files
    assert meta.finding_counts["주의"] >= 2 and "@inputs" in meta.field_hashes
    assert "program" not in meta.field_hashes                      # 시간 줄 없음 → program 근거 아님(3-3 '바뀜')
    assert "poster" in meta.artifact_hashes
    pdf = next(e for e in meta.promo_exports if e.file == "표시판_A4가로_01.pdf")
    assert pdf.warnings == ["2쪽"] and pdf.format == "pdf"
    meta2 = S.commit(ev, tmp_path, _fake_result(tmp_path / "t2", ev, inputs))
    assert "표시판_A4가로_02.pdf" in meta2.files                     # 같은 이름이면 _NN
    assert len(meta2.promo_exports) == len(meta.promo_exports) * 2
    assert len(S.read_results(tmp_path)) == 2
    with pytest.raises(ps.PromoNotFound):
        S.resolve_export(tmp_path, "../inputs.json")
    with pytest.raises(ps.PromoNotFound):
        S.resolve_export(tmp_path, "meta.json")
    assert S.resolve_export(tmp_path, "표시판_A4가로_01.pdf").is_file()


def test_show_time_puts_program_in_snapshot(tmp_path):
    ev = make_event()
    ps.write_inputs(tmp_path, "signage", SignageInputs(items=[item(show_time=True)]))
    assert "program" in ps.take_snapshot(ev, tmp_path, "signage").field_hashes


# ---- 통합: 실제 렌더 -------------------------------------------------------------------------

@pytest.fixture(scope="module")
def font() -> R.RenderFont:
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    from app.printing import fonts as pf
    try:
        return R.RenderFont.of(pf.resolve(Settings()))
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")


def _pdf_info(p: Path) -> tuple[int, list[tuple[float, float]]]:
    data = p.read_bytes()
    boxes = [(float(a), float(b)) for a, b in re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", data)]
    pages = len(re.findall(rb"/Type\s*/Page(?![s\w])", data))
    return pages, boxes


@pytest.fixture(scope="module")
def rendered(font, tmp_path_factory):
    ev = make_event()
    items = [item("e1", kind="입구", main="", sub="", arrow="→"),
             item("r1", main="등록", sub="가상관 로비", arrow="↑", copies=2),
             item("g1", kind="부대행사", main="학위복 대여", sub="가상체육관", arrow="↗", format_id="a3_l"),
             item("w1", kind="화장실", main="화장실", sub="", arrow="←", format_id="a4_p"),
             item("t1", kind="대기실", main="연사 대기실", sub="가상관 201호", arrow="↙", format_id="a3_p", show_time=True),
             item("x1", kind="자유", main="아주긴주제어가들어간표시판문구시험용", sub="", arrow="→"),
             item("d1", kind="자유", main="휴식", arrow="↓", format_id="a4_p"),
             item("d2", kind="자유", main="휴식", arrow="↖"),
             item("d3", kind="자유", main="휴식", arrow="↘")]
    tmp = tmp_path_factory.mktemp("signage")
    res = S.render_signage(ev, SignageInputs(items=items), tmp, font=font)
    return ev, res


def test_render_main_word_floor_and_hierarchy(rendered):
    _, res = rendered
    by = {sr.sheet.item.id: sr for sr in res.sheets}
    for sid, sr in by.items():
        m = sr.measure
        if sid == "x1":
            continue
        eff_pt = m["mainPx"] * m["squeezed"] / R.PT_PX
        assert eff_pt >= sr.sheet.min_pt - 0.1, (sid, eff_pt)
        if m.get("subPx"):
            assert m["mainPx"] > m["subPx"] * 1.5, sid             # 용도 큰 글씨 / 장소 작은 글씨
        checks = {i.check for i in sr.result.issues}
        assert not checks & {"out_of_page", "page_overflow", "clipped", "text_spills", "overlap", "fit_failed",
                             "safe_area", "font_small", "sign_main_small", "slot_hidden"}, (sid, checks)
    assert by["g1"].measure["mainPx"] / R.PT_PX >= 85                # A3 하한
    # 너무 긴 주제어: 하한까지만 줄이고 가로로 누름 → 주의(넘침·글자 크기), 쪽 넘침은 없음
    x = by["x1"]
    checks = {i.check for i in x.result.issues}
    assert "sign_squeezed" in checks and "page_overflow" not in checks
    assert x.measure["mainPx"] / R.PT_PX == pytest.approx(60, abs=0.6)
    fs = S.sheet_findings(x)
    assert any(f.kind == "넘침" and "1번" not in f.message and "주제어" in f.message for f in fs)


def test_render_arrow_rotation(rendered):
    _, res = rendered
    got = {sr.sheet.item.arrow: sr.measure["angle"] for sr in res.sheets if sr.sheet.item.arrow}
    for a, ang in got.items():
        assert ang == S.ARROW_ANGLE[a], (a, ang)
    assert {"→", "↑", "↗", "←", "↙", "↓", "↖", "↘"} <= set(got)
    place = {sr.sheet.item.id: sr.measure["arrowAt"] for sr in res.sheets}
    assert place["e1"] == "end" and place["w1"] == "start" and place["t1"] == "end"


def test_render_bundles_pages_and_size(rendered):
    _, res = rendered
    assert res.pages == {"a4_l": 6, "a4_p": 2, "a3_l": 1, "a3_p": 1}
    want = {"a4_l": (841.9, 595.0), "a4_p": (595.0, 841.9), "a3_l": (1190.6, 841.9), "a3_p": (841.9, 1190.6)}
    for fid, p in res.bundles.items():
        n, boxes = _pdf_info(p)
        if shutil.which("pdfinfo"):
            out = subprocess.run(["pdfinfo", str(p)], capture_output=True, text=True).stdout
            n = int(re.search(r"Pages:\s+(\d+)", out).group(1))
        assert n == res.pages[fid], fid
        w, h = boxes[0]
        assert abs(w - want[fid][0]) < 1.5 and abs(h - want[fid][1]) < 1.5, (fid, boxes[0])
    for sr in res.sheets:
        assert sr.png is not None and sr.png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_pdf_fonts_not_type3(rendered):
    if not shutil.which("pdffonts"):
        pytest.skip("pdffonts 없음")
    _, res = rendered
    for p in res.bundles.values():
        out = subprocess.run(["pdffonts", str(p)], capture_output=True, text=True).stdout
        assert "Type 3" not in out and "CID TrueType" in out


# ---- API -----------------------------------------------------------------------------------

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {"title": "가상 안내 표시판 시험 행사", "kind": "공유회", "purpose": "시험",
         "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
         "venue": {"name": "가상관 101호", "kind": "강의실"}, "organizer": {"department": "가상지원팀"}}


@pytest.fixture
def api_app(tmp_path, monkeypatch):
    import keyring
    from keyring.backend import KeyringBackend

    class Mem(KeyringBackend):
        priority = 1

        def __init__(self):
            super().__init__()
            self.d = {}

        def get_password(self, s, u):
            return self.d.get((s, u))

        def set_password(self, s, u, p):
            self.d[(s, u)] = p

        def delete_password(self, s, u):
            self.d.pop((s, u), None)

    prev = keyring.get_keyring()
    keyring.set_keyring(Mem())
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "signage,poster")
    from app.main import create_app
    from app.promo import signage_api
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 20)
    # 4단계 라우터는 main.create_app이 SPA 폴백보다 먼저 등록한다(통합).
    a.state.events_root = root
    yield a
    keyring.set_keyring(prev)


@pytest.fixture
async def client(api_app):
    from app.main import HEADER
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app) -> tuple[str, Path]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    return eid, next(p for p in app.state.events_root.iterdir() if p.is_dir())


async def test_api_flag_and_inputs(client, api_app, monkeypatch):
    eid, folder = await _event(client, api_app)
    r = await client.get(f"/api/events/{eid}/promo/signage")
    assert r.status_code == 200 and r.json()["module"] == "signage" and r.json()["inputs"]["items"] == []
    assert len((await client.get(f"/api/events/{eid}/promo/signage/starter")).json()) == 3
    body = {"items": [{"id": "a", "kind": "등록", "main": "등록", "sub": "가상관 로비", "arrow": "→"}]}
    r = await client.put(f"/api/events/{eid}/promo/signage/inputs", json=body)
    assert r.status_code == 200 and ps.read_inputs(folder, "signage").items[0].arrow == "→"
    r = await client.put(f"/api/events/{eid}/promo/signage/inputs", json={"items": [body["items"][0]] * 2})
    assert r.status_code == 422 and "겹칩" in r.json()["error"]
    r = await client.put(f"/api/events/{eid}/promo/signage/inputs",
                         json={"items": [{"id": "a", "kind": "등록", "main": "x", "arrow": "⇒"}]})
    assert r.status_code == 422
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    assert (await client.get(f"/api/events/{eid}/promo/signage")).status_code == 404


async def test_api_render_job_fake(client, api_app):
    from app.jobs.api import manager_for
    eid, folder = await _event(client, api_app)
    r = await client.post(f"/api/events/{eid}/promo/signage/render", json={})
    assert r.status_code == 422                                       # 장 없음
    await client.put(f"/api/events/{eid}/promo/signage/inputs",
                     json={"items": [{"id": "a", "kind": "등록", "main": "등록", "copies": 2}]})
    calls = []

    def fake(ev, inputs, tmp, **kw):
        calls.append(kw)
        return _fake_result(Path(tmp), ev, inputs)

    api_app.state.signage_render = fake
    r = await client.post(f"/api/events/{eid}/promo/signage/render", json={"outputs": ["pdf"]})
    assert r.status_code == 202 and r.json()["kind"] == "promo"
    await manager_for(api_app).drain()
    assert calls and calls[0]["outputs"] == ("pdf",) and calls[0]["folder"] == folder
    v = (await client.get(f"/api/events/{eid}/promo/signage")).json()
    names = [f["file"] for f in v["files"]]
    assert "표시판_A4가로_01.pdf" in names and v["formats"] and v["findings"]
    assert v["changes"]["items"] == []
    r = await client.get(f"/api/events/{eid}/promo/signage/files/표시판_A4가로_01.pdf?inline=1")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    assert (await client.get(f"/api/events/{eid}/promo/signage/files/..%2Fmeta.json")).status_code == 404
    sched = (await client.get(f"/api/events/{eid}/schedule")).json()
    task = next(t for t in sched["tasks"] if t["key"] == "signage_print")
    assert task["status"] == "진행 중"
    # 입력을 바꾸면 '바뀜'
    await client.put(f"/api/events/{eid}/promo/signage/inputs",
                     json={"items": [{"id": "a", "kind": "등록", "main": "등록", "copies": 3}]})
    v = (await client.get(f"/api/events/{eid}/promo/signage")).json()
    assert [i["text"] for i in v["changes"]["items"]] == ["문서별 입력 바뀜"]
    assert v["changes"]["remedies"] == ["reprint"]
    r = await client.post(f"/api/events/{eid}/promo/signage/render", json={"outputs": ["zip"]})
    assert r.status_code == 422


async def test_api_render_real(client, api_app, font):
    from app.jobs.api import manager_for
    eid, folder = await _event(client, api_app)
    await client.put(f"/api/events/{eid}/promo/signage/inputs",
                     json={"items": [{"id": "a", "kind": "등록", "main": "등록", "sub": "가상관 로비", "arrow": "↗"}]})
    r = await client.post(f"/api/events/{eid}/promo/signage/render", json={})
    assert r.status_code == 202
    await manager_for(api_app).drain()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["state"] == "done", job
    v = (await client.get(f"/api/events/{eid}/promo/signage")).json()
    assert {f["format"] for f in v["files"]} == {"pdf", "png"}
    assert not [f for f in v["findings"] if f["level"] == "오류"], v["findings"]
