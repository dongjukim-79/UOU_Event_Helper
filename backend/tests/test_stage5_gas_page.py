"""5단계 참석자 화면(Page.html) 브라우저 시험 — Playwright 모바일 에뮬레이션(hasTouch)·로컬 이중 iframe 껍데기.

docs/stage5-design.md 9장 '참석자 화면', 3-2 서명 칸·현장 모드, 4-5 busy 재시도, 2-8 동의 상자 기본 해제.
시제품 _local/research/stage5/local-probe/probe_browser.py를 시험으로 옮겼다. 사이트 격리를 끈다(에뮬레이션에서
교차 출처 iframe DPR·탭 좌표가 틀어지는 한계, local-probe.md 2-3). 실제 구글 iframe·iOS Safari는 B-3·B-4로 확인한다.
node·브라우저가 없으면 건너뛴다. 서버는 이 시험이 띄운 node 프로세스 하나이고 끝나면 그 프로세스만 끈다.
"""
from __future__ import annotations

import base64
import json
import math
import random
import struct
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from app.attendee import gas
from app.exporter.pdf import find_browser

from tests.test_stage5_gas import NODE

SERVER_JS = Path(__file__).parent / "gas" / "server.js"
IPHONE = {"id": "iphone13", "w": 390, "h": 844, "dpr": 3,
          "ua": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"}
SMALL = {"id": "small_dpr2", "w": 320, "h": 568, "dpr": 2,
         "ua": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"}
GALAXY = {"id": "galaxy_s", "w": 360, "h": 780, "dpr": 3,
          "ua": "Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36"}


@pytest.fixture(scope="module")
def shell():
    if NODE is None:
        pytest.skip("node 없음")
    info = find_browser()
    if not info.ok:
        pytest.skip(f"브라우저 없음: {info.detail}")
    proc = subprocess.Popen([NODE, str(SERVER_JS), "0"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        if not line:
            pytest.skip("껍데기 서버가 뜨지 않음: " + (proc.stderr.read() or "")[-500:])
        cfg = json.loads(line)
        cfg["base"] = f"http://127.0.0.1:{cfg['port']}"
        cfg["browser"] = info
        yield cfg
    finally:
        proc.terminate()                                   # 이 시험이 띄운 프로세스(PID)만 끈다
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def browser(shell):
    from playwright.sync_api import sync_playwright

    info = shell["browser"]
    with sync_playwright() as p:
        kw = {} if info.how == "playwright-chromium" else {"channel": info.how}
        b = p.chromium.launch(args=["--disable-features=IsolateOrigins,site-per-process", "--disable-site-isolation-trials"], **kw)
        yield b
        b.close()


def _get(shell, path: str) -> dict:
    with urllib.request.urlopen(shell["base"] + path, timeout=10) as r:   # noqa: S310 - 127.0.0.1 시험 서버
        return json.loads(r.read().decode("utf-8"))


def _url(shell, p: str, e: str | None = None, tok: str | None = None, extra: str = "") -> str:
    e = e or shell["e"]
    t = tok or shell["tok"][p]
    return f"http://localhost:{shell['port']}/exec?e={e}&p={p}&t={t}{extra}"


def _ctx(browser, dev, external: list[str]):
    ctx = browser.new_context(viewport={"width": dev["w"], "height": dev["h"]}, device_scale_factor=dev["dpr"],
                              is_mobile=True, has_touch=True, user_agent=dev["ua"], locale="ko-KR")

    def watch(req):
        host = req.url.split("/")[2] if "://" in req.url else ""
        if host.split(":")[0] not in ("localhost", "127.0.0.1"):
            external.append(req.url)
    ctx.on("request", watch)
    return ctx


def _user_frame(page):
    for _ in range(200):
        for f in page.frames:
            if "/user" in f.url:
                try:
                    if f.evaluate("!!window.__ready"):
                        return f
                except Exception:   # noqa: BLE001 - 아직 불러오는 중
                    pass
        time.sleep(0.05)
    raise AssertionError("참석자 화면이 뜨지 않음")


def _wait(frame, expr: str, timeout: float = 10.0):
    end = time.time() + timeout
    while time.time() < end:
        v = frame.evaluate(expr)
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("기다린 조건이 오지 않음: " + expr)


def _hangul_like(rng: random.Random, n: int):
    strokes = []
    for i in range(n):
        cx = 0.15 + 0.7 * (i / max(1, n - 1)) + rng.uniform(-0.04, 0.04)
        cy = 0.5 + rng.uniform(-0.15, 0.15)
        ang, length, k = rng.uniform(0, math.pi), rng.uniform(0.06, 0.18), rng.randint(10, 20)
        pts = [[cx + math.cos(ang) * length * (j / (k - 1) - 0.5), cy + math.sin(ang) * length * (j / (k - 1) - 0.5) * 2.2] for j in range(k)]
        strokes.append([[min(0.98, max(0.02, x)), min(0.98, max(0.02, y))] for x, y in pts])
    return strokes


def _touch(cdp, box, strokes):
    for s in strokes:
        pts = [(box["x"] + x * box["width"], box["y"] + y * box["height"]) for x, y in s]
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": pts[0][0], "y": pts[0][1], "id": 1}]})
        for x, y in pts[1:]:
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y, "id": 1}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def _png_size(data_url: str) -> tuple[int, int]:
    raw = base64.b64decode(data_url.split(",", 1)[1])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[12:16] == b"IHDR"
    return struct.unpack(">II", raw[16:24])


def _scroll(frame) -> int:
    return frame.evaluate("Math.round(document.scrollingElement.scrollTop)")


@pytest.mark.parametrize("dev", [IPHONE, GALAXY, SMALL], ids=lambda d: d["id"])
def test_sign_touch_drawing_rotation_and_submit(shell, browser, dev):
    external: list[str] = []
    ctx = _ctx(browser, dev, external)
    page = ctx.new_page()
    page.goto(_url(shell, "s"))
    f = _user_frame(page)
    f.fill("#name", "가상" + str(40 + len(dev["id"])))
    f.fill("#affiliation", "가상기관")
    f.locator("#pad").scroll_into_view_if_needed()
    box = f.locator("#pad").bounding_box()
    cdp = ctx.new_cdp_session(page)
    strokes = _hangul_like(random.Random(7), 8) + [[[0.9, 0.1 + 0.8 * j / 29] for j in range(30)]]   # 세로로 긴 획 하나
    sy0 = _scroll(f)
    _touch(cdp, box, strokes)
    info = f.evaluate("__pad.info()")
    assert info["strokes"] == len(strokes)
    assert info["points"] == sum(len(s) for s in strokes), "보낸 터치 점을 모두 기록"
    assert _scroll(f) - sy0 == 0, "그리는 동안 페이지가 스크롤되지 않음(touch-action:none)"
    assert f.evaluate("window.__pointerTypes.touch") == len(strokes)
    # 가로로 돌렸다가 돌아와도 획 유지
    page.set_viewport_size({"width": dev["h"], "height": dev["w"]})
    time.sleep(0.3)
    assert f.evaluate("__pad.info().strokes") == len(strokes)
    page.set_viewport_size({"width": dev["w"], "height": dev["h"]})
    time.sleep(0.3)
    assert f.evaluate("__pad.info().points") == sum(len(s) for s in strokes)
    f.check("#c_abroad")
    f.check("#c_age14")
    _get(shell, "/t/clock?add=4000")
    f.locator("#submitBtn").click()
    _wait(f, "window.__done === true")
    rid6 = f.inner_text(".rid")
    assert len(rid6) == 6
    png = f.evaluate("window.__lastPng")
    w, h = _png_size(png)
    assert gas.SIG_PAD_MIN_W <= w <= gas.SIG_EXPORT_W and gas.SIG_PAD_MIN_H <= h <= gas.SIG_EXPORT_H
    assert len(png) <= gas.SIG_MAX_CHARS
    rows = _get(shell, "/t/rows")["s_"]
    mine = [r for r in rows if r["rid"].startswith(rid6)]
    assert len(mine) == 1 and mine[0]["sig_png"] == png and mine[0]["access"] == "shared"
    assert external == [], "외부 요청 0건(CDN·글꼴·이미지 없음)"
    ctx.close()


def test_sign_without_touch_action_none_is_worse(shell, browser):
    """대조: touch-action을 auto로 바꾸면 세로 획이 끊기거나 페이지가 밀린다(3-2 실측의 재현)."""
    ctx = _ctx(browser, SMALL, [])
    page = ctx.new_page()
    page.goto(_url(shell, "s"))
    f = _user_frame(page)
    f.evaluate("document.getElementById('pad').style.touchAction='auto'")
    f.locator("#pad").scroll_into_view_if_needed()
    f.evaluate("window.scrollBy(0, 40)")
    box = f.locator("#pad").bounding_box()
    sy0 = _scroll(f)
    cdp = ctx.new_cdp_session(page)
    stroke = [[0.5, 0.9 - 0.8 * j / 29] for j in range(30)]
    _touch(cdp, box, [stroke])
    time.sleep(0.4)
    pts = f.evaluate("__pad.info().points")
    assert pts < len(stroke) or _scroll(f) != sy0
    ctx.close()


def test_tiny_signature_is_padded_and_accepted(shell, browser):
    """한 획 가로선·점처럼 작은 서명은 120×60까지 여백으로 넓혀 보내고 서버가 받는다(3-2)."""
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    page.goto(_url(shell, "s"))
    f = _user_frame(page)
    f.fill("#name", "가상51")
    f.fill("#affiliation", "가상기관")
    f.evaluate("__pad.setStrokes([[[0.4,0.5],[0.45,0.5]]])")
    w, h = _png_size(f.evaluate("__pad.exportPng()"))
    assert (w, h) == (gas.SIG_PAD_MIN_W, gas.SIG_PAD_MIN_H)
    f.check("#c_abroad")
    f.check("#c_age14")
    _get(shell, "/t/clock?add=4000")
    f.locator("#submitBtn").click()
    _wait(f, "window.__done === true")
    assert f.evaluate("window.__results[window.__results.length-1].code") == "ok"
    ctx.close()


def test_apply_consent_defaults_and_messages(shell, browser):
    external: list[str] = []
    ctx = _ctx(browser, IPHONE, external)
    page = ctx.new_page()
    page.goto(_url(shell, "a"))
    f = _user_frame(page)
    boxes = f.evaluate("Array.from(document.querySelectorAll('input[type=checkbox]')).map(x => [x.id, x.checked])")
    assert boxes and not any(ch for _, ch in boxes), "동의 상자는 모두 비운 채 시작(2-8)"
    assert "울산대학교 가상학과" in f.inner_text(".banner") and "공문" in f.inner_text(".banner")
    assert f.evaluate("document.getElementById('car_plate').disabled") is True
    f.fill("#name", "가상61")
    f.fill("#affiliation", "가상기관")
    f.fill("#phone", "010-0000-0061")
    f.locator("#submitBtn").tap()
    assert "필수 동의" in f.inner_text("#msg")
    f.locator("#c_collect").tap()
    f.locator("#c_abroad").tap()
    f.locator("#c_age14").tap()
    # 연락 미동의여도 적은 전화는 본인 확인 키에만 쓴다(웹 앱이 저장하지 않음) — 막지 않고 칸 설명으로 알린다
    assert "본인 확인에만" in f.inner_text("main")
    f.locator("#c_contact").tap()
    f.locator("#c_parking").tap()
    assert f.evaluate("document.getElementById('car_plate').disabled") is False
    f.fill("#car_plate", "12가3456")
    f.locator("#sub0").tap()
    _get(shell, "/t/clock?add=4000")
    f.locator("#submitBtn").tap()
    _wait(f, "window.__done === true")
    assert "신청되었습니다" in f.inner_text("main")
    row = [r for r in _get(shell, "/t/rows")["a_"] if r["name"] == "가상61"][0]
    assert (row["phone"], row["car_plate"], row["sub_events"], row["consent_contact"]) == ("010-0000-0061", "12가3456", '["오찬"]', "1")
    assert external == []
    ctx.close()


def test_apply_waitlist_message_and_cancel_panel(shell, browser):
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    for i, name in enumerate(["가상71", "가상72"]):
        page.goto(_url(shell, "a", e=shell["ew"], tok=shell["tokw"]["a"]))
        f = _user_frame(page)
        f.fill("#name", name)
        f.fill("#affiliation", "가상기관")
        for cb in ("#c_collect", "#c_abroad", "#c_age14"):
            f.check(cb)
        _get(shell, "/t/clock?add=4000")
        f.locator("#submitBtn").click()
        _wait(f, "window.__done === true")
    assert "대기 1번으로 접수되었습니다" in f.inner_text("main")
    assert "아직 참가가 확정되지 않았습니다" in f.inner_text("main")
    # 신청 취소 칸
    page.goto(_url(shell, "a", e=shell["ew"], tok=shell["tokw"]["a"]))
    f = _user_frame(page)
    f.locator("#cancelBox summary").click()
    f.fill("#x_name", "가상71")
    f.fill("#x_email", "kasang71@example.com")
    for cb in ("#x_abroad", "#x_age14", "#x_confirm"):
        f.check(cb)
    _get(shell, "/t/clock?add=4000")
    f.locator("#cancelBtn").click()
    _wait(f, "window.__done === true")
    assert "취소 요청이 접수되었습니다" in f.inner_text("main")
    rows = _get(shell, "/t/rows?e=" + shell["ew"])["a_"]
    assert rows[-1]["cancel"] == "1" and rows[-1]["email"] == ""
    ctx.close()


def test_kiosk_three_people_in_a_row(shell, browser):
    """현장 모드: 연속 3명 제출 → 3행(성공마다 새 sid·새 렌더 서명), 자동 완성 끔."""
    ctx = _ctx(browser, GALAXY, [])
    page = ctx.new_page()
    page.goto(_url(shell, "k"))
    f = _user_frame(page)
    before = len(_get(shell, "/t/rows")["s_"])
    sids = []
    for i in range(3):
        assert f.evaluate("document.getElementById('name').getAttribute('autocomplete')") == "off"
        f.fill("#name", f"가상8{i}")
        f.fill("#affiliation", "가상기관")
        f.evaluate("__pad.setStrokes([[[0.2,0.3],[0.5,0.7],[0.8,0.4]]])")
        f.check("#c_abroad")
        f.check("#c_age14")
        _get(shell, "/t/clock?add=4000")
        f.locator("#submitBtn").click()
        _wait(f, "window.__done === true")
        sids.append(f.evaluate("window.__sends[window.__sends.length-1]"))
        f.locator("#nextBtn").click()
        _wait(f, "!!document.getElementById('signForm') && document.getElementById('name').value === ''")
    rows = _get(shell, "/t/rows")["s_"][before:]
    assert [r["name"] for r in rows] == ["가상80", "가상81", "가상82"]
    assert all(r["access"] == "kiosk" for r in rows)
    assert len(set(sids)) == 3
    ctx.close()


def test_kiosk_idle_confirm_then_reset(shell, browser):
    """입력 중 kiosk_idle_sec(120초) 손대지 않으면 확인 대화 → 15초 뒤 초기화(질문 12)."""
    ctx = _ctx(browser, GALAXY, [])
    page = ctx.new_page()
    page.clock.install()
    page.goto(_url(shell, "k"))
    f = _user_frame(page)
    f.fill("#name", "가상90")
    page.clock.run_for(60_000)
    assert f.evaluate("document.getElementById('modal').hidden") is True, "120초 전에는 대화 없음"
    page.clock.run_for(62_000)
    assert f.evaluate("document.getElementById('modal').hidden") is False
    assert "계속 쓰시겠습니까" in f.inner_text("#modalText")
    f.locator("#modalKeep").click()
    assert f.evaluate("document.getElementById('modal').hidden") is True
    assert f.input_value("#name") == "가상90", "[계속 쓰기]면 그대로"
    page.clock.run_for(122_000)
    assert f.evaluate("document.getElementById('modal').hidden") is False
    page.clock.run_for(16_000)
    assert f.input_value("#name") == "", "대화에 답이 없으면 초기화"
    assert f.evaluate("document.getElementById('modal').hidden") is True
    ctx.close()


def test_busy_retry_uses_same_sid(shell, browser):
    """busy를 받으면 2~5초 뒤 같은 sid로 한 번 다시 보내고 한 행만 쓴다(4-5)."""
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    page.goto(_url(shell, "v"))
    f = _user_frame(page)
    f.locator("label[for=ans_s1_4]").tap()
    f.locator("label[for=ans_s2_5]").tap()
    before = len(_get(shell, "/t/rows")["v_"])
    _get(shell, "/t/lockfail?n=1")
    _get(shell, "/t/clock?add=4000")
    f.locator("#submitBtn").tap()
    _wait(f, "window.__done === true", timeout=12)
    sends = f.evaluate("window.__sends")
    assert len(sends) == 2 and sends[0] == sends[1]
    assert [r["code"] for r in f.evaluate("window.__results")] == ["busy", "ok"]
    assert len(_get(shell, "/t/rows")["v_"]) == before + 1
    ctx.close()


def test_survey_low_reason_and_submit(shell, browser):
    ctx = _ctx(browser, SMALL, [])
    page = ctx.new_page()
    page.goto(_url(shell, "v"))
    f = _user_frame(page)
    assert "익명 조사" in f.inner_text("main")
    assert f.evaluate("document.getElementById('why_s1').closest('div').hidden") is True
    f.locator("label[for=ans_s1_2]").tap()
    assert f.evaluate("document.getElementById('why_s1').closest('div').hidden") is False
    f.fill("#why_s1", "가상 이유")
    f.locator("label[for=ans_s2_3]").tap()
    f.locator("#grp1").check()
    f.fill("#ans_t1", "가상 의견")
    _get(shell, "/t/clock?add=4000")
    f.locator("#submitBtn").tap()
    _wait(f, "window.__done === true")
    row = _get(shell, "/t/rows")["v_"][-1]
    assert json.loads(row["answers"]) == {"s1": 2, "why_s1": "가상 이유", "s2": 3, "t1": "가상 의견"}
    assert row["group"] == "교직원"
    ctx.close()


def test_personal_link_page(shell, browser):
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    L = _get(shell, "/t/link?r=a_0123456789ab")
    q = "&".join(f"{k}={v}" for k, v in L.items())
    page.goto(f"http://localhost:{shell['port']}/exec?{q}")
    f = _user_frame(page)
    assert "받으신 분 본인만" in f.inner_text("main")
    assert "(선택)" in f.inner_text("label[for=affiliation]")
    ctx.close()


def test_bad_token_shows_generic_page(shell, browser):
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    page.goto(f"http://localhost:{shell['port']}/exec?e={shell['e']}&p=s")
    time.sleep(0.4)
    fr = [x for x in page.frames if "/user" in x.url][0]
    text = fr.inner_text("body")
    assert "링크가 올바르지 않습니다" in text and "가상 연구성과" not in text
    ctx.close()


# ---- 행사 소개(p=i, docs/event-page-design.md 2장·5장·11장 '화면') -----------------------------------------------------

@pytest.mark.parametrize("dev", [GALAXY, IPHONE], ids=lambda d: d["id"])
def test_info_page_sections_links_and_no_overflow(shell, browser, dev):
    """웹 앱판 소개 화면: 2-1 구간 순서, 신청 단추(같은 웹 앱 _top)·바깥 링크(새 창 noopener), 360px 폭 가로 넘침 없음."""
    external: list[str] = []
    ctx = _ctx(browser, dev, external)
    page = ctx.new_page()
    page.goto(f"http://localhost:{shell['port']}/exec?e={shell['ei']}&p=i&t={shell['toki']['i']}")
    f = _user_frame(page)
    text = f.inner_text("main")
    order = ["안내 페이지입니다", "가상 연구성과 공유회", "알림", "행사 정보", "행사 소개", "일정", "발표", "찾아오는 길", "지금 신청하세요", "문의",
             "이 페이지는 행사도우미로 만들었습니다"]
    pos, at = [], 0
    for s in order:                                        # 앞 구간 뒤에서 다음 구간을 찾는다(확인 띠에도 행사명이 있음)
        at = text.find(s, at)
        pos.append(at)
        assert at >= 0, (s, pos)
    assert "시험 중" not in text
    st = f.evaluate("window.__infoState")
    assert st["view"] == "full" and st["badge"]["text"].startswith("모집 중 · D-") and st["cta"]["enabled"] is True
    hero = f.evaluate("(() => { const a = document.getElementById('info-cta-hero'); return [a.hidden, a.getAttribute('href'), a.getAttribute('target'), a.textContent]; })()")
    assert hero[0] is False and "p=a" in hero[1] and hero[2] == "_top" and hero[3] == "신청하기"
    outs = f.evaluate("[...document.querySelectorAll('a.ip-link')].map(a => [a.getAttribute('href'), a.target, a.rel])")
    assert outs and all(h.startswith("https://") and t == "_blank" and r == "noopener noreferrer" for h, t, r in outs), outs
    ics = f.evaluate("document.querySelector('#info-cal a[download]').getAttribute('href')")
    assert ics.startswith("data:text/calendar;charset=utf-8,") and "BEGIN%3AVEVENT" in ics
    assert "LOCATION%3A" in ics and "DESCRIPTION%3A" in ics, "웹 앱판 .ics에 장소+주소·문의처"
    assert f.evaluate("document.querySelector('#info-cal a[download]').getAttribute('download')") == "가상 연구성과 공유회.ics"
    small = f.evaluate("[...document.querySelectorAll('.ip-cal a, a.ip-link')].map(a => [a.textContent, a.getBoundingClientRect().height]).filter(x => x[1] < 44)")
    assert small == [], f"44px보다 작은 단추: {small}"
    tel = f.evaluate("[...document.querySelectorAll('a.ip-tel')].map(a => a.getAttribute('href'))")
    assert tel == ["tel:052-000-0000"], tel
    assert f.evaluate("getComputedStyle(document.querySelector('.ip-sec p')).whiteSpace") == "pre-line"
    assert f.evaluate("getComputedStyle(document.getElementById('info-cta-bar')).position") == "fixed"
    assert f.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "가로 넘침"
    hero_bg = f.evaluate("getComputedStyle(document.querySelector('.ip-hero')).backgroundColor")
    assert hero_bg == "rgb(0, 107, 60)", "첫 화면 초록 바탕(#006B3C)"
    assert f.evaluate("document.querySelectorAll('.ip-new').length") == 1, "오늘 알림은 '새'"
    assert external == [], external
    ctx.close()


def test_info_page_closed_shows_notice_only(shell, browser):
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    page.goto(f"http://localhost:{shell['port']}/exec?e={shell['ec']}&p=i&t={shell['toki']['c']}")
    f = _user_frame(page)
    text = f.inner_text("main")
    # 행사가 끝나기 전에 닫았으므로 '종료'가 아니라 '잠시 닫음'(연기·취소·끝난 뒤 문구는 tests/gas/test_info.js)
    assert "지금은 이 행사 안내를 잠시 닫았습니다" in text and "종료" not in text
    assert "가상 연구성과 공유회" in text and "가상학과 052-000-0000" in text
    assert "052-000-0000으로 확인하세요" in text and "(으)로" not in text
    assert "가상 공유회에 초대합니다" not in text and "14:10" not in text and f.evaluate("document.getElementById('info-full')") is None
    ctx.close()


def test_apply_button_uses_school_green(shell, browser):
    """강조색 변경(5-2): 신청 화면 제출 단추도 학교 초록."""
    ctx = _ctx(browser, IPHONE, [])
    page = ctx.new_page()
    page.goto(_url(shell, "a"))
    f = _user_frame(page)
    assert f.evaluate("getComputedStyle(document.getElementById('submitBtn')).backgroundColor") == "rgb(0, 107, 60)"
    ctx.close()
