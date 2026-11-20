"""2단계 통합 연결 시험 — 단위별로 만든 기능이 실제 경로(API·생성·저장 검사)에 이어졌는지 본다.

- 내빈 역할·'님' 검사(app.checks.guests)가 생성 대조 결과와 사용자 저장 검사에 붙는다.
- DocView.venue_deadline_notice가 장소 확보 화면에 실린다(설정·묶음 규칙 훅 stale.VENUE_DEADLINE).
- 내보내기 판 번호가 코드 생성본(kind 'code')도 센다.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import date

from app.docs import stale as doc_stale
from app.docs import store as ds
from app.pipeline.export import version_no

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING

def _honorific(findings: list[dict]) -> list[dict]:
    return [f for f in findings if "'님'이 빠졌" in f["message"]]


async def test_scenario_guest_checks_reach_generation_and_save(env):  # noqa: F811
    eid = await env.create_event(SHARING)
    await env.run(eid, "scenario")
    doc = await env.doc(eid, "scenario")
    assert not _honorific(doc["findings"])                      # 가짜 응답은 '님께서'로 쓴다
    assert "님께서 인사말씀" in doc["markdown"]

    # 사용자가 '님'을 지우고 저장하면 저장 검사(default_checker)가 경계 주석 원고에서 잡는다
    bad = doc["markdown"].replace("<!-- /block -->님께서 인사말씀", "<!-- /block -->께서 인사말씀")
    assert bad != doc["markdown"]
    r = await env.client.put(f"/api/events/{eid}/docs/scenario",
                             json={"markdown": bad, "base_sha256": doc["sha256"]})
    assert r.status_code == 200, r.text
    found = _honorific(r.json()["findings"])
    assert len(found) == 1 and found[0]["level"] == "주의"
    line = bad.split("\n")[found[0]["line"] - 1]
    assert "인사말씀" in line
    assert "하나둘" not in found[0]["message"] and "하나둘" not in (found[0].get("excerpt") or "")

    # 인사말씀 행을 통째로 지우면 역할 행 없음 주의
    no_row = "\n".join(x for x in bad.split("\n") if "인사말씀을 해 주시겠습니다" not in x)
    r = await env.client.put(f"/api/events/{eid}/docs/scenario",
                             json={"markdown": no_row, "base_sha256": r.json()["sha256"]})
    assert any("역할은 '인사말씀'" in f["message"] for f in r.json()["findings"])


async def test_venue_deadline_notice_near_deadline(env):  # noqa: F811
    """기한 당일로 오늘을 옮기면 장소 확보 화면에 주의가 뜨고, 다른 문서에는 뜨지 않는다."""
    eid = await env.create_event(SHARING)
    seen: list[date] = []
    real = doc_stale.VENUE_DEADLINE

    def spy(event, folder):
        d = real(event, folder)
        seen.append(d)
        return d

    doc_stale.VENUE_DEADLINE = spy
    try:
        assert (await env.doc(eid, "venue"))["venue_deadline_notice"] is None   # 11-02 기준 기한이 멀다
        assert seen and seen[0] < SHARING_START
        env.app.state.today = lambda: seen[0]
        doc = await env.doc(eid, "venue")
        n = doc["venue_deadline_notice"]
        assert n and n["kind"] == "장소 기한" and n["level"] == "주의" and "오늘" in n["message"]
        assert (await env.doc(eid, "plan"))["venue_deadline_notice"] is None
    finally:
        doc_stale.VENUE_DEADLINE = real


SHARING_START = date(2026, 12, 4)


def test_version_no_counts_code_generations():
    def rec(i: int, kind: str):
        return {"id": f"g_{i}", "created_at": f"2026-11-0{i}T10:00:00+09:00", "kind": kind,
                "file": f"generations/g_{i}.md", "sha256": "0" * 64}

    meta = ds.DocMeta.model_validate({"module_id": "budget_table", "created_at": "2026-11-01T10:00:00+09:00",
                                      "files": [], "field_hashes": {}, "generations": [rec(1, "code"), rec(2, "code"),
                                                                   rec(3, "user")]})
    assert version_no(meta) == 2
    assert version_no(None) == 1
