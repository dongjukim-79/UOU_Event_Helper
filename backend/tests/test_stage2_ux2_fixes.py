"""2단계 문서 화면 사용자 관점 검토(2차) 반영 시험.

- AI CLI 실패를 원인별 쉬운 안내로(원문은 ' — 자세히: ' 뒤에) — 연결 시험은 원문으로 판별
- 필수 기본정보 누락 문구에 내부 칸 이름 대신 화면 이름
- '[확인 필요]' 검사 문구: 출처(AI)를 말하지 않고 할 일을 알림
- 협조 공문 회신 기한이 오늘보다 앞서면 주의(화면에 보낼 때 오늘 기준)
- 내려받기 파일 이름 '<행사명>_<문서 이름>[_<부분>].<확장자>'(한글은 RFC 5987)
표본은 모두 지어낸 값이다.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

import pytest

from app.checks import fact_dates
from app.checks.quality import confirm_message
from app.contracts import ProviderConfig
from app.llm import cli as cli_mod
from app.llm.base import ProviderError
from app.pipeline import generate as gen

from tests.test_docstore_api import client, eid, mem_keyring  # noqa: F401 — 픽스처 재사용


# ---- AI CLI 실패 안내 ----------------------------------------------------------------

@pytest.mark.parametrize("raw,cause,want", [
    ("claude CLI 실행 실패 (종료 코드 1): Not logged in · Please run /login", None, "로그인이 필요합니다"),
    ("claude CLI가 설치돼 있지 않습니다", "missing", "찾지 못했습니다"),
    ("claude CLI 응답 시간(300초)이 초과돼 중단했습니다", "timeout", "정해진 시간(300초)"),
    ("claude CLI 오류: Claude AI usage limit reached", None, "사용 한도"),
    ("claude CLI 실행 실패 (종료 코드 2): boom", None, "실행이 실패했습니다"),
])
def test_friendly_error_by_cause(raw, cause, want):
    e = cli_mod.friendly_error("cli_claude", raw, cause=cause, timeout_s=300 if cause == "timeout" else None)
    msg = str(e)
    head, _, detail = msg.partition(cli_mod.DETAIL_SEP)
    assert want in head
    assert detail == raw and cli_mod.raw_error(e) == raw
    # 쉬운 안내에는 영어 원문·종료 코드가 없다
    assert "종료 코드" not in head and "CLI" not in head


def test_login_guide_reuses_connection_test_text():
    from app.llm import guide
    head = str(cli_mod.friendly_error("cli_claude", "Not logged in")).partition(cli_mod.DETAIL_SEP)[0]
    # 같은 안내 문구를 쓰되, 진행 표시는 글자 그대로 보이므로 명령을 감싼 역따옴표는 작은따옴표로 바꾼다
    assert guide.LOGIN["cli_claude"].removeprefix("로그인:").strip().replace("`", "'") in head
    assert "`" not in head
    assert "설정 화면" in head


def test_checks_version_bumped_so_old_confirm_message_is_rechecked():
    """옛 문구('AI가 남긴 … 채웁니다')로 저장된 검사 결과가 새 문구로 다시 검사되게 판을 올렸다."""
    from app.checks import version
    assert version.CHECKS_VERSION >= "2026-11-22.1"


def test_friendly_head_does_not_look_like_login_for_other_causes():
    from app.llm import guide
    for cause, raw in (("missing", "x CLI가 설치돼 있지 않습니다"), ("timeout", "응답 시간 초과")):
        head = str(cli_mod.friendly_error("cli_claude", raw, cause=cause)).partition(cli_mod.DETAIL_SEP)[0]
        assert not guide.looks_like_login_error(head)


@pytest.mark.asyncio
async def test_generate_failure_message_is_friendly(monkeypatch):
    from app.llm.base import GenRequest, Message
    p = cli_mod.CLIProvider(ProviderConfig(id="c", kind="cli_claude", model="m"))
    monkeypatch.setattr(p, "_exe", lambda: "/bin/claude")

    async def fake_mcp(exe):
        return True

    async def fake_run(args, stdin, cwd, timeout):
        return 1, "", "Not logged in · Please run /login\n"
    monkeypatch.setattr(p, "resolve_mcp_off", fake_mcp)
    monkeypatch.setattr(p, "_run", fake_run)
    with pytest.raises(ProviderError) as ei:
        await p.generate(GenRequest(messages=[Message(role="user", content="안녕")]))
    msg = str(ei.value)
    assert msg.startswith("클로드(claude) 로그인이 필요합니다")
    assert msg.endswith("Not logged in · Please run /login")


# ---- 필수 기본정보 문구 ----------------------------------------------------------------

def test_missing_text_uses_screen_labels():
    t = gen.missing_text(["venue.name", "starts_at"])
    assert "장소" in t and "일시" in t and "venue.name" not in t and "starts_at" not in t
    assert "[기본정보 수정]" in t


# ---- '[확인 필요]' 문구 -------------------------------------------------------------

def test_confirm_message_no_ai_and_says_what_to_do():
    m = confirm_message("[확인 필요: 추진 일정]")
    assert "AI" not in m and "일정표" in m and not m.endswith("채웁니다.")
    g = confirm_message("〔확인 필요: 발표자〕")
    assert "'발표자' 내용을" in g and "지우세요" in g and "인쇄" in g
    assert "AI" not in confirm_message("[확인 필요]")


# ---- 회신 기한 -------------------------------------------------------------------

class _Ev:
    start_date = date(2026, 12, 4)


def test_due_findings_past_and_after_event():
    md = "제목\n3. 회신: 2026. 11. 20.(금)까지\n"
    inp = {"reply_due": "2026-11-20", "requests": [
        {"department": "가상팀", "request": "장비", "due": "2026-12-10"},
        {"department": "나팀", "request": "인력", "due": "2026-11-30"},
    ]}
    out = fact_dates.due_findings("coop_letter", _Ev(), inp, md, date(2026, 11, 22))
    assert [f.kind for f in out] == ["회신 기한", "회신 기한"]
    assert "이미 지났습니다" in out[0].message and out[0].line == 2
    assert "행사일" in out[1].message and "가상팀" in out[1].message
    # 날짜 점 뒤에 조사를 바로 붙이지 않는다('2026. 11. 20.이' X) — 날짜는 괄호에 넣고 조사는 앞말에
    assert out[0].message.startswith("회신 기한(2026. 11. 20.)이 이미 지났습니다(오늘 2026. 11. 22.).")
    assert out[1].message.startswith("협조 요청(가상팀) 기한(2026. 12. 10.)이 행사일(2026. 12. 4.)보다 뒤입니다.")
    assert not any(".이 " in f.message for f in out)
    assert fact_dates.due_findings("coop_letter", _Ev(), {"reply_due": "2026-11-25"}, md, date(2026, 11, 22)) == []
    assert fact_dates.due_findings("plan", _Ev(), inp, md, date(2026, 11, 22)) == []


def test_doc_view_adds_past_reply_due(client, eid):  # noqa: F811
    r = client.put(f"/api/events/{eid}/docs/coop_letter/inputs", json={"reply_due": "2026-10-30"})
    assert r.status_code == 200
    r = client.put(f"/api/events/{eid}/docs/coop_letter",
                   json={"markdown": "# 협조\n\n3. 회신: 2026. 10. 30.(금)까지\n", "base_sha256": ""})
    assert r.status_code == 200, r.text
    d = client.get(f"/api/events/{eid}/docs/coop_letter").json()
    hits = [f for f in d["findings"] if f["kind"] == "회신 기한"]
    assert len(hits) == 1 and "지났습니다" in hits[0]["message"]   # 시험 앱의 오늘 = 2026-11-02


# ---- 내려받기 이름 -----------------------------------------------------------------

def test_download_name_korean_rfc5987(client, eid, tmp_path):  # noqa: F811
    folder = next(p for p in (tmp_path / "events").iterdir() if p.is_dir())
    out = folder / "outputs/plan/exports"
    out.mkdir(parents=True)
    for n in ("plan_1.hwpx", "plan_1_내부결재_본문.txt", "plan_1_붙임1.hwpx"):
        (out / n).write_bytes(b"x")
    want = {"plan_1.hwpx": "가상 공유회_계획서(안).hwpx",
            "plan_1_내부결재_본문.txt": "가상 공유회_계획서(안)_내부결재 기안 본문.txt",
            "plan_1_붙임1.hwpx": "가상 공유회_계획서(안)_붙임1.hwpx"}
    from app.modules import registry
    label = registry.get("plan").name
    for n, w in want.items():
        w = w.replace("계획서(안)", label)
        r = client.get(f"/api/events/{eid}/docs/plan/files/{n}")
        assert r.status_code == 200
        cd = r.headers["content-disposition"]
        assert f"filename*=utf-8''{quote(w)}" in cd, cd


def test_safe_name_strips_bad_chars():
    from app.docs.api import _safe_name
    assert _safe_name('a/b:c*?"<>|d. ') == "a_b_c______d"
