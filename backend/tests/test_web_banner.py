"""행사 소개 페이지 웹 배너(og1200, docs/event-page-design.md 7-3·E7) 시험.

단위: 판형(1200×630·landscape·홍보물 판형 사전 밖), 학교 기본 테마(초록 바탕·흰 글자), 포스터 대표 시안 테마
이어받기·허용 짝 밖 대체, 내용(행사명·일시·로고만, 이스케이프), 로고는 기존 시그니처 파일.
통합(브라우저·글꼴이 있을 때만, 기존 홍보물 시험과 같은 건너뛰기): 실제 렌더 크기·JPEG 300KB 이하·가운데 1:1 안쪽.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone

import pytest

from app.contracts import PROMO_FORMATS
from app.events.schema import Event
from app.exporter.pdf import find_browser
from app.promo import store as ps
from app.promo import web_banner as W

KST = timezone(timedelta(hours=9))


def make_event(**kw) -> Event:
    base = dict(id="e_virtual01", title="가상01 업무 활용 사례 공유회", kind="공유회",
                created_at=datetime(2026, 11, 1, tzinfo=KST), updated_at=datetime(2026, 11, 1, tzinfo=KST),
                starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
                venue={"name": "가상관 101호"}, organizer={"department": "가상지원팀"})
    base.update(kw)
    return Event.model_validate(base)


def write_poster(folder, css: str) -> None:
    d = ps.artifact_dir(folder, "poster")
    d.mkdir(parents=True, exist_ok=True)
    (d / "current.html").write_text(f"<style>:root{{{css}}}</style><main data-role=\"poster\">"
                                    "<h1 data-role=\"title\">{{행사명}}</h1></main>", encoding="utf-8")


def test_format_is_separate_from_promo_formats():
    f = W.OG1200
    assert (f.id, f.w, f.h, f.unit, f.frame, f.safe, f.min_pt, f.qr_min) == \
        ("og1200", 1200, 630, "px", "landscape", 48, 24, 0)
    assert "og1200" not in PROMO_FORMATS                     # 포스터·표시판 판형 선택지에 안 나타남(7-3)


def test_school_default_theme_without_poster(tmp_path):
    th = W.resolve_theme(tmp_path)
    assert th.pair == "green" and not th.from_poster
    assert th.values["bg"] == "var(--c-primary)" and th.values["fg"] == "var(--c-on-dark)"
    assert W.resolve_theme(None).pair == "green"


def test_theme_from_poster_and_fallback(tmp_path):
    write_poster(tmp_path, "--t-bg:var(--c-primary-deep);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent)")
    th = W.resolve_theme(tmp_path)
    assert th.pair == "deep" and th.from_poster
    write_poster(tmp_path, "--t-bg:var(--c-canvas);--t-fg:var(--c-ink);--t-accent:var(--c-primary)")
    assert W.resolve_theme(tmp_path).pair == "light"
    # 허용 짝 밖이면 학교 기본(초록)
    write_poster(tmp_path, "--t-bg:var(--c-gray);--t-fg:var(--c-accent)")
    th = W.resolve_theme(tmp_path)
    assert th.pair == "green" and not th.from_poster


def test_content_title_when_logo_only_and_escaped(tmp_path):
    ev = make_event(title="<b>가상</b> & 공유회")
    doc, theme, logo = W.build_doc(ev, tmp_path)
    m = doc.content
    assert "&lt;b&gt;가상&lt;/b&gt; &amp; 공유회" in m and "<b>" not in m
    assert "2026. 12. 10.(목) 14:00~17:00" in m
    assert 'data-slot="logo"' in m and logo.src in doc.files            # 기존 시그니처 파일을 그대로 공급
    assert doc.files[logo.src].suffix == ".svg"
    assert "qr" not in m.lower() and "가상관" not in m                 # QR·장소·작은 글자 없음
    assert logo.white in ("official", "box")                           # 초록 바탕 → 흰색판 또는 흰 상자
    assert "--wb-square:630px" in m


def test_title_size_steps():
    assert W.title_px("짧은 행사") == 64
    assert W.title_px("가" * 30) == 48
    assert W.title_px("가" * 50) == 42


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


@pytest.fixture(scope="module")
def can_render():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    from app.contracts import Settings
    from app.printing import fonts as pf
    try:
        pf.resolve(Settings())
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")
    return True


def test_render_real(can_render, tmp_path):
    ev = make_event(title="가상01 업무 활용 사례 공유회와 가상 인공지능 활용 실습 워크숍 — 아주 긴 이름 시험")
    res = W.render_full(ev, tmp_path)
    assert _png_size(res.png) == (1200, 630)
    assert res.jpg[:2] == b"\xff\xd8" and len(res.jpg) <= W.JPEG_TARGET
    assert res.measure["inside"] is True                               # 글자·로고가 가운데 1:1 안쪽
    assert not res.measure["titleOverflow"] and not res.measure["whenOverflow"]
    assert res.measure["blocked"] == 0                                 # 앱 자원 밖 요청 없음
    png, jpg = W.render(ev, tmp_path)
    assert _png_size(png) == (1200, 630) and jpg[:2] == b"\xff\xd8"
