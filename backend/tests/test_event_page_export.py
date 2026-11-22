"""행사 소개 페이지 HTML 내보내기·미리보기·주소 확인·.ics(docs/event-page-design.md 5-5·7장, 부록 A-3·A-4) 시험.

- Page.html 조각 자르기: 표식을 가진 작은 가짜 Page.html 글로 본다(표식 없음·깨짐은 PageFragmentMissing).
  실제 Page.html에 조각이 들어 있으면 그것도 잘라 본다.
- 정적 마크업: 2-1 구간·부록 A-3 id, 이스케이프, https 링크만, <head>(og·description·robots·ueh-event·og:image),
  부트스트랩 JSON의 `</script>` 이스케이프, 안내만 화면 기본 숨김, 정원 고정 문구(7-4), JS 없이 본문·신청 링크.
- 내보내기: event_page.build_info(갈래 B)를 가짜로 바꿔 폴더·zip·meta·표식, 소개 page_id·토큰·관리 열쇠 없음,
  모집 주소는 public_link 값 하나만, 관문 오류, 배너 실패 시 경고.
- 주소 확인: httpx.MockTransport(실제 접속 없음). 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import types
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

import app.attendee as attendee_pkg
from app.attendee import event_page_export as X
from app.attendee import pages, tokens
from app.contracts import EventPageInputs, EventPageMeta, PrevToken
from app.events.schema import Event

KST = timezone(timedelta(hours=9))
EXEC = "https://script.google.com/macros/s/AKfycbx" + "B" * 65 + "/exec"
RECRUIT_ID = "precruit01"
RECRUIT_TOKEN = "R" * 22
INFO_ID = "pinfo00001"
INFO_TOKEN = "I" * 21 + "x"
ADMIN_KEY = "K" * 43

FAKE_PAGE = """<!-- uou-event-helper page_version: 3 -->
<style>
/* root:start */
:root{--acc:#006B3C}
/* root:end */
body{margin:0}
/* info-css:start */
.ip-hero{background:var(--acc)}
/* info-css:end */
</style>
<script>
function other(){}
// info-js:start
function infoState(I, nowMs){ return {view:'full', when_override:null}; }
function applyInfoState(doc, I, nowMs){ window.__seen = [I, nowMs]; return infoState(I, nowMs); }
// info-js:end
</script>"""


def make_event(**kw) -> Event:
    base = dict(id="e_virtual01", title="가상01 업무 활용 사례 공유회", kind="공유회",
                created_at=datetime(2026, 11, 1, tzinfo=KST), updated_at=datetime(2026, 11, 1, tzinfo=KST),
                starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
                venue={"name": "가상관 101호"}, organizer={"department": "가상지원팀", "co_hosts": ["가상협력단"]},
                program=[{"start": "14:00", "end": "14:10", "title": "개회"}])
    base.update(kw)
    return Event.model_validate(base)


def recruit_link() -> str:
    return tokens.public_link(EXEC, RECRUIT_ID, "apply", RECRUIT_TOKEN)


def built(**over) -> dict:
    """event_page.build_info 결과 모양(부록 A-1 I1·I2)."""
    i1 = {"v": 1, "kind_label": "공유회", "starts_at": "2026-12-10T14:00:00+09:00",
          "ends_at": "2026-12-10T17:00:00+09:00", "co_hosts": ["가상협력단"],
          "headline": "부서마다 쓰는 업무 도구를 나눕니다", "fee": "무료",
          "audience": {"text": "가상 교직원", "capacity": 80},
          "notices": [{"date": "2026-11-20", "text": "자료집을 미리 올렸습니다"}],
          "directions": {"address": "가상시 가상로 1", "map_url": "https://map.example.com/v1", "parking": "가상 주차장",
                         "transit": "", "arrive_by": "13:50까지 도착", "bring": "", "etc": "",
                         "links": [{"name": "배치도", "url": "https://example.com/map.pdf"},
                                   {"name": "나쁜 링크", "url": "javascript:alert(1)"}]},
          "event_status": "정상", "status_note": "",
          "apply": {"mode": "webapp", "url": recruit_link(), "e": RECRUIT_ID,
                    "window": {"from": "2026-11-20T09:00:00+09:00", "to": "2026-12-05T18:00:00+09:00"},
                    "status": "open", "capacity": 80, "on_full": "close", "text": ""}}
    i2 = {"v": 1, "intro": ["첫 문단입니다.", "둘째 문단 <b>굵게</b> & 끝"],
          "program": [{"start": "14:00", "end": "14:10", "title": "개회", "section": "1부", "affiliation": "",
                       "topic": "", "owner": ""}],
          "talks": [{"topic": "가상 업무 자동화", "affiliation": "가상학과", "owner": ""}]}
    facts = {"title": "가상01 업무 활용 사례 공유회", "when": "2026. 12. 10.(목) 14:00~17:00", "venue": "가상관 101호",
             "dept": "가상지원팀", "contact": "가상지원팀 052-000-0000"}
    out = {"facts": facts, "i1": i1, "i2": i2}
    for k, v in over.items():
        part, _, key = k.partition("__")
        out[part][key] = v
    return out


FRAGS = X.page_fragments(FAKE_PAGE)


def html_of(b: dict | None = None, **kw) -> str:
    args = dict(page_css=FRAGS.css, page_js=FRAGS.js, banner_name=None, base_url="", marker="m" * 16, noindex=True)
    args.update(kw)
    return X.render_html(b or built(), **args)


# ---- Page.html 조각 ---------------------------------------------------------------------

def test_fragments_cut_from_markers():
    f = X.page_fragments(FAKE_PAGE)
    assert f.root.strip() == ":root{--acc:#006B3C}" and ".ip-hero" in f.info_css and "body{margin:0}" not in f.css
    assert "function applyInfoState" in f.js and "function other" not in f.js
    assert f.css.startswith(":root")


@pytest.mark.parametrize("broken", [
    FAKE_PAGE.replace("// info-js:start", ""),
    FAKE_PAGE.replace("/* info-css:end */", ""),
    FAKE_PAGE.replace("/* root:start */", ""),
    FAKE_PAGE.replace("applyInfoState", "applyOther"),
    "<html></html>",
])
def test_fragments_missing_raise(broken):
    with pytest.raises(X.PageFragmentMissing):
        X.page_fragments(broken)


def test_real_page_html_fragments_if_present():
    text = X.PAGE_HTML.read_text(encoding="utf-8")
    if "// info-js:start" not in text:
        pytest.skip("Page.html에 아직 소개 화면 조각이 없음(화면 갈래)")
    f = X.page_fragments()
    assert "function infoState" in f.js and "function applyInfoState" in f.js and ":root{" in f.root


# ---- 정적 마크업 --------------------------------------------------------------------------

IDS = ("info-badge", "info-banner", "info-when", "info-cal", "info-cta-hero", "info-cta-mid", "info-cta-bar",
       "info-apply-line", "info-full", "info-ended")


def test_static_markup_ids_sections_and_head():
    h = html_of(base_url="https://dept.example.ac.kr/event/", banner_name="banner-abcdef12.jpg")
    for i in IDS:
        assert h.count(f'id="{i}"') == 1, i
    for s in ("알림", "행사 정보", "행사 소개", "일정", "발표", "찾아오는 길", "문의", "지금 신청하세요"):
        assert s in h
    assert "울산대학교 가상지원팀 가상01 업무 활용 사례 공유회 안내 페이지입니다" in h        # 확인 띠(2-1 순서 0)
    assert '<meta name="robots" content="noindex">' in h
    assert '<meta name="ueh-event" content="mmmmmmmmmmmmmmmm">' in h
    assert '<meta property="og:title" content="가상01 업무 활용 사례 공유회">' in h
    assert ('<meta property="og:description" content="부서마다 쓰는 업무 도구를 나눕니다 · 2026. 12. 10.(목) 14:00~17:00 · '
            '가상관 101호">') in h
    assert '<meta property="og:type" content="website">' in h and '<meta name="description"' in h
    assert '<meta property="og:image" content="https://dept.example.ac.kr/event/banner-abcdef12.jpg">' in h
    assert 'src="banner-abcdef12.jpg"' in h
    assert re.search(r'<section[^>]*id="info-ended"|<div[^>]*id="info-ended"[^>]*hidden', h)
    assert "정원이 차면 일찍 마감될 수 있습니다" in h                                       # 7-4
    assert "2026. 11. 20.(금) 09:00 ~ 2026. 12. 5.(토) 18:00" in h                           # 신청 기간
    assert "공동주관: 가상협력단" in h and "이 페이지는 행사도우미로 만들었습니다." in h


def test_og_image_only_with_base_url_and_noindex_off():
    h = html_of(banner_name="banner-abcdef12.jpg", noindex=False)
    assert "og:image" not in h and "robots" not in h
    assert "og:image" not in html_of(base_url="http://insecure.example.com", banner_name="banner-abcdef12.jpg")


def test_escaping_and_https_only_links():
    b = built(facts__title='가상 <script>alert(1)</script> "행사"', i1__headline="<img src=x onerror=alert(1)>")
    h = html_of(b)
    body = h.split("<script>")[0]
    assert "<script>alert" not in body and "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "<img src=x" not in h and "&lt;img src=x onerror=alert(1)&gt;" in h
    assert "둘째 문단 &lt;b&gt;굵게&lt;/b&gt; &amp; 끝" in h
    assert "javascript:" not in h and "나쁜 링크" not in h                  # https 아닌 링크는 뺀다
    assert 'href="https://map.example.com/v1" target="_blank" rel="noopener noreferrer"' in h
    b2 = built()
    b2["i1"]["apply"] = {**b2["i1"]["apply"], "url": "javascript:alert(1)"}
    h2 = html_of(b2)
    assert "javascript:" not in h2 and 'id="info-cta-hero" class="ip-cta ip-off"' in h2


def test_bootstrap_json_escapes_script_close():
    b = built(i1__status_note="</script><script>alert(1)</script>")
    h = html_of(b)
    script = h[h.index("<script>", h.index("</style>")):]
    assert script.count("</script>") == 1                                    # 닫는 태그는 끝의 하나뿐
    assert "<\\/script>" in script
    m = re.search(r"var I=(\{.*?\});var now=", script, re.S)
    data = json.loads(m.group(1).replace("<\\/", "</"))
    assert data["status_note"].startswith("</script>")
    # 상태 판정에 필요한 값만(본문·소개글·일정은 싣지 않는다)
    assert set(data) == {"v", "kind_label", "starts_at", "ends_at", "event_status", "status_note", "apply",
                         "visible_until", "ended", "apply_state", "now"}
    assert data["apply_state"] is None and data["now"] is None and data["ended"] is False
    assert "applyInfoState(document,I,now)" in script and "var now=Date.now()" in script


def test_no_js_view_shows_body_and_apply_links():
    h = html_of()
    without_js = re.sub(r"<script>.*?</script>", "", h, flags=re.S)
    full = re.search(r'<div class="ip" id="info-full">', without_js)
    assert full and 'id="info-full" hidden' not in without_js
    assert "첫 문단입니다." in without_js
    link = recruit_link().replace("&", "&amp;")
    assert f'id="info-cta-hero" class="ip-cta" href="{link}" target="_top"' in without_js
    assert re.search(r'id="info-cta-mid"(?! hidden)', without_js)
    assert re.search(r'id="info-cta-bar"(?! hidden)', without_js)


def test_external_and_none_apply_modes():
    b = built()
    b["i1"]["apply"] = {"mode": "external", "url": "https://forms.example.com/f/1", "e": "", "window": {},
                        "status": "", "capacity": None, "on_full": "close", "text": ""}
    h = html_of(b)
    assert 'href="https://forms.example.com/f/1" target="_blank" rel="noopener noreferrer"' in h
    b["i1"]["apply"] = {"mode": "none", "url": "", "e": "", "window": {}, "status": "", "capacity": None,
                        "on_full": "close", "text": "부서 메일로 신청"}
    h = html_of(b)
    assert re.search(r'id="info-apply-line">', h) and "부서 메일로 신청" in h
    assert 'id="info-cta-mid" hidden' in h and 'id="info-cta-bar" hidden' in h
    assert "신청 기간" not in h


def test_window_row_for_postponed_and_canceled():
    """연기면 신청 기간 줄이 '신청: 일정이 정해지면 다시 안내합니다', 취소면 숨김(JS 없이도). id는 웹 앱판과 같은 info-window."""
    h = html_of()
    assert '<div class="ip-row" id="info-window"><div class="ip-k">신청 기간</div>' in h
    p = html_of(built(i1__event_status="연기"))
    assert '<div class="ip-row" id="info-window"><div class="ip-k">신청</div><div class="ip-v">일정이 정해지면 다시 안내합니다</div>' in p
    assert "2026. 12. 5.(토) 18:00" not in p
    c = html_of(built(i1__event_status="취소"))
    assert '<div class="ip-row" id="info-window" hidden><div class="ip-k">신청 기간</div>' in c


def test_contact_phone_and_mail_links():
    """문의처의 전화번호 모양만 tel:, 이메일은 mailto:(안내만 화면도 같음). 다른 링크 규칙(https만)은 그대로."""
    mail = "x@" + "gmail.com"
    h = html_of(built(facts__contact=f"가상지원팀 010-1111-2222 · {mail}"))
    assert ('<div class="ip-k">문의</div><div class="ip-v">가상지원팀 <a class="ip-tel" href="tel:010-1111-2222">010-1111-2222</a>'
            f' · <a class="ip-tel" href="mailto:{mail}">{mail}</a></div>') in h
    assert '<p class="ip-sub">문의: 가상지원팀 <a class="ip-tel" href="tel:010-1111-2222">' in h
    assert X.contact_parts("내선 1234") == [("내선 1234", None)]
    assert X.contact_parts("<b>052-000-0000</b>")[1] == ("052-000-0000", "tel:052-000-0000")
    assert "&lt;b&gt;" in X._contact_html("<b>052-000-0000</b>"), "글자는 이스케이프"


def test_ended_view_text_for_canceled():
    h = html_of(built(i1__event_status="취소"))
    assert "이 행사는 취소되었습니다." in h
    after = datetime(2026, 12, 11, 9, 0, tzinfo=KST)
    assert "이 행사 안내는 종료되었습니다." in html_of(now=after)


def test_ended_text_by_status_and_time():
    """닫은 안내 화면 문구: 취소·연기는 그 상태, 정상은 행사가 끝난 뒤만 '종료', 끝나기 전에 닫았으면 '잠시 닫음'."""
    before = datetime(2026, 12, 1, 9, 0, tzinfo=KST)
    after = datetime(2026, 12, 10, 17, 0, 1, tzinfo=KST)
    i = X.info_of(built())
    assert X.ended_text(i, before) == X.PAUSED_TEXT and "종료" not in X.PAUSED_TEXT
    assert X.ended_text(i, after) == X.ENDED_TEXT
    assert X.ended_text({**i, "event_status": "연기"}, after) == X.POSTPONED_TEXT and "추후 안내" in X.POSTPONED_TEXT
    assert X.ended_text({**i, "event_status": "취소"}, before) == X.CANCELED_TEXT
    assert X.ended_text({**i, "ends_at": None}, datetime(2026, 12, 10, 14, 0, 1, tzinfo=KST)) == X.ENDED_TEXT, "종료 시각 없으면 시작"
    h = html_of(built(i1__event_status="연기"), ended=True, now=before)
    assert 'id="info-ended-msg">' + X.POSTPONED_TEXT + "." in h and X.ENDED_TEXT not in h
    assert X.PAUSED_TEXT + "." in html_of(ended=True, now=before)


def test_ended_text_matches_page_js():
    """HTML 판 JS(infoEndedText)도 같은 말을 고른다 — 방문자 기기 시각으로 다시 고르므로 둘이 같아야 한다."""
    cases = []
    for es in ("정상", "연기", "취소"):
        for iso in ("2026-12-01T09:00:00+09:00", "2026-12-10T17:00:01+09:00"):
            cases.append(({"event_status": es, "ends_at": "2026-12-10T17:00:00+09:00"}, iso))
    cases.append(({"event_status": "정상", "starts_at": "2026-12-10T14:00:00+09:00"}, "2026-12-10T15:00:00+09:00"))
    js = X.page_fragments().js + "\nconsole.log(JSON.stringify(" + json.dumps([[c, t] for c, t in cases]) + \
        ".map(function(x){return infoEndedText(x[0], Date.parse(x[1]));})));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    want = [X.ended_text(c, datetime.fromisoformat(t)) + "." for c, t in cases]
    assert got == want


RO_CASES = [("가상학과 052-000-0000", "으로"), ("052-000-0001", "로"), ("052-000-0002", "로"), ("052-000-0003", "으로"),
            ("052-000-0004", "로"), ("052-000-0005", "로"), ("052-000-0006", "으로"), ("052-000-0007", "로"),
            ("052-000-0008", "로"), ("052-000-0009", "로"), ("virtual@" + "example.com", "으로"),
            ("virtual@" + "example.ac.kr", "로"), ("virtual@" + "example.net", "으로"), ("x@" + "example.co", "로"),
            ("가상학과", "로"), ("가상팀", "으로"), ("가상실", "로"), ("가상학과(052-000-0000)", "으로"),
            ("가상학과 사무실.", "로"), ("", "(으)로")]


@pytest.mark.parametrize("text, want", RO_CASES)
def test_josa_ro(text, want):
    assert X.josa_ro(text) == want


def test_josa_ro_matches_page_js_and_check_band():
    js = X.page_fragments().js + "\nconsole.log(JSON.stringify(" + json.dumps([t for t, _ in RO_CASES]) + ".map(infoRo)));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [w for _, w in RO_CASES]
    h = html_of()
    assert "(으)로" not in h


def test_preview_view_width_and_fixed_now():
    now = datetime(2026, 12, 1, 9, 0, tzinfo=KST)
    m = html_of(view="mobile", now=now, preview_note=X.PREVIEW_NOTE)
    d = html_of(view="desktop", now=now)
    assert "max-width:390px" in m and "max-width:390px" not in d
    assert f"var now={int(now.timestamp() * 1000)}" in m
    assert X.PREVIEW_NOTE in m and X.PREVIEW_NOTE not in d
    with pytest.raises(ValueError):
        html_of(view="tablet")  # type: ignore[arg-type]


@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")
def test_bootstrap_runs_with_real_fragments_in_node(tmp_path):
    """부트스트랩이 문법 오류 없이 돌고 applyInfoState에 I·now를 넘기는지(가짜 document)."""
    text = X.PAGE_HTML.read_text(encoding="utf-8")
    frags = X.page_fragments(text) if "// info-js:start" in text else FRAGS
    h = html_of(page_js=frags.js, now=datetime(2026, 12, 1, 9, 0, tzinfo=KST))
    js = h[h.rindex("<script>") + 8:h.rindex("</script>")]
    harness = ("var nodes={};function node(id){return nodes[id]||(nodes[id]={id:id,hidden:false,tagName:'DIV',"
               "attrs:{},textContent:'',setAttribute:function(k,v){this.attrs[k]=v},removeAttribute:function(k)"
               "{delete this.attrs[k]},querySelector:function(){return null}})}"
               "var document={getElementById:node,querySelectorAll:function(){return []}};var window={};\n"
               + js + "\nconsole.log(JSON.stringify({full:node('info-full').hidden,ended:node('info-ended').hidden}));")
    p = tmp_path / "boot.js"
    p.write_text(harness, encoding="utf-8")
    out = subprocess.run(["node", str(p)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    if frags is not FRAGS:   # 실제 판정 함수: 12월 1일은 행사 전·모집 중 → 전체 화면
        assert json.loads(out.stdout.strip().splitlines()[-1]) == {"full": False, "ended": True}


# ---- .ics --------------------------------------------------------------------------------

def test_ics_utc_crlf_and_folding():
    ics = X.build_ics(title="가상01 업무 활용 사례 공유회; 쉼표, 역빗금\\ " + "긴글" * 40,
                      starts_at="2026-12-10T14:00:00+09:00", ends_at=None, location="가상관 101호",
                      url="https://dept.example.ac.kr/event/", uid="m@uou-event-helper",
                      now=datetime(2026, 11, 21, 10, 0, tzinfo=KST))
    assert ics.endswith("\r\n") and "\n" not in ics.replace("\r\n", "")
    lines = ics.split("\r\n")
    assert "DTSTART:20261210T050000Z" in lines and "DTEND:20261210T050000Z" in lines      # 종료 없음 = 시작
    assert "DTSTAMP:20261121T010000Z" in lines and "LOCATION:가상관 101호" in lines
    assert all(len(x.encode("utf-8")) <= 75 for x in lines)
    unfolded = ics.replace("\r\n ", "")
    assert "SUMMARY:가상01 업무 활용 사례 공유회\\; 쉼표\\, 역빗금\\\\ " in unfolded
    assert "DESCRIPTION:행사 안내: https://dept.example.ac.kr/event/" in unfolded
    assert lines[0] == "BEGIN:VCALENDAR" and "BEGIN:VEVENT" in lines and "END:VEVENT" in lines
    no_url = X.build_ics(title="t", starts_at=datetime(2026, 12, 10, 14, tzinfo=KST),
                         ends_at=datetime(2026, 12, 10, 17, tzinfo=KST), uid="u", now=datetime(2026, 11, 21, tzinfo=KST))
    assert "DESCRIPTION" not in no_url and "DTEND:20261210T080000Z" in no_url
    # 문의처가 있으면 웹 앱판과 같이 '문의: …'가 설명 첫 줄(5-4)
    both = X.build_ics(title="t", starts_at=datetime(2026, 12, 10, 14, tzinfo=KST), ends_at=None,
                       location="가상관 101호, 가상시 가상로 1", url="https://dept.example.ac.kr/event/",
                       uid="u@x", now=datetime(2026, 11, 21, 10, tzinfo=KST), contact="가상학과 010-1111-2222")
    unf = both.replace("\r\n ", "")
    assert "LOCATION:가상관 101호\\, 가상시 가상로 1\r\n" in unf
    assert "DESCRIPTION:문의: 가상학과 010-1111-2222\\n행사 안내: https://dept.example.ac.kr/event/\r\n" in unf


# ---- 내보내기(가짜 build_info) ------------------------------------------------------------------

@pytest.fixture
def fake_ep(monkeypatch):
    state = {"built": built(), "calls": [], "locked": [], "ended": False, "apply_state": "open"}
    mod = types.ModuleType("app.attendee.event_page")

    def build_info(event, folder, inputs, settings, *, now):
        state["calls"].append((inputs, settings, now))
        return json.loads(json.dumps(state["built"]))

    def lock(event_id):
        from app.docs.store import artifact_lock
        state["locked"].append(event_id)
        return artifact_lock(event_id, "event_page")

    mod.build_info = build_info
    mod.lock = lock
    mod.ended = lambda event, inputs, *, now: inputs.status == "closed" or state["ended"]
    mod.local_apply_state = lambda event, folder, *, now: state["apply_state"]
    monkeypatch.setitem(sys.modules, "app.attendee.event_page", mod)
    monkeypatch.setattr(attendee_pkg, "event_page", mod, raising=False)
    return state


def seed_inputs(folder: Path, **kw) -> EventPageInputs:
    inp = EventPageInputs(page_id=INFO_ID, tokens={"info": INFO_TOKEN},
                          prev_tokens=[PrevToken(kind="info", token="P" * 22, until=datetime(2026, 12, 1, tzinfo=KST))],
                          **kw)
    pages.write_inputs(folder, "event_page", inp)
    return inp


def fake_banner(event, folder):
    return b"\x89PNG-fake", b"\xff\xd8\xff" + b"jpeg-bytes" * 10


NOW = datetime(2026, 11, 21, 10, 0, tzinfo=KST)


def test_export_writes_folder_zip_meta_and_marker(tmp_path, fake_ep):
    ev = make_event()
    seed_inputs(tmp_path, export_base_url="https://dept.example.ac.kr/event")
    res = X.export(ev, tmp_path, {"s": 1}, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    d = tmp_path / "outputs" / "event_page" / "export" / "행사소개_2026-12-10"
    assert res.dir == d and res.zip == d.parent / "행사소개_2026-12-10.zip"
    banner = res.banner
    assert re.fullmatch(r"banner-[0-9a-f]{8}\.jpg", banner)
    assert sorted(p.name for p in d.iterdir()) == sorted(["index.html", banner, "event.ics", "README.txt"])
    assert (d / banner).read_bytes().startswith(b"\xff\xd8")
    with zipfile.ZipFile(res.zip) as z:
        assert sorted(z.namelist()) == sorted(f"행사소개_2026-12-10/{n}" for n in res.files)
    # 표식은 무작위로 만들어 입력에 적는다
    saved = pages.read_inputs(tmp_path, "event_page")
    assert saved.export_marker and saved.export_marker == res.marker and saved.export_marker != INFO_ID
    page = (d / "index.html").read_text(encoding="utf-8")
    assert f'<meta name="ueh-event" content="{res.marker}">' in page
    assert f'content="https://dept.example.ac.kr/event/{banner}"' in page
    readme = (d / "README.txt").read_text(encoding="utf-8")
    assert "공유 디버거" in readme and "캐시 초기화" in readme and "게시판" in readme and "본문만" in readme
    ics = (d / "event.ics").read_bytes().decode("utf-8").replace("\r\n ", "")
    assert "행사 안내: https://dept.example.ac.kr/event" in ics and "DESCRIPTION:" in ics
    meta = EventPageMeta.model_validate_json((tmp_path / "outputs/event_page/meta.json").read_text(encoding="utf-8"))
    assert meta.exported_at == NOW and meta.export_sha256 == res.sha256 and meta.export_dir == "행사소개_2026-12-10"
    assert set(meta.export_parts) == {"facts", "i1", "i2", "head"}
    assert meta.exported_when == "2026. 12. 10.(목) 14:00~17:00" and meta.exported_where == "가상관 101호"
    assert fake_ep["calls"][0][1] == {"s": 1} and fake_ep["calls"][0][2] == NOW
    # 같은 내용이면 해시가 같고, 다시 내보내면 폴더를 바꿔 넣는다(표식은 그대로)
    res2 = X.export(ev, tmp_path, {"s": 1}, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert res2.sha256 == res.sha256 and res2.marker == res.marker
    assert not any(p.name.startswith(".") for p in d.parent.iterdir())
    # 모집 창·상태가 바뀌면 HTML 판 해시가 바뀐다(9장 — HTML 판만)
    fake_ep["built"]["i1"]["apply"]["status"] = "closed"
    res3 = X.export(ev, tmp_path, {"s": 1}, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert res3.sha256 != res.sha256


def test_export_has_no_info_page_id_tokens_or_admin_key(tmp_path, fake_ep):
    seed_inputs(tmp_path)
    res = X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    blob = b"".join(p.read_bytes() for p in res.dir.iterdir()) + res.zip.read_bytes()
    text = b"".join((res.dir / n).read_bytes() for n in ("index.html", "event.ics", "README.txt")).decode("utf-8")
    for secret in (INFO_ID, INFO_TOKEN, "P" * 22, ADMIN_KEY):
        assert secret.encode() not in blob and secret not in text
    page = (res.dir / "index.html").read_text(encoding="utf-8")
    found = {html_unescape(u) for u in re.findall(r'https://script\.google\.com/[^"\s<]+', page)}
    found = {u.replace("\\/", "/") for u in found}
    assert found == {recruit_link()}                         # 모집 주소는 public_link 값 하나만
    # 소개 페이지 값이 섞이면 내보내지 않는다(이중 방어)
    fake_ep["built"]["i1"]["headline"] = f"주소 {INFO_TOKEN}"
    with pytest.raises(X.ExportError) as ei:
        X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert ei.value.code == "export_secret"


def html_unescape(s: str) -> str:
    import html
    return html.unescape(s)


def test_export_gate_blocks_on_headline_and_contact(tmp_path, fake_ep):
    seed_inputs(tmp_path, headline="12월 10일 사례 공유")
    with pytest.raises(X.ExportError) as ei:
        X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert any("한 줄 요약" in f.message for f in ei.value.findings)
    assert not (tmp_path / "outputs/event_page/export").exists()
    seed_inputs(tmp_path)
    fake_ep["built"]["facts"]["contact"] = "가상일 010-1234-5678"
    with pytest.raises(X.ExportError) as ei:
        X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert any(f.kind == "문의처" and f.level == "오류" for f in ei.value.findings)
    fake_ep["built"] = built()
    fake_ep["built"]["i2"]["intro"] = ["가상관 101호에서 만납니다."]
    with pytest.raises(X.ExportError):
        X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)


def test_export_without_banner_or_base_url_warns(tmp_path, fake_ep):
    seed_inputs(tmp_path)

    def broken(event, folder):
        raise RuntimeError("브라우저 없음")

    res = X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=broken, fragments=FRAGS)
    assert res.banner is None and any("웹 배너" in w for w in res.warnings)
    assert any("카톡 미리보기" in w for w in res.warnings)
    page = (res.dir / "index.html").read_text(encoding="utf-8")
    assert 'property="og:image"' not in page and '<img class="ip-hero-img"' not in page


def test_export_postponed_skips_ics(tmp_path, fake_ep):
    seed_inputs(tmp_path)
    fake_ep["built"]["i1"]["event_status"] = "연기"
    res = X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert "event.ics" not in res.files and 'id="info-cal"' not in (res.dir / "index.html").read_text("utf-8")


def test_render_preview_uses_same_markup(tmp_path, fake_ep):
    seed_inputs(tmp_path)
    now = datetime(2026, 12, 1, 9, 0, tzinfo=KST)
    h = X.render_preview(make_event(), tmp_path, None, view="mobile", now=now, fragments=FRAGS)
    assert X.PREVIEW_NOTE in h and f"var now={int(now.timestamp() * 1000)}" in h
    assert 'id="info-full"' in h and "max-width:390px" in h and "og:image" not in h
    assert INFO_TOKEN not in h and INFO_ID not in h
    assert not (tmp_path / "outputs/event_page/meta.json").exists()          # 미리보기는 저장하지 않는다
    d = X.render_preview(make_event(), tmp_path, None, view="desktop", now=now, fragments=FRAGS)
    assert "max-width:390px" not in d


def test_content_parts_default_visible_matches_export(tmp_path):
    b = built()
    inp = EventPageInputs()
    assert X.content_parts(b, inp) == X.content_parts(b, inp, visible=X.visible_until(make_event(), inp))
    assert X.visible_until(make_event(), inp) == datetime(2027, 1, 9, 17, 0, tzinfo=KST)


# ---- 주소 확인 --------------------------------------------------------------------------

def page_with(marker: str) -> bytes:
    return f'<html><head><meta content="{marker}" name="ueh-event"></head><body>x</body></html>'.encode()


def test_verify_marker_match_and_mismatch():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, content=page_with("abc123"))

    t = httpx.MockTransport(handler)
    assert X.verify("https://dept.example.ac.kr/e/", "abc123", transport=t) is True
    assert X.verify("https://dept.example.ac.kr/e/", "zzz", transport=t) is False
    assert X.verify_detail("https://dept.example.ac.kr/e/", "zzz", transport=t).reason == "mismatch"
    assert len(seen) == 3                                    # 부를 때마다 GET 한 번


def test_verify_rejects_http_redirect_large_and_missing():
    t_none = httpx.MockTransport(lambda r: pytest.fail("접속하면 안 됨"))
    assert X.verify_detail("http://dept.example.ac.kr/", "a", transport=t_none).reason == "not_https"
    assert X.verify_detail("https://dept.example.ac.kr/", "", transport=t_none).reason == "no_marker"

    def redirect_http(req):
        return httpx.Response(302, headers={"location": "http://evil.example.com/"})
    assert X.verify_detail("https://dept.example.ac.kr/", "a",
                           transport=httpx.MockTransport(redirect_http)).reason == "not_https"

    def redirect_ok(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new/"})
        return httpx.Response(200, content=page_with("a"))
    assert X.verify("https://dept.example.ac.kr/old", "a", transport=httpx.MockTransport(redirect_ok))

    big = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * (X.VERIFY_MAX_BYTES + 10)))
    assert X.verify_detail("https://dept.example.ac.kr/", "a", transport=big).reason == "too_large"
    nope = httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>no marker</html>"))
    assert X.verify_detail("https://dept.example.ac.kr/", "a", transport=nope).reason == "no_marker"
    gone = httpx.MockTransport(lambda r: httpx.Response(404))
    assert X.verify_detail("https://dept.example.ac.kr/", "a", transport=gone).reason == "http_404"

    def boom(req):
        raise httpx.ConnectError("down")
    assert X.verify_detail("https://dept.example.ac.kr/", "a", transport=httpx.MockTransport(boom)).reason == "network"


def test_page_marker_parsing():
    assert X.page_marker('<meta name="ueh-event" content="x1">') == "x1"
    assert X.page_marker("<META NAME='ueh-event' CONTENT='x2'>") == "x2"
    assert X.page_marker('<meta name="ueh-eventx" content="no">') is None


# ---- 검토 지적 고침(#0·#3·#5·#10) ----------------------------------------------------------------

def test_export_gate_blocks_free_text_mobile(tmp_path, fake_ep):
    """#0: 내보내기 관문도 공개 자유 글 칸(비용·찾아오는 길 등)의 휴대전화를 오류로 막는다(event_page와 같은 함수)."""
    seed_inputs(tmp_path, fee="문의 010-1234-5678", directions={"parking": "가상 주차장"})
    with pytest.raises(X.ExportError) as ei:
        X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert any(f.level == "오류" and f.message.startswith("비용 · ") for f in ei.value.findings)
    assert not (tmp_path / "outputs/event_page/export").exists()


def test_export_closed_is_ended_only_and_changes_hash(tmp_path, fake_ep):
    """#3: 닫은 페이지의 HTML 판은 안내만 화면(JS 없이도), 닫힘은 HTML 판 해시에 든다(content_parts head)."""
    inp = seed_inputs(tmp_path)
    res = X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    page = (res.dir / "index.html").read_text(encoding="utf-8")
    assert 'id="info-full"' in page and 'id="info-ended" hidden' in page and '"ended":false' in page
    pages.write_inputs(tmp_path, "event_page", pages.read_inputs(tmp_path, "event_page").model_copy(update={"status": "closed"}))
    res2 = X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    page2 = (res2.dir / "index.html").read_text(encoding="utf-8")
    assert 'id="info-full"' not in page2 and 'id="info-ended" hidden' not in page2 and 'id="info-ended"' in page2
    assert '"ended":true' in page2 and '"apply_state":null' in page2        # HTML 판은 정원을 모른다(7-4)
    assert res2.sha256 != res.sha256
    b = built()
    assert X.content_parts(b, inp)["head"] != X.content_parts(b, inp.model_copy(update={"status": "closed"}))["head"]


def test_preview_passes_local_state(tmp_path, fake_ep):
    """#10: 미리보기는 로컬 신청 상태(모집 연결이 있을 때만)와 닫힘을 부트스트랩에 넣는다."""
    seed_inputs(tmp_path)
    fake_ep["apply_state"] = "full"
    h = X.render_preview(make_event(), tmp_path, None, now=NOW, fragments=FRAGS)
    assert '"apply_state":"full"' in h and '"ended":false' in h
    fake_ep["built"]["i1"]["apply"]["mode"] = "external"
    assert '"apply_state":null' in X.render_preview(make_event(), tmp_path, None, now=NOW, fragments=FRAGS)
    fake_ep["ended"] = True
    h = X.render_preview(make_event(), tmp_path, None, now=NOW, fragments=FRAGS)
    assert '"ended":true' in h and 'id="info-full"' not in h


def test_export_writes_marker_and_meta_under_lock(tmp_path, fake_ep, monkeypatch):
    """#5: 표식·meta 쓰기는 소개 페이지 잠금 안에서 다시 읽고 쓴다(그 사이 저장한 입력·meta를 덮지 않음)."""
    from app.docs.store import is_locked
    seed_inputs(tmp_path)
    seen = []
    real_write_meta = X.write_meta

    def spy(folder, meta):
        seen.append(is_locked("e_virtual01", "event_page"))
        real_write_meta(folder, meta)

    monkeypatch.setattr(X, "write_meta", spy)
    real_read = X.read_inputs
    calls = {"n": 0}

    def read_and_race(folder):
        calls["n"] += 1
        inp = real_read(folder)
        if calls["n"] == 1:          # 처음 읽은 뒤 다른 곳이 headline을 저장했다
            pages.write_inputs(folder, "event_page", inp.model_copy(update={"fee": "1만 원"}))
        return inp

    monkeypatch.setattr(X, "read_inputs", read_and_race)
    res = X.export(make_event(), tmp_path, None, now=NOW, banner_renderer=fake_banner, fragments=FRAGS)
    assert seen == [True] and fake_ep["locked"].count("e_virtual01") == 2
    saved = pages.read_inputs(tmp_path, "event_page")
    assert saved.export_marker == res.marker and saved.fee == "1만 원"      # 다시 읽어 덮지 않았다


def test_ended_texts_match_close_dialog():
    """[닫기] 확인 창(eventPageLogic.closedNoticeLines)이 보여 주는 문구 = 참석자 화면 문구."""
    src = (Path(__file__).resolve().parents[2] / "frontend/src/pages/stage5/eventPageLogic.ts").read_text(encoding="utf-8")
    for t in (X.CANCELED_TEXT, X.POSTPONED_TEXT, X.PAUSED_TEXT, X.ENDED_TEXT):
        assert f"'{t}.'" in src, t
