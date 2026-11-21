"""행사 소개 페이지 사용자 관점 검토 반영 시험(서버 문구·연기·취소 미리보기).

- og:description·웹 배너 일시 줄: 연기면 '일정 추후 안내', 취소면 '취소된 행사'(옛 일시를 내보내지 않음)
- 내보내기 README: 화면 칸 이름('[올리기] 탭 > 올린 주소 칸')
- 소개글 검사 문구: 조사(이/가) 처리, 이름 사전 파일 경로를 보이지 않음
값은 모두 지어낸 것이다(가상NN, example.com).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.attendee import event_page as ep
from app.attendee import event_page_export as X
from app.attendee import event_page_intro as I
from app.contracts import EventPageInputs
from app.docs import store as ds
from app.events.schema import Event
from app.promo import values as pv
from app.promo import web_banner as W

KST = timezone(timedelta(hours=9))
WHEN = "2026. 12. 10.(목) 14:00~17:00"


def make_event(**kw) -> Event:
    base = dict(id="e_virtual01", title="가상01 업무 활용 사례 공유회", kind="공유회",
                created_at=datetime(2026, 11, 1, tzinfo=KST), updated_at=datetime(2026, 11, 1, tzinfo=KST),
                starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
                venue={"name": "가상관 101호"}, organizer={"department": "가상지원팀"})
    base.update(kw)
    return Event.model_validate(base)


def _built(status: str) -> dict:
    return {"facts": {"title": "가상01 공유회", "when": WHEN, "venue": "가상관 101호", "dept": "가상지원팀",
                      "contact": "가상지원팀"},
            "i1": {"v": 1, "headline": "가상 도구를 나눕니다", "event_status": status, "status_note": "",
                   "starts_at": "2026-12-10T14:00:00+09:00", "ends_at": "2026-12-10T17:00:00+09:00",
                   "apply": {"mode": "none", "url": "", "text": ""}},
            "i2": {"v": 1, "intro": [], "program": [], "talks": []}}


def _og(html: str) -> str:
    key = '<meta property="og:description" content="'
    return html.split(key, 1)[1].split('"', 1)[0]


def test_og_description_uses_status_text_for_postponed_and_canceled():
    css = js = ""
    normal = _og(X.render_html(_built("정상"), page_css=css, page_js=js))
    assert WHEN in normal
    late = _og(X.render_html(_built("연기"), page_css=css, page_js=js))
    assert "일정 추후 안내" in late and WHEN not in late and "가상관 101호" in late
    gone = _og(X.render_html(_built("취소"), page_css=css, page_js=js))
    assert "취소된 행사" in gone and WHEN not in gone


def test_readme_names_screen_field():
    text = X.readme_text(title="가상01 공유회", banner_name=None, has_ics=False, base_url="")
    assert "[올리기] 탭 > 올린 주소 칸" in text and "HTML 판 주소 칸" not in text


def test_web_banner_when_line_follows_event_status(tmp_path):
    ev = make_event()
    assert W.when_line(ev, tmp_path) == pv.datetime_text(ev)             # 소개 페이지 입력 없음 → 일시
    ep.write_inputs(tmp_path, EventPageInputs(event_status="연기"))
    assert W.when_line(ev, tmp_path) == "일정 추후 안내"
    doc, _, _ = W.build_doc(ev, tmp_path)
    assert "일정 추후 안내" in doc.content and pv.datetime_text(ev) not in doc.content
    ep.write_inputs(tmp_path, EventPageInputs(event_status="취소"))
    assert "취소된 행사" in W.build_doc(ev, tmp_path)[0].content
    assert W.when_line(ev, None) == pv.datetime_text(ev)


def test_intro_check_josa_and_no_file_path(tmp_path):
    assert I._iga("날짜") == "날짜가" and I._iga("금액") == "금액이" and I._iga("인원") == "인원이"
    assert I._iga("ABC") == "ABC이(가)"
    fs = I.check(make_event(), tmp_path, "참가비 10,000원입니다.")
    assert fs and all("이(가)" not in f.message for f in fs)
    ds.names_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    ds.names_path(tmp_path).write_text("{깨짐", encoding="utf-8")
    fs = I.check(make_event(), tmp_path, "괜찮은 글입니다.")
    warn = [f for f in fs if f.level == "주의" and f.kind == "이름"]
    assert warn and all("names.json" not in f.message and "private" not in f.message for f in warn)


def test_event_page_frontend_logic_node_tests():
    """소개 화면 순수 계산(frontend/src/pages/stage5/eventPageLogic.ts)의 node 시험을 pytest에서도 돌린다."""
    import re
    import subprocess

    from tests.test_changes_frontend import FRONT, ROOT, _node

    node = _node()
    if node is None:
        pytest.skip("node 22.6 이상이 없어 소개 화면 계산 시험을 건너뜁니다")
    proc = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--test", str(FRONT / "tests" / "eventpage.test.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert re.search(r"^# fail 0$", proc.stdout, re.M), proc.stdout[-2000:]
