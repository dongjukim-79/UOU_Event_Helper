"""참고 자료 → 2단계 문서 생성 연결(docs/event-import-design.md 4-2·6-1 backend 11). 대본 공급자, 지어낸 행사.

- references가 있는 행사: plan 초안·재작성 요청 user 끝에 참고 블록이 있고, 검토 요청에는 없다. 12,000자에서 자른다.
- references가 없으면 요청 user가 참고 블록 없이 그대로다(with_references가 같은 객체를 돌려준다 — 골든 시험 보호).
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.importer import references
from app.pipeline import generate as gen

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import NOT_APPROVED, SHARING

HEAD = "## 참고 자료"


def _user(req) -> str:
    return req.messages[-1].content


async def _folder(env, eid):
    r = await env.client.get(f"/api/events/{eid}")
    return env.root / r.json()["folder"]


async def test_plan_draft_and_rewrite_get_references_review_does_not(env):
    eid = await env.create_event(SHARING)
    folder = await _folder(env, eid)
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    references.save(folder, [("지난 계획서.hwpx", "〔표:예산〕 지난 계획서 문장 구성 " + "가" * 9000, "plan", "import"),
                             ("지난 예산안.xlsx", "예산 " + "나" * 9000, "budget", "import"),
                             ("지난 공문.hwp", "공문 글", "coop_letter", "import")], now=now)
    env.script[("plan", "review")] = NOT_APPROVED
    await env.run(eid, "plan")
    draft = env.calls("plan", "draft")[0][2]
    rewrite = env.calls("plan", "rewrite")[0][2]
    review = env.calls("plan", "review")[0][2]
    for req in (draft, rewrite):
        u = _user(req)
        assert HEAD in u and "〔참고 자료: 지난 계획서.hwpx〕" in u and "〔참고 자료 끝〕" in u
        assert "[표:예산] 지난 계획서" in u                                # 표식 괄호는 바꿔 넣는다
        assert "지난 공문.hwp" not in u                                     # 계획서는 계획·예산 종류만
        block = u[u.index(HEAD):]
        assert len(block) < references.PROMPT_TOTAL + 1000
        assert "가" * references.PROMPT_EACH not in block or block.count("가") <= references.PROMPT_EACH
    assert HEAD not in _user(review) and "지난 계획서" not in _user(review)


async def test_no_references_means_unchanged_request(env, monkeypatch):
    eid = await env.create_event(SHARING)
    seen = []
    real = gen.with_references

    def spy(prep, p):
        out = real(prep, p)
        seen.append(out is p)
        return out
    monkeypatch.setattr(gen, "with_references", spy)
    await env.run(eid, "plan")
    assert seen and all(seen)
    assert HEAD not in _user(env.calls("plan", "draft")[0][2])


async def test_budget_table_never_gets_references(env):
    eid = await env.create_event(SHARING)
    folder = await _folder(env, eid)
    references.save(folder, [("예산.xlsx", "예산", "budget", "import")],
                    now=datetime(2026, 11, 2, tzinfo=timezone.utc))
    assert references.for_prompt(folder, "budget_table") == []
    await env.run(eid, "budget_table")
    assert env.calls("budget_table") == []
