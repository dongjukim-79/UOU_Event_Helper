"""작업 관리자·줄 세우기 시험(stage2-design 7-4, 8장 '작업' 행). 실제 AI 서버에는 닿지 않는다."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.contracts import Settings
from app.jobs import DEPENDENCY_FAILED, JobConflict, JobContext, JobManager
from app.jobs.health import HealthProbe, health_url, parse_waiting
from app.llm import router
from app.llm.base import GenRequest, GenResult, Message, ProviderConfig, ProviderError
from app.llm.queue import ProviderQueue, lane_key

COMPAT = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://10.0.0.5:8000/v1",
                     model="m", concurrency=2)
COMPAT_SLASH = ProviderConfig(id="dgx-precise", kind="openai_compat", base_url="http://10.0.0.5:8000/v1/",
                             model="m", concurrency=2, timeout_s=600)
ONE = ProviderConfig(id="one", kind="openai_compat", base_url="http://10.0.0.6:8000/v1",
                     model="m", concurrency=1)


async def no_probe(config):
    return None


def make_manager(**kw) -> JobManager:
    kw.setdefault("queue", ProviderQueue())
    kw.setdefault("server_probe", no_probe)
    kw.setdefault("dependency_resolver", lambda mid: {"coop_letter": ["plan"], "press": ["plan"]}.get(mid, []))
    return JobManager(**kw)


class Gate:
    """본문을 시험이 정한 때까지 붙잡아 두는 도구."""

    def __init__(self):
        self.started = asyncio.Event()
        self.go = asyncio.Event()

    def body(self, result=None, *, raise_=None):
        async def _body(ctx: JobContext):
            self.started.set()
            await self.go.wait()
            if raise_ is not None:
                raise raise_
            return result
        return _body


async def until(cond, timeout=2.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError("조건이 시간 안에 참이 되지 않음")
        await asyncio.sleep(0.005)


# ---- 줄(ProviderQueue) ------------------------------------------------------------

def test_lane_key_is_base_url_and_model():
    assert lane_key(COMPAT) == lane_key(COMPAT_SLASH)          # 끝 '/' 차이는 같은 서버
    assert lane_key(COMPAT) != lane_key(COMPAT.model_copy(update={"model": "other"}))
    cli = ProviderConfig(id="c", kind="cli_claude")
    assert lane_key(cli) == ("cli_claude", "")


async def test_queue_fifo_positions_and_handoff():
    q = ProviderQueue()
    a, b = q.take(ONE), q.take(ONE)
    c = q.take(ONE)
    assert a.granted and a.position is None
    assert (b.position, c.position) == (1, 2)
    # 늦게 온 일반 호출도 줄 뒤에 선다(빈자리가 생겨도 끼어들지 못함).
    a.release()
    assert b.granted and c.position == 1
    late = q.take(ONE)
    assert late.position == 2
    b.release()
    assert c.granted and late.position == 1
    c.release(); late.release()
    assert q.semaphore(ONE).active == 0


async def test_queue_cancel_waiter_leaves_line():
    q = ProviderQueue()
    a = q.take(ONE)
    b, c = q.take(ONE), q.take(ONE)
    t = asyncio.create_task(b.wait())
    await asyncio.sleep(0)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert b.position is None and c.position == 1
    a.release()
    assert c.granted


async def test_queue_shared_between_profiles_on_same_server():
    q = ProviderQueue()
    a, b = q.take(COMPAT), q.take(COMPAT_SLASH)
    c = q.take(COMPAT)
    assert a.granted and b.granted and c.position == 1   # 주소 끝 '/'만 다른 프로필도 같은 2자리를 나눠 씀


async def test_queue_concurrency_raise_wakes_waiters():
    q = ProviderQueue()
    a = q.take(ONE)
    b = q.take(ONE)
    lane = q.semaphore(ONE.model_copy(update={"concurrency": 2}))
    assert lane.concurrency == 2 and b.granted
    a.release(); b.release()


async def test_slot_reentrant_while_held_and_counts_llm_time():
    q = ProviderQueue()
    t = q.take(ONE)
    with q.holding(t):
        async with q.slot(ONE):          # 쥔 자리를 이어 씀 — 줄을 다시 서면 동시 수 1에서 멈춘다
            await asyncio.sleep(0.02)
        async with q.slot(ONE):
            await asyncio.sleep(0.02)
    assert t.llm_s >= 0.035
    other = q.take(ONE)
    assert other.position == 1           # 자리는 아직 t가 쥐고 있다
    t.release()
    assert other.granted
    other.release()


# ---- 작업 관리자 -----------------------------------------------------------------

async def test_state_transitions_and_result():
    m = make_manager()
    seen = []

    async def body(ctx: JobContext):
        seen.append(m.get(ctx.job_id).state)
        ctx.set_state("checking", "검사 중")
        seen.append(m.get(ctx.job_id).state)
        ctx.set_state("reviewing", "검토 중")
        ctx.set_state("rewriting", "검토 후 다시 쓰는 중 1/1")
        seen.append(m.get(ctx.job_id).step)
        ctx.set_generation("g_1")
        return {"ok": True}

    v = m.submit("ev1", "plan", body, provider=COMPAT)
    assert v.state == "queued" and v.provider_id == "dgx"
    await m.drain()
    done = m.get(v.id)
    assert seen == ["drafting", "checking", "검토 후 다시 쓰는 중 1/1"]
    assert done.state == "done" and done.generation_id == "g_1"
    assert done.started_at and done.finished_at and done.queue_position is None
    assert m.result(v.id) == {"ok": True}
    assert m.list_event("ev1") == [] and len(m.list_event("ev1", include_finished=True)) == 1


async def test_body_cannot_set_terminal_state():
    m = make_manager()

    async def body(ctx):
        ctx.set_state("done")

    v = m.submit("ev", "plan", body)
    await m.drain()
    assert m.get(v.id).state == "failed" and "ValueError" in m.get(v.id).error


async def test_failures_are_reported():
    m = make_manager()

    async def provider_fail(ctx):
        raise ProviderError("AI 서버에 연결할 수 없습니다")

    async def crash(ctx):
        raise RuntimeError("뜻밖")

    a = m.submit("ev", "plan", provider_fail, provider=COMPAT)
    b = m.submit("ev", "press", crash, depends_on=[])
    await m.drain()
    assert m.get(a.id).state == "failed" and m.get(a.id).error == "AI 서버에 연결할 수 없습니다"
    assert m.get(b.id).state == "failed" and "뜻밖" in m.get(b.id).error


async def test_queue_position_and_wait_time():
    m = make_manager()
    gates = [Gate(), Gate(), Gate()]
    views = [m.submit("ev", f"mod{i}", g.body(), provider=ONE) for i, g in enumerate(gates)]
    await gates[0].started.wait()
    assert m.get(views[0].id).state == "drafting"
    assert [m.get(v.id).queue_position for v in views[1:]] == [1, 2]
    assert m.get(views[1].id).state == "queued"
    await asyncio.sleep(0.03)
    gates[0].go.set()
    await gates[1].started.wait()
    assert m.get(views[2].id).queue_position == 1
    gates[1].go.set(); gates[2].go.set()
    await m.drain()
    t1 = m.timings(views[1].id)
    assert t1["queue_wait_s"] >= 0.025 and t1["elapsed_s"] >= t1["queue_wait_s"]
    assert m.timings(views[0].id)["queue_wait_s"] < 0.02


async def test_slot_held_across_steps_via_router(monkeypatch):
    """초안 → 검토 → 재작성 사이에 뒤 작업이 끼어들지 못한다(router.generate가 쥔 자리를 이어 씀)."""
    q = ProviderQueue()
    m = make_manager(queue=q)
    order: list[str] = []

    class Fake:
        def __init__(self, config):
            self.config = config

        async def generate(self, r: GenRequest) -> GenResult:
            await asyncio.sleep(0.02)
            order.append(r.messages[0].content)
            return GenResult(text="ok")

    monkeypatch.setattr(router, "make_provider", lambda c, s: Fake(c))
    s = Settings(providers=[ONE], default_provider="one")

    def body(name):
        async def _b(ctx: JobContext):
            for step in ("draft", "review", "rewrite"):
                ctx.set_state({"draft": "drafting", "review": "reviewing", "rewrite": "rewriting"}[step])
                await router.generate(s, None, GenRequest(messages=[Message(role="user", content=f"{name}:{step}")]),
                                      secret_getter=lambda pid: None, queue=q)
            return ctx.llm_s
        return _b

    a = m.submit("ev", "plan", body("A"), provider=ONE)
    b = m.submit("ev", "press", body("B"), provider=ONE, depends_on=[])
    # 일반 호출(1단계 경로)도 같은 줄에 선다.
    plain = asyncio.create_task(router.generate(
        s, None, GenRequest(messages=[Message(role="user", content="P:plain")]),
        secret_getter=lambda pid: None, queue=q))
    await m.drain()
    await plain
    assert order == ["A:draft", "A:review", "A:rewrite", "B:draft", "B:review", "B:rewrite", "P:plain"]
    assert m.result(a.id) >= 0.055 and m.timings(a.id)["llm_s"] >= 0.055
    assert m.timings(b.id)["queue_wait_s"] >= 0.05


async def test_release_slot_early_lets_next_job_run():
    m = make_manager()
    after_release = asyncio.Event()
    second_started = asyncio.Event()

    async def first(ctx: JobContext):
        ctx.release_slot()
        after_release.set()
        await second_started.wait()      # 자리를 돌려줬으니 두 번째가 돈다

    async def second(ctx):
        second_started.set()

    m.submit("ev", "a", first, provider=ONE)
    m.submit("ev", "b", second, provider=ONE)
    await asyncio.wait_for(m.drain(), 2)
    assert second_started.is_set()


async def test_duplicate_module_conflicts():
    m = make_manager()
    g = Gate()
    v = m.submit("ev", "plan", g.body())
    with pytest.raises(JobConflict) as e:
        m.submit("ev", "plan", g.body())
    assert e.value.existing.id == v.id
    m.submit("ev2", "plan", Gate().body())   # 다른 행사는 괜찮다
    m.cancel(m.list_event("ev2")[0].id)
    g.go.set()
    await m.drain()
    m.submit("ev", "plan", g.body())         # 끝난 뒤에는 다시 된다
    await m.drain()


async def test_cancel_queued_removes_from_line():
    m = make_manager()
    g1, g2, g3 = Gate(), Gate(), Gate()
    a = m.submit("ev", "a", g1.body(), provider=ONE)
    b = m.submit("ev", "b", g2.body(), provider=ONE)
    c = m.submit("ev", "c", g3.body(), provider=ONE)
    await g1.started.wait()
    assert m.get(c.id).queue_position == 2
    v = m.cancel(b.id)
    assert v.state == "cancelled" and v.finished_at is not None
    assert m.get(c.id).queue_position == 1          # 순번이 바로 당겨진다
    g1.go.set(); g3.go.set()
    await m.drain()
    assert not g2.started.is_set()
    assert [m.get(x.id).state for x in (a, b, c)] == ["done", "cancelled", "done"]
    assert m.cancel(a.id).state == "done"            # 끝난 작업 취소는 그대로


async def test_cancel_running_job_stops_body_and_frees_slot():
    m = make_manager()
    cleaned = asyncio.Event()

    async def long(ctx):
        try:
            await asyncio.sleep(30)
        finally:
            cleaned.set()

    g = Gate()
    a = m.submit("ev", "a", long, provider=ONE)
    b = m.submit("ev", "b", g.body("두 번째"), provider=ONE)
    await asyncio.sleep(0.01)
    assert m.get(a.id).state == "drafting"
    v = m.cancel(a.id)
    assert v.state == "drafting" and v.step == "취소하는 중"   # 태스크가 멈춰야 확정
    await asyncio.wait_for(g.started.wait(), 1)
    g.go.set()
    await m.drain()
    assert cleaned.is_set()
    assert m.get(a.id).state == "cancelled" and m.result(a.id) is None
    assert m.get(b.id).state == "done"


async def test_depends_on_waits_for_plan():
    m = make_manager()
    plan_gate = Gate()
    started = []

    async def dep_body(ctx: JobContext):
        started.append((ctx.module_id, m.get(plan.id).state))

    plan = m.submit("ev", "plan", plan_gate.body(), provider=COMPAT)
    coop = m.submit("ev", "coop_letter", dep_body, provider=COMPAT)   # reads_artifacts=['plan']에서 끌어냄
    venue = m.submit("ev", "venue", dep_body, provider=COMPAT)        # 기다리지 않음
    other = m.submit("ev2", "press", dep_body, provider=COMPAT)       # 다른 행사의 계획서는 상관없음
    assert coop.depends_on == [plan.id] and coop.state == "blocked"
    assert venue.depends_on == [] and other.depends_on == []
    await asyncio.sleep(0.02)
    assert m.get(coop.id).state == "blocked" and m.get(coop.id).queue_position is None
    assert ("venue", "drafting") in started
    plan_gate.go.set()
    await m.drain()
    assert ("coop_letter", "done") in started
    assert m.get(coop.id).state == "done"


async def test_dependency_failure_and_cancel():
    m = make_manager()
    g = Gate()
    plan = m.submit("ev", "plan", g.body(raise_=ProviderError("실패")))
    coop = m.submit("ev", "coop_letter", Gate().body())
    g.go.set()
    await m.drain()
    assert m.get(coop.id).state == "failed" and m.get(coop.id).error == DEPENDENCY_FAILED
    assert m.get(plan.id).state == "failed"

    g2 = Gate()
    plan2 = m.submit("ev", "plan", g2.body())
    press = m.submit("ev", "press", Gate().body())
    await g2.started.wait()
    m.cancel(plan2.id)
    await m.drain()
    assert m.get(press.id).error == DEPENDENCY_FAILED

    # 명시한 선행이 이미 끝났으면 바로 줄에 선다
    ok = m.submit("ev3", "plan", Gate().body())
    m.cancel(ok.id)
    await m.drain()
    later = m.submit("ev3", "press", Gate().body(), depends_on=[ok.id])
    await m.drain()
    assert m.get(later.id).error == DEPENDENCY_FAILED


async def test_cancel_blocked_job():
    m = make_manager()
    g = Gate()
    m.submit("ev", "plan", g.body())
    coop = m.submit("ev", "coop_letter", Gate().body())
    assert m.cancel(coop.id).state == "cancelled"
    g.go.set()
    await m.drain()
    assert m.get(coop.id).state == "cancelled"


async def test_server_waiting_only_while_ai_running():
    calls = []

    async def probe(config):
        calls.append(config.id)
        return 3

    m = make_manager(server_probe=probe)
    g = Gate()
    v = m.submit("ev", "plan", g.body(), provider=COMPAT)
    await g.started.wait()
    assert (await m.get_live(v.id)).server_waiting == 3
    assert m.get(v.id).server_waiting == 3
    exp = m.submit("ev", "budget_table", Gate().body(), initial_state="exporting")
    assert (await m.get_live(exp.id)).server_waiting is None
    lst = await m.list_event_live("ev")
    assert [j.server_waiting for j in lst] == [3, None]
    g.go.set()
    m.cancel(exp.id)
    await m.drain()
    assert (await m.get_live(v.id)).server_waiting is None
    assert calls == ["dgx", "dgx"]


def test_works_across_event_loops():
    """루프가 바뀌어도(시험·재시작) 같은 관리자·줄을 쓴다. 닫힌 루프에 남은 작업은 실패로 정리된다."""
    q = ProviderQueue()
    m = make_manager(queue=q)

    async def quick(ctx):
        return ctx.module_id

    async def round_(mod):
        v = m.submit("ev", mod, quick, provider=ONE)
        await m.drain()
        return m.get(v.id)

    assert asyncio.run(round_("a")).state == "done"
    assert asyncio.run(round_("b")).state == "done"

    async def leave_running():
        g = Gate()
        v = m.submit("ev", "stuck", g.body(), provider=ONE)
        await g.started.wait()
        return v.id

    loop = asyncio.new_event_loop()
    stuck = loop.run_until_complete(leave_running())
    loop.close()
    assert m.get(stuck).state == "failed"
    assert asyncio.run(round_("stuck")).state == "done"    # 중복으로 막히지 않는다


# ---- OpenAI 호환 서버 /health ----------------------------------------------------------------

def test_health_url_and_parse():
    assert health_url("http://10.0.0.5:8000/v1/") == "http://10.0.0.5:8000/health"
    assert health_url("http://10.0.0.5:8000") == "http://10.0.0.5:8000/health"
    assert parse_waiting({"live": {"waiting": 2, "connections": 7}}) == 2
    assert parse_waiting({"status": "ok"}) is None
    assert parse_waiting({"live": {"waiting": True}}) is None
    assert parse_waiting([1]) is None


async def test_health_probe_caches_and_skips_unsupported():
    hits = []

    def handler(request: httpx.Request):
        hits.append(str(request.url))
        return httpx.Response(200, json={"live": {"waiting": 4}})

    now = [0.0]
    probe = HealthProbe(transport=httpx.MockTransport(handler), clock=lambda: now[0])
    assert await probe(COMPAT) == 4
    assert await probe(COMPAT_SLASH) == 4          # 같은 서버는 잠깐 재사용
    now[0] = 5.0
    assert await probe(COMPAT) == 4
    assert hits == ["http://10.0.0.5:8000/health"] * 2
    assert await probe(ProviderConfig(id="c", kind="cli_claude")) is None
    assert await probe(ProviderConfig(id="a", kind="api_openai")) is None and len(hits) == 2
    # 학내/학외 구분이 없다(D3) — 어느 주소의 OpenAI 호환 서버든 /health를 읽는다
    ext = ProviderConfig(id="x", kind="openai_compat", base_url="https://api.example.com/v1")
    assert await probe(ext) == 4 and hits[-1] == "https://api.example.com/health"


async def test_health_probe_failure_is_none():
    def boom(request):
        raise httpx.ConnectError("끊김")

    assert await HealthProbe(transport=httpx.MockTransport(boom))(COMPAT) is None
    bad = HealthProbe(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="not json")))
    assert await bad(COMPAT) is None


async def test_cancel_running_keeps_conflict_until_body_stops():
    """취소 요청 뒤 본문이 정리하는 동안에는 같은 행사·모듈의 새 작업을 받지 않는다(옛·새 본문 동시 쓰기 방지)."""
    m = make_manager()
    order: list[str] = []
    started = asyncio.Event()

    async def old(ctx):
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            order.append("old cleanup start")
            await asyncio.shield(asyncio.sleep(0.1))   # 디스크 쓰기·자식 정리 흉내
            order.append("old cleanup end")

    async def new(ctx):
        order.append("new body start")

    a = m.submit("ev", "plan", old)                     # 공급자 없음(내보내기와 같은 경로)
    await started.wait()
    m.cancel(a.id)
    await asyncio.sleep(0.02)
    with pytest.raises(JobConflict):
        m.submit("ev", "plan", new)
    assert m.running("ev", "plan").id == a.id
    v = await m.cancel_wait(a.id)
    assert v.state == "cancelled" and m.running("ev", "plan") is None
    m.submit("ev", "plan", new)
    await m.drain()
    assert order == ["old cleanup start", "old cleanup end", "new body start"]


async def test_body_swallowing_cancel_still_cancelled():
    m = make_manager()
    started = asyncio.Event()

    async def stubborn(ctx):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            return "버려야 할 결과"

    a = m.submit("ev", "plan", stubborn)
    await started.wait()
    assert (await m.cancel_wait(a.id)).state == "cancelled"
    assert m.result(a.id) is None


async def test_cancel_not_started_allows_immediate_resubmit():
    m = make_manager()
    g = Gate()
    m.submit("ev", "a", g.body(), provider=ONE)
    b = m.submit("ev", "b", Gate().body(), provider=ONE)
    assert m.cancel(b.id).state == "cancelled"
    m.submit("ev", "b", Gate().body(), provider=ONE)   # 본문이 돈 적 없으니 바로 다시 낼 수 있다
    for j in m.list_event("ev"):
        m.cancel(j.id)
    g.go.set()
    await m.drain()


async def test_llm_time_counts_overlap_once():
    """본문이 gather로 동시에 부른 AI 호출은 겹친 구간을 한 번만 센다(llm_s ≤ elapsed_s)."""
    q = ProviderQueue()
    m = make_manager(queue=q)

    async def call():
        async with q.slot(COMPAT):
            await asyncio.sleep(0.1)

    async def body(ctx: JobContext):
        await asyncio.gather(call(), call(), call())
        mid = ctx.llm_s
        async with q.slot(COMPAT):
            await asyncio.sleep(0.05)
        return mid

    a = m.submit("ev", "plan", body, provider=COMPAT)
    await m.drain()
    t = m.timings(a.id)
    assert 0.09 <= m.result(a.id) < 0.2
    assert 0.14 <= t["llm_s"] <= t["elapsed_s"]


async def test_blocked_wait_counts_as_queue_wait():
    """선행 대기도 앱 안 대기(queue_wait_s)로 센다: elapsed_s = queue_wait_s + llm_s + 코드 처리."""
    m = make_manager()
    g = Gate()
    plan = m.submit("ev", "plan", g.body(), provider=COMPAT)
    press = m.submit("ev", "press", Gate().body(), provider=COMPAT)
    await asyncio.sleep(0.1)
    for j in (press,):
        assert m.get(j.id).state == "blocked"
    g.go.set()
    await until(lambda: m.get(press.id).state == "drafting")
    m.cancel(press.id)
    await m.drain()
    t = m.timings(press.id)
    assert t["queue_wait_s"] >= 0.09
    assert t["elapsed_s"] - t["queue_wait_s"] - t["llm_s"] < 0.05
