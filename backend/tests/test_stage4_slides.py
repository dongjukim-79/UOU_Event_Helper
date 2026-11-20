"""4단계 진행 슬라이드(app/promo/slides.py·slides_api.py) 시험 — docs/stage4-design.md 3-4, 9장 '슬라이드'·'묶음
라이선스'·'화면 응답', 질문 24·25·26, 11-1(행사 뒤 삭제와 발표자 이름).

단위 시험은 브라우저 없이 돈다. 렌더·발표 보기 시험은 find_browser와 글꼴(fonts.resolve_vendor)이 있어야 돌고,
없으면 건너뛴다(3단계 렌더 시험과 같은 규칙). 값은 모두 지어낸 것이다(이름 '가상NN', 전화 052-000-0000).
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from datetime import date
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import PromoFormatResult, PromoInputs, Settings, SlideSpec, SlidesInputs
from app.events.schema import EventInput
from app.events.store import EventStore
from app.exporter.pdf import find_browser
from app.modules import registry
from app.promo import render as R
from app.promo import slides as S
from app.promo import store as ps

PROGRAM = [
    {"start": "14:00", "end": "14:10", "title": "개회"},
    {"start": "14:10", "end": "14:40", "title": "사례 발표 1", "owner": "가상06", "affiliation": "가상학과",
     "topic": "행정 업무 자동화 사례"},
    {"start": "14:40", "end": "15:10", "title": "사례 발표 2", "owner": "가상07", "affiliation": "가상지원팀",
     "topic": "수업 속 AI 활용"},
    {"start": "15:10", "end": "15:30", "title": "휴식"},
    {"start": "15:30", "end": "16:00", "title": "종합 토론", "owner": "가상08"},
    {"start": "16:00", "title": "폐회"},
]
EVENT = {
    "title": "가상 AI 활용 사례 공유회", "kind": "공유회", "purpose": "사례 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T16:10:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "교무처"},
    "program": PROGRAM,
}
POSTER_GREEN = (
    "<style>:root{--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:bar}"
    "main{display:grid}</style>"
    '<main data-role="poster"><p data-role="eyebrow">함께 나누는 자리</p>'
    '<h1 data-role="title"><span data-em>{{행사명}}</span></h1>'
    '<p data-role="subtitle">현장의 사례를 나눕니다</p>'
    '<div data-role="facts">{{일시}} {{장소}} {{주최}}</div>'
    '<div data-role="program">{{식순표}}</div>'
    '<div data-slot="logo"></div><div data-slot="qr"></div></main>'
)
QR_URL = "https://forms.gle/AbCdEfGhIjKlMnOp1"


def make(tmp_path: Path, **over):
    data = dict(EVENT, **over)
    store = EventStore(tmp_path)
    event, name = store.create(EventInput.model_validate(data))
    return store, event, tmp_path / name


def put_poster(folder: Path, html: str = POSTER_GREEN, qr_url: str | None = QR_URL) -> None:
    d = ps.artifact_dir(folder, "poster")
    d.mkdir(parents=True, exist_ok=True)
    (d / ps.CURRENT_FILE).write_text(html, encoding="utf-8")
    ps.write_inputs(folder, "poster", PromoInputs(qr_url=qr_url, contact="가상지원팀 052-000-0000"))


def kinds(deck: S.Deck) -> list[str]:
    return [s.spec.kind for s in deck.slides]


# ---- 장 구성(질문 26) -----------------------------------------------------------------------------

def test_default_composition(tmp_path):
    _, event, folder = make(tmp_path)
    deck = S.build_deck(event, folder)
    # 대기·표지·식순·발표자들(owner + 소속·주제가 있는 행)·폐회. 포스터 QR이 없으면 QR 장 없음
    assert kinds(deck) == ["대기", "표지", "식순", "발표자", "발표자", "폐회"]
    assert [s.spec.program_index for s in deck.slides if s.spec.kind == "발표자"] == [1, 2]
    assert [s.n for s in deck.slides] == list(range(1, 7))
    put_poster(folder)
    deck = S.build_deck(event, folder)
    assert kinds(deck) == ["대기", "표지", "식순", "발표자", "발표자", "QR", "폐회"]
    qr = next(s for s in deck.slides if s.spec.kind == "QR")
    assert qr.slots == ("logo", "qr") and 'data-slot="qr"' in qr.main_html


def test_auto_highlight_after_program(tmp_path):
    _, event, folder = make(tmp_path)
    inp = SlidesInputs(auto_highlight=True, slides=[
        SlideSpec(id="a", kind="표지"), SlideSpec(id="b", kind="식순"),
        SlideSpec(id="c", kind="식순 강조", program_index=3), SlideSpec(id="d", kind="폐회")])
    deck = S.build_deck(event, folder, inputs=inp)
    ks = [(s.spec.kind, s.spec.program_index) for s in deck.slides]
    # 첫 '식순' 바로 뒤에 식순 줄마다 한 장, 이미 있는 순번(3)은 다시 넣지 않음
    assert ks[:2] == [("표지", None), ("식순", None)]
    assert ks[2:7] == [("식순 강조", i) for i in (0, 1, 2, 4, 5)]
    assert ks[7:] == [("식순 강조", 3), ("폐회", None)]
    hl = deck.slides[2]
    assert hl.main_html.count("data-current") == 1
    rows = re.findall(r"<tr[^>]*>", hl.main_html)
    assert rows[0] == '<tr data-current="1">' and len(rows) == len(PROGRAM)


def test_bad_index_and_missing_qr_are_skipped_with_findings(tmp_path):
    _, event, folder = make(tmp_path)
    inp = SlidesInputs(slides=[
        SlideSpec(id="a", kind="발표자", program_index=99), SlideSpec(id="b", kind="식순 강조"),
        SlideSpec(id="c", kind="QR"), SlideSpec(id="d", kind="QR", qr_url="ftp://example.com/x"),
        SlideSpec(id="e", kind="자유"), SlideSpec(id="f", kind="자유", title="국민의례", body="모두 일어서 주십시오"),
    ])
    deck = S.build_deck(event, folder, inputs=inp)
    assert [s.spec.id for s in deck.slides] == ["f"] and deck.slides[0].n == 1
    msgs = [(f.level, f.kind) for f in deck.findings]
    assert ("오류", "슬롯") in msgs and ("주의", "QR") in msgs and ("오류", "QR") in msgs and ("주의", "슬롯") in msgs
    empty = S.build_deck(event, folder, inputs=SlidesInputs(slides=[SlideSpec(id="x", kind="자유")]))
    assert empty.slides == [] and any(f.level == "오류" and "만들 장이 없습니다" in f.message for f in empty.findings)


def test_speaker_slide_owner_toggle_and_no_photo(tmp_path):
    _, event, folder = make(tmp_path)
    on = S.build_deck(event, folder, inputs=SlidesInputs(slides=[SlideSpec(id="a", kind="발표자", program_index=1)]))
    off = S.build_deck(event, folder, inputs=SlidesInputs(slides=[
        SlideSpec(id="a", kind="발표자", program_index=1, show_owner=False)]))
    assert "가상06" in on.slides[0].text and "가상학과" in on.slides[0].text and "행정 업무 자동화 사례" in on.slides[0].text
    assert "가상06" not in off.slides[0].text and "행정 업무 자동화 사례" in off.slides[0].text
    # 사진 없음(질문 24 (a)) — 로고 밖 그림이 없다
    for d in (on, off):
        assert d.slides[0].main_html.count("<img") == 1 and 'class="logo"' in d.slides[0].main_html
    # 식순 장 발표자 열 끄기
    prog = S.build_deck(event, folder, inputs=SlidesInputs(slides=[SlideSpec(id="p", kind="식순", show_owner=False)]))
    assert "가상06" not in prog.slides[0].text and "사례 발표 1" in prog.slides[0].text


def test_facts_dates_24h_and_free_text_is_escaped(tmp_path):
    _, event, folder = make(tmp_path)
    inp = SlidesInputs(slides=[SlideSpec(id="w", kind="대기"),
                               SlideSpec(id="f", kind="자유", title="안내", body="<b>휴대전화</b>는\n무음으로")])
    deck = S.build_deck(event, folder, inputs=inp)
    wait, free = deck.slides
    assert "2026. 12. 4.(금) 14:00~16:10" in wait.text and "가상관 101호" in wait.text
    assert '<span class="fact" data-fact="일시">' in wait.main_html
    assert "&lt;b&gt;휴대전화&lt;/b&gt;는<br>무음으로" in free.main_html and "<b>" not in free.main_html
    # 보이는 글자 사실 대조: 끼운 값이 그대로 있으므로 '필수 사실 누락' 없음
    assert not [f for f in deck.findings if f.kind in ("필수 사실 누락", "표식", "날짜 표기", "시각 표기")]
    bad = S.build_deck(event, folder, inputs=SlidesInputs(slides=[
        SlideSpec(id="f", kind="자유", title="다음 행사", body="2026. 12. 9.(월) 10:00")]))
    assert any(f.kind in ("요일", "근거 없는 날짜") for f in bad.findings)


def test_no_ai_declaration():
    m = registry.get("slides")
    assert m is not None and m.uses_llm is False and m.screen == "promo" and m.stage == 4
    src = (Path(S.__file__)).read_text(encoding="utf-8") + Path(S.__file__).with_name("slides_api.py").read_text(
        encoding="utf-8")
    assert "app.llm" not in src and "router.generate" not in src


# ---- 표지·테마 -----------------------------------------------------------------------------------

def test_cover_from_poster_green_theme(tmp_path):
    _, event, folder = make(tmp_path)
    put_poster(folder)
    deck = S.build_deck(event, folder)
    assert deck.cover_source == "poster"
    cover = next(s for s in deck.slides if s.spec.kind == "표지")
    assert 'data-theme="dark"' in cover.main_html and 'class="ft ft-landscape"' in cover.main_html
    assert 'data-slide="2"' in cover.main_html and "{{" not in cover.main_html
    assert "가상 AI 활용 사례 공유회" in cover.text and "2026. 12. 4.(금)" in cover.text
    assert "<span data-em>" in cover.main_html                  # 강조 마크업이 옮겨짐
    assert "식순" not in cover.text                            # 식순은 따로 장이 있다(표지에서 뺌)
    assert 'data-slot="qr"' in cover.main_html                 # 포스터 모집 QR
    others = [s for s in deck.slides if s.spec.kind != "표지"]
    assert all("--t-bg:var(--c-primary)" in s.main_html for s in others)
    assert all('data-white="box"' in s.main_html or 'data-white="official"' in s.main_html for s in others)
    for path in deck.files.values():
        assert path.suffix == ".svg" and path.is_file()


def test_cover_school_default_without_poster_or_when_off(tmp_path):
    _, event, folder = make(tmp_path)
    deck = S.build_deck(event, folder)
    cover = next(s for s in deck.slides if s.spec.kind == "표지")
    assert deck.cover_source == "school" and 'data-theme="light"' in cover.main_html
    assert all("--t-bg:var(--c-canvas)" in s.main_html for s in deck.slides if s.spec.kind != "표지")
    put_poster(folder)
    off = S.build_deck(event, folder, inputs=SlidesInputs(theme_from_poster=False))
    assert off.cover_source == "school"


def test_slide_css_uses_tokens_only():
    css = S.slide_css()
    assert not re.search(r"\d(px|mm|pt|cm|in)\b", css)
    assert "body>main{--fs-hero:" in css          # 장마다 --fs-scale이 먹도록 단계 토큰을 다시 선언
    assert "break-after:page" in css


# ---- 발표 보기 묶음(앱 고정 스크립트·라이선스) ---------------------------------------------------------

def _fake_font(tmp_path: Path, kind: str) -> R.RenderFont:
    faces = []
    tmp_path.mkdir(parents=True, exist_ok=True)
    for w in (400, 700):
        p = tmp_path / f"user-file-{kind}-{w}.ttf"
        p.write_bytes(f"font {kind} {w}".encode())
        faces.append((p, w))
    return R.RenderFont(faces=faces, sha256=hashlib.sha256(kind.encode()).hexdigest(), label=kind, kind=kind)


@pytest.mark.parametrize("kind", ["brand", "pretendard"])
def test_bundle_zip_contents_and_license(tmp_path, kind):
    _, event, folder = make(tmp_path / "ev")
    deck = S.build_deck(event, folder)
    lic = tmp_path / "OFL.txt"
    lic.write_text("SIL Open Font License 1.1 (시험용 사본)", encoding="utf-8")
    font = _fake_font(tmp_path, kind)
    data = S.bundle_zip(deck, font, scales={3: 0.92}, license_path=lic)
    z = zipfile.ZipFile(__import__("io").BytesIO(data))
    names = set(z.namelist())
    assert "index.html" in names
    assert {f"fonts/{kind}-400.ttf", f"fonts/{kind}-700.ttf"} <= names
    assert ("fonts/LICENSE" in names) is (kind == "pretendard")       # Pretendard로 대신했을 때만(OFL 2항)
    assert all(not n.startswith("fonts/user-file") for n in names)    # 사용자 PC 파일 이름을 넣지 않음
    assert {k for k in deck.files} <= names and any(n.startswith("assets/logo/") for n in names)
    page = z.read("index.html").decode("utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert scripts == [S.PRESENT_JS]                                  # 앱 고정 스크립트 하나뿐
    h = "sha256-" + base64.b64encode(hashlib.sha256(S.PRESENT_JS.encode()).digest()).decode()
    assert f"script-src '{h}'" in page and "script-src 'none'" not in page
    assert not re.search(r"""(src|href)\s*=\s*["']?https?:|url\(\s*["']?https?:|@import""", page, re.I)
    assert not re.search(r"<[^>]+\son[a-z]+\s*=", page, re.I)
    assert 'data-slide="3"' in page and "--fs-scale:0.92" in page     # 장별 맞춤 배율이 그 장에 실림
    assert "@media print{.ueh-hint{display:none}}" in page
    assert page.count("<main ") == len(deck.slides)


def test_malgun_is_not_bundled(tmp_path):
    _, event, folder = make(tmp_path / "ev")
    deck = S.build_deck(event, folder)
    data = S.bundle_zip(deck, _fake_font(tmp_path, "malgun"))
    z = zipfile.ZipFile(__import__("io").BytesIO(data))
    assert not [n for n in z.namelist() if n.startswith("fonts/")]
    assert "local('Malgun Gothic')" in z.read("index.html").decode()


# ---- 저장·바뀜·삭제 -----------------------------------------------------------------------------------

def _fake_render(deck: S.Deck, tmp: Path, font: R.RenderFont) -> S.DeckRender:
    tmp.mkdir(parents=True, exist_ok=True)
    out = []
    for s in deck.slides:
        png = tmp / f"{s.n}.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n fake")
        res = PromoFormatResult(format_id=f"slide_{s.n:02d}", frame="landscape", font_sha256=font.sha256,
                                source_sha256="", fit_steps=1 if s.n == 3 else 0, fs_scale=0.92 if s.n == 3 else 1.0)
        out.append(S.SlideRender(s.n, res, png))
    pdf = tmp / "deck.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    return S.DeckRender(out, pdf, {s.n: (0.92 if s.n == 3 else 1.0) for s in deck.slides}, font)


def _commit(store, event, folder, tmp_path, font=None):
    deck = S.build_deck(event, folder)
    font = font or _fake_font(tmp_path, "brand")
    snap = ps.take_snapshot(event, folder, "slides")
    return deck, S.commit(event, folder, deck, _fake_render(deck, tmp_path / "r", font), snap)


def test_commit_writes_exports_pages_and_meta(tmp_path):
    store, event, folder = make(tmp_path / "ev")
    deck, meta = _commit(store, event, folder, tmp_path)
    exp = ps.exports_dir(folder, "slides")
    assert sorted(p.name for p in exp.iterdir() if p.is_file()) == ["진행슬라이드.pdf", "진행슬라이드_발표보기.zip"]
    assert sorted(p.name for p in (exp / "pages").iterdir()) == [f"{n:02d}.png" for n in range(1, len(deck.slides) + 1)]
    assert (ps.artifact_dir(folder, "slides") / S.DECK_FILE).is_file()
    assert meta.files == ["진행슬라이드.pdf", "진행슬라이드_발표보기.zip"]
    assert [e.format for e in meta.promo_exports] == ["pdf", "zip"]
    assert len({e.font_sha256 for e in meta.promo_exports}) == 1          # PDF와 묶음이 같은 글꼴
    assert "@inputs" in meta.field_hashes and set(meta.artifact_hashes) == {"poster", "scenario"}
    assert len(meta.format_results) == len(deck.slides)
    # 두 번째 출력은 덮어쓰지 않는다(_02)
    _, meta2 = _commit(store, event, folder, tmp_path / "2")
    assert meta2.files == ["진행슬라이드_02.pdf", "진행슬라이드_발표보기_02.zip"] and len(meta2.promo_exports) == 4
    view = S.build_view(event, folder)
    assert [p.png for p in view.pages] == [f"{n:02d}.png" for n in range(1, len(deck.slides) + 1)]
    assert view.pages[2].fs_scale == 0.92 and view.changes.items == []
    assert view.module == "slides" and view.script_sha256 == S.script_hash()
    # 카드 값(1-3 ②)
    flags = ps.card_flags(folder, "slides")
    assert set(flags["finding_counts"]) == {"오류", "주의", "정보"}


def test_stale_poster_scenario_program_inputs(tmp_path):
    store, event, folder = make(tmp_path / "ev")
    put_poster(folder)
    _commit(store, event, folder, tmp_path)
    assert S.build_view(event, folder).changes.items == []
    # 포스터 현재본이 바뀌면 '포스터 바뀜'
    (ps.artifact_dir(folder, "poster") / ps.CURRENT_FILE).write_text(POSTER_GREEN.replace("함께", "모두"), encoding="utf-8")
    # 시나리오가 생기면(만들 때 없던 산출물) '시나리오 바뀜'
    sd = folder / "outputs" / "scenario"
    sd.mkdir(parents=True)
    (sd / "document.md").write_text("# 가상 시나리오\n개회 사례 발표 1\n", encoding="utf-8")
    # 입력 바뀜
    ps.write_inputs(folder, "slides", SlidesInputs(auto_highlight=True))
    # 식순 바뀜(event.program)
    ev2 = event.model_copy(update={"program": event.program[:-1]})
    view = S.build_view(ev2, folder)
    assert [i.text for i in view.changes.items] == [
        "기본정보 바뀜(프로그램)", "문서별 입력 바뀜", "앞선 산출물 바뀜(포스터, 행사 시나리오)"]
    assert view.changes.remedies == ["reprint"]
    # 시나리오 대조(정보): 시나리오에 없는 순서 이름
    info = [f for f in view.findings if f.kind == "확인 필요"]
    assert info and info[0].level == "정보" and "사례 발표 2" in info[0].excerpt


def test_privacy_purge_removes_named_slide_exports(tmp_path):
    """11-1: 명단에 있는 발표자 이름은 행사 뒤 삭제(outputs:names)가 deck.html을 되돌리고 PDF·zip·PNG를 지운다."""
    from app.privacy import redact
    from print_support import person, write_roster
    store, event, folder = make(tmp_path / "ev")
    _commit(store, event, folder, tmp_path)
    write_roster(folder, [person(6, category="발표자")])
    base = ps.artifact_dir(folder, "slides")
    assert "가상06" in (base / S.DECK_FILE).read_text(encoding="utf-8")
    rp = redact.plan(folder)
    targets = {p.path.relative_to(base).as_posix() for p in rp.delete if p.path.is_relative_to(base)}
    assert {"exports/진행슬라이드.pdf", "exports/진행슬라이드_발표보기.zip"} <= targets
    assert any(t.startswith("exports/pages/") for t in targets)
    redact.apply(folder, rp=rp)
    assert "가상06" not in (base / S.DECK_FILE).read_text(encoding="utf-8")
    assert not [p for p in ps.exports_dir(folder, "slides").rglob("*") if p.is_file()]
    view = S.build_view(event, folder)
    assert view.files == [] and all(p.png is None for p in view.pages)
    assert redact.remaining_hits(folder, redact.load_names(folder)) == 0


def test_privacy_names_outside_roster_are_not_found(tmp_path):
    """한계(3단계와 같음): 명단·names.json에 없는 이름은 찾지 못해 출력이 남는다(행사 정보 program.owner 그대로)."""
    from app.privacy import redact
    from print_support import person, write_roster
    store, event, folder = make(tmp_path / "ev")
    _commit(store, event, folder, tmp_path)
    write_roster(folder, [person(1)])               # 가상01 — 슬라이드에 없음
    rp = redact.plan(folder)
    assert not [p for p in rp.delete if "slides" in p.path.parts]


# ---- API ------------------------------------------------------------------------------------------

TOKEN = "test-token-0123456789"
HOST = "http://127.0.0.1:8765"


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture
def app(tmp_path, mem_keyring, monkeypatch):
    from app.main import create_app
    from app.promo import slides_api
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "slides")
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 20)
    # 4단계 라우터는 main.create_app이 SPA 폴백보다 먼저 등록한다(통합).
    a.state.events_root = root
    return a


@pytest.fixture
async def client(app):
    from app.main import HEADER
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=HOST, headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app):
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = next(p for p in app.state.events_root.iterdir() if p.is_dir())
    return eid, folder


async def test_api_flag_view_inputs(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    r = await client.get(f"/api/events/{eid}/promo/slides/deck")
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["module"] == "slides" and [p["kind"] for p in v["pages"]][:3] == ["대기", "표지", "식순"]
    assert v["cover_source"] == "school" and v["files"] == []
    r = await client.put(f"/api/events/{eid}/promo/slides/deck/inputs",
                         json={"slides": [{"id": "a", "kind": "표지"}, {"id": "a", "kind": "폐회"}]})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    r = await client.put(f"/api/events/{eid}/promo/slides/deck/inputs", json={"slides": [{"id": "a", "kind": "없는 장"}]})
    assert r.status_code == 422
    r = await client.put(f"/api/events/{eid}/promo/slides/deck/inputs",
                         json={"slides": [{"id": "a", "kind": "표지"}, {"id": "b", "kind": "폐회", "title": "또 만나요"}]})
    assert r.status_code == 200 and [p["kind"] for p in r.json()["pages"]] == ["표지", "폐회"]
    assert ps.read_inputs(folder, "slides").slides[1].title == "또 만나요"
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    assert (await client.get(f"/api/events/{eid}/promo/slides/deck")).status_code == 404
    assert (await client.post(f"/api/events/{eid}/promo/slides/deck/render")).status_code == 404


async def test_api_render_job_files_and_headers(client, app, monkeypatch, tmp_path):
    from app.jobs.api import manager_for
    from app.promo import slides_api
    eid, folder = await _event(client, app)
    calls = []

    def fake_render(deck, font, tmp, *, flag=None, browser=None, settings=None, source_sha256=""):
        calls.append(len(deck.slides))
        return _fake_render(deck, Path(tmp), font)
    monkeypatch.setattr(slides_api, "render_deck", fake_render)
    monkeypatch.setattr(S, "font_for", lambda s: (_fake_font(tmp_path, "pretendard"), type("C", (), {"license": None})()))
    r = await client.post(f"/api/events/{eid}/promo/slides/deck/render")
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "promo" and job["state"] in ("queued", "exporting")
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done", done
    assert calls == [6]
    v = (await client.get(f"/api/events/{eid}/promo/slides/deck")).json()
    assert [f["file"] for f in v["files"]] == ["진행슬라이드.pdf", "진행슬라이드_발표보기.zip"]
    assert v["pages"][0]["png"] == "01.png" and v["running_job"] is None
    base = f"/api/events/{eid}/promo/slides/deck"
    r = await client.get(base + "/files/진행슬라이드.pdf?inline=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")
    r = await client.get(base + "/files/진행슬라이드_발표보기.zip?inline=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-security-policy"].startswith("sandbox")
    z = zipfile.ZipFile(__import__("io").BytesIO(r.content))
    assert "fonts/LICENSE" in z.namelist()                          # Pretendard 대체 → 라이선스 동봉
    for bad in ("..%2Fmeta.json", "pages", ".hidden", "..%2F..%2Fevent.json"):
        assert (await client.get(base + f"/files/{bad}")).status_code == 404
    r = await client.get(base + "/pages/1.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert (await client.get(base + "/pages/99.png")).status_code == 404
    tasks = {t["key"]: t["status"] for t in (await client.get(f"/api/events/{eid}/schedule")).json()["tasks"]}
    assert tasks["slides_prepare"] == "진행 중"


async def test_api_cancel_waits_thread_and_writes_nothing(client, app, monkeypatch, tmp_path):
    """7-4: 취소하면 렌더 스레드가 깃발을 보고 끝날 때까지 busy(같은 모듈 새 작업 409), exports·meta는 쓰지 않음."""
    import asyncio
    import threading
    import time
    from app.jobs.api import manager_for
    from app.promo import slides_api
    eid, folder = await _event(client, app)
    started = threading.Event()
    seen = {}

    def slow_render(deck, font, tmp, *, flag=None, browser=None, settings=None, source_sha256=""):
        started.set()
        while not flag.is_set():
            time.sleep(0.02)
        time.sleep(0.3)               # 판형 경계까지 조금 더 걸림
        seen["thread_done"] = True
        raise R.RenderCancelled()
    monkeypatch.setattr(slides_api, "render_deck", slow_render)
    monkeypatch.setattr(S, "font_for", lambda s: (_fake_font(tmp_path, "brand"), None))
    job = (await client.post(f"/api/events/{eid}/promo/slides/deck/render")).json()
    for _ in range(200):
        if started.is_set():
            break
        await asyncio.sleep(0.02)
    assert started.is_set()
    from app.jobs.manager import JobConflict
    m = manager_for(app)
    m.cancel(job["id"])                                           # 같은 루프: 태스크에 취소를 보냄

    async def nothing(ctx):
        return None
    with pytest.raises(JobConflict):                              # 스레드가 끝날 때까지 busy(새 작업 409)
        m.submit(eid, "slides", nothing, kind="promo", initial_state="exporting", depends_on=[])
    assert not seen.get("thread_done")
    await manager_for(app).drain(timeout=10)
    assert seen.get("thread_done")
    assert (await client.get(f"/api/jobs/{job['id']}")).json()["state"] == "cancelled"
    assert not ps.exports_dir(folder, "slides").exists() and ps.read_meta(folder, "slides") is None


def test_render_deck_cancelled_before_start(tmp_path):
    import threading
    _, event, folder = make(tmp_path / "ev")
    flag = threading.Event()
    flag.set()
    with pytest.raises(R.RenderCancelled):
        S.render_deck(S.build_deck(event, folder), _fake_font(tmp_path, "brand"), tmp_path / "r", flag=flag)


async def test_api_render_failure_message(client, app, monkeypatch):
    from app.jobs.api import manager_for
    from app.promo import slides_api
    eid, _ = await _event(client, app)

    def boom(*a, **k):
        raise R.RenderError("글꼴을 불러오지 못했습니다: 시험")
    monkeypatch.setattr(slides_api, "render_deck", boom)
    job = (await client.post(f"/api/events/{eid}/promo/slides/deck/render")).json()
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "failed" and "글꼴" in done["error"]


# ---- 실제 렌더(브라우저·글꼴이 있을 때) ------------------------------------------------------------------

@pytest.fixture(scope="module")
def vendor_font():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    try:
        return S.font_for(Settings())
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")


LONG_PROGRAM = [{"start": f"{9 + i // 2:02d}:{(i % 2) * 30:02d}", "title": f"가상 순서 {i + 1} 진행과 안내"}
                for i in range(12)]


@pytest.fixture(scope="module")
def rendered_deck(tmp_path_factory, vendor_font):
    tmp = tmp_path_factory.mktemp("slides_render")
    program = PROGRAM + LONG_PROGRAM[:6]
    _, event, folder = make(tmp / "ev", program=program)
    put_poster(folder)
    ps.write_inputs(folder, "slides", SlidesInputs(auto_highlight=False, slides=[
        SlideSpec(id="w", kind="대기", qr_url=QR_URL), SlideSpec(id="c", kind="표지"), SlideSpec(id="p", kind="식순"),
        SlideSpec(id="h", kind="식순 강조", program_index=4), SlideSpec(id="s", kind="발표자", program_index=1),
        SlideSpec(id="q", kind="QR", qr_url=QR_URL, title="만족도 조사"),
        SlideSpec(id="b", kind="휴식", program_index=3, body="15:30에 다시 시작합니다"),
        SlideSpec(id="f", kind="자유", title="국민의례", body="모두 일어서 주십시오\n국기에 대한 경례"),
        SlideSpec(id="z", kind="폐회")]))
    deck = S.build_deck(event, folder)
    font, _choice = vendor_font
    r = S.render_deck(deck, font, tmp / "r")
    meta = S.commit(event, folder, deck, r, ps.take_snapshot(event, folder, "slides"),
                    license_path=getattr(_choice, "license", None))
    return event, folder, deck, r, meta


def _pdf_pages(pdf: Path) -> tuple[int, list[tuple[float, float]]]:
    tool = shutil.which("pdfinfo")
    if tool:
        out = subprocess.run([tool, "-l", "999", str(pdf)], capture_output=True, text=True, timeout=30).stdout
        sizes = [(float(a), float(b)) for a, b in re.findall(r"Page\s+\d+ size:\s+([\d.]+) x ([\d.]+) pts", out)]
        return int(re.search(r"Pages:\s+(\d+)", out).group(1)), sizes
    data = pdf.read_bytes()
    boxes = [(float(c), float(d)) for _, _, c, d in re.findall(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", data)]
    return len(boxes), boxes


def test_render_pdf_pages_and_png(rendered_deck):
    event, folder, deck, r, meta = rendered_deck
    assert len(deck.slides) == 9
    pdf = ps.exports_dir(folder, "slides") / meta.files[0]
    n, sizes = _pdf_pages(pdf)
    assert n == 9                                                   # 장마다 1쪽
    assert all(abs(w - 1440) < 1 and abs(h - 810) < 1 for w, h in sizes)
    for p in sorted((ps.exports_dir(folder, "slides") / "pages").glob("*.png")):
        head = p.read_bytes()[:24]
        assert head[:8] == b"\x89PNG\r\n\x1a\n"
        assert int.from_bytes(head[16:20], "big") == 1920 and int.from_bytes(head[20:24], "big") == 1080
    # 넘침·겹침·슬롯 오류 0(긴 식순은 맞춤 고리가 줄임)
    errs = [f for f in meta.findings if f.level == "오류"]
    assert errs == [], [f.message for f in errs]
    assert all(sr.result.fit_steps <= R.FIT_MAX_STEPS for sr in r.slides)
    assert all(sr.result.blocked_requests == 0 for sr in r.slides)


def test_render_pdf_font_is_not_type3(rendered_deck):
    _, folder, _, _, meta = rendered_deck
    tool = shutil.which("pdffonts")
    if not tool:
        pytest.skip("pdffonts 없음")
    out = subprocess.run([tool, str(ps.exports_dir(folder, "slides") / meta.files[0])], capture_output=True, text=True,
                         timeout=30).stdout
    rows = [l for l in out.splitlines()[2:] if l.strip()]
    assert rows and not [l for l in rows if "Type 3" in l]


def test_present_bundle_keys_fonts_and_no_overflow(rendered_deck, tmp_path):
    from playwright.sync_api import sync_playwright
    _, folder, deck, r, meta = rendered_deck
    zpath = ps.exports_dir(folder, "slides") / meta.files[1]
    out = tmp_path / "bundle"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(out)
        names = z.namelist()
    font = r.font
    # PDF와 묶음이 같은 글꼴: 묶음의 글꼴 파일 바이트 = 렌더 글꼴 파일
    served = font.served()
    assert served and all((out / k).read_bytes() == p.read_bytes() for k, p in served.items())
    assert ("fonts/LICENSE" in names) is (font.kind == "pretendard")
    url = (out / "index.html").as_uri()
    info = find_browser()
    with sync_playwright() as pw:
        b = pw.chromium.launch(**({} if info.how == "playwright-chromium" else {"channel": info.how}))
        try:
            requests: list[str] = []
            ctx = b.new_context(viewport={"width": 1366, "height": 768})
            page = ctx.new_page()
            page.on("request", lambda q: requests.append(q.url))
            page.goto(url)
            faces = page.evaluate("async () => { await document.fonts.ready; return [...document.fonts].map(f => f.status); }")
            assert faces and all(s == "loaded" for s in faces)
            assert page.evaluate("window.__slide") == 0
            seq = []
            for key in ("ArrowRight", "ArrowRight", "ArrowLeft", "End", "Home", " ", "PageDown", "Backspace"):
                page.keyboard.press(key)
                seq.append(page.evaluate("window.__slide"))
            assert seq == [1, 2, 1, 8, 0, 1, 2, 1]
            assert page.evaluate("location.hash") == "#2"
            k = float(page.evaluate("getComputedStyle(document.body).getPropertyValue('--k')"))
            assert abs(k - min(1366 / 1920, 768 / 1080)) < 1e-3
            page.goto(url + "#3")
            page.reload()
            assert page.evaluate("window.__slide") == 2
            assert page.evaluate("document.querySelectorAll('body>main.on').length") == 1
            page.keyboard.press("f")
            page.wait_for_timeout(300)
            assert page.evaluate("!!document.fullscreenElement")
            # 외부 요청 0(파일 안 자원만)
            assert requests and all(u.startswith("file://") for u in requests)
            ctx.close()
            # 인쇄 매체: 스크립트가 꺼지고 안내 문구 숨김, 모든 장이 보임
            ctx = b.new_context(viewport={"width": 1920, "height": 1080})
            page = ctx.new_page()
            page.emulate_media(media="print")
            page.goto(url)
            assert page.evaluate("document.body.classList.contains('present')") is False
            assert page.evaluate("getComputedStyle(document.querySelector('.ueh-hint')).display") == "none"
            ctx.close()
            # 묶음 글꼴 기준 넘침 0: 1920×1080에서 장마다 그 장만 남기고 측정
            ctx = b.new_context(viewport={"width": 1920, "height": 1080})
            page = ctx.new_page()
            page.goto(url)
            page.evaluate("async () => { await document.fonts.ready; }")
            page.evaluate("() => document.querySelector('.ueh-hint').remove()")
            page.evaluate("(() => {" + R.CHECK_JS + "\n})()")
            opts = R.check_opts(deck.fmt, Settings(), overflow_only=True)
            for i in range(len(deck.slides)):
                bad = page.evaluate("""([i, o]) => {
                    const all = [...document.querySelectorAll('body>main')];
                    all.forEach((m, j) => { m.style.display = j === i ? '' : 'none'; m.classList.toggle('on', j === i); });
                    return window.__check(o).issues.map(x => x.check);
                }""", [i, opts])
                assert not set(bad) & R.FIT_CHECKS, (i + 1, bad)
            ctx.close()
        finally:
            b.close()


def test_cover_apply_deadline_date_is_not_unsupported(tmp_path):
    """E2E 2026-11-17: 포스터 신청 칸('12월 1일까지 신청')을 끼운 표지가 '근거 없는 날짜'로 걸렸다.
    끼운 값의 날짜는 근거가 있고, 장에 직접 쓴 다른 날짜는 여전히 걸린다."""
    _, event, folder = make(tmp_path)
    put_poster(folder, POSTER_GREEN.replace("{{주최}}", "{{주최}} {{신청}}"))
    ps.write_inputs(folder, "poster", PromoInputs(qr_url=QR_URL, contact="가상지원팀 052-000-0000",
                                                  apply_text="12월 1일까지 신청"))
    deck = S.build_deck(event, folder)
    cover = next(s for s in deck.slides if s.spec.kind == "표지")
    assert "12월 1일까지 신청" in cover.text
    assert not [f for f in deck.findings if f.kind == "근거 없는 날짜"], [f.message for f in deck.findings]
    bad = S.build_deck(event, folder, inputs=SlidesInputs(slides=[
        SlideSpec(id="f", kind="자유", title="안내", body="12월 2일에 다시 모입니다")]))
    assert [f for f in bad.findings if f.kind == "근거 없는 날짜"]
