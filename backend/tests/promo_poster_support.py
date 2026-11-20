"""포스터(P) 시험 공용 — 지어낸 행사·대본 공급자·가짜 렌더 검사. 값은 모두 지어낸 것이다(052-000-0000, 가상NN)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.contracts import PromoFormatResult, PromoInputs, PromoIssue, Settings
from app.events.schema import Audience, EventInput, Organizer, ProgramItem, Venue
from app.events.store import EventStore
from app.llm.base import GenRequest, GenResult, ProviderConfig, Usage
from app.promo import generate as gen
from app.promo import store as ps

KST = timezone(timedelta(hours=9))
TITLE = "가상 AI 활용 사례 공유회"
VENUE = "가상관 1층 대강당"
PHONE = "052-000-0000"

GOOD = """```html
<style>:root{--t-bg:var(--c-canvas);--t-fg:var(--c-ink);--t-accent:var(--c-primary);--t-deco:bar}
main{display:grid;gap:var(--sp-3);padding:var(--safe);width:var(--page-w);height:var(--page-h);box-sizing:border-box;background:var(--t-bg);color:var(--t-fg);font-family:var(--font)}
.t{font-size:var(--fs-display);font-weight:var(--w-bold);line-height:1.2}
.f{font-size:var(--fs-body)}
[data-slot="qr"]{width:var(--qr-side);height:var(--qr-side)}</style>
<main data-role="poster"><p data-role="eyebrow">함께 나누는 <strong>사례</strong></p><h1 class="t" data-role="title"><span data-em>AI</span> 활용<br>{{행사명}}</h1><div class="f" data-role="facts"><p>일시 {{일시}}</p><p>장소 {{장소}}</p><p>문의 {{문의}}</p></div><div data-role="program">{{식순표}}</div><p data-role="cta">지금 신청하세요</p><div data-slot="qr"></div><p data-role="host">{{주최}}</p><div data-slot="logo"></div></main>
```"""

# 계약 위반: QR 자리 2개 + 표식 밖 연도 + 절대 단위
BAD = GOOD.replace('<div data-slot="qr"></div>', '<div data-slot="qr"></div><div data-slot="qr"></div>') \
    .replace("지금 신청하세요", "WORKSHOP 2026").replace("padding:var(--safe)", "padding:12mm")

TRUNCATED = GOOD[: GOOD.index("</main>")]


def make_event(root, **kw):
    store = EventStore(root)
    base = dict(title=TITLE, kind="공유회", purpose="사례 공유",
                summary="2026년 12월 10일 가상관에서 교직원이 생성형 AI 활용 사례를 나눈다.",
                starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
                venue=Venue(name=VENUE), audience=Audience(description="교직원", capacity=120),
                organizer=Organizer(department="교무처"),
                program=[ProgramItem(start="14:00", title="개회"),
                         ProgramItem(start="14:20", title="사례 발표", owner="가상01")])
    base.update(kw)
    event, name = store.create(EventInput(**base))
    return store, event, root / name


def good_inputs(**kw) -> PromoInputs:
    base = dict(brief="교직원 생성형 AI 업무 활용 사례 공유", brief_confirmed=True, contact=f"교무처 {PHONE}",
                apply_text="QR로 사전 신청", qr_url="https://forms.gle/AbCdEfGh1234567")
    base.update(kw)
    return PromoInputs(**base)


def compat_settings(**kw) -> Settings:
    return Settings(providers=[ProviderConfig(id="compat", kind="openai_compat", base_url="http://127.0.0.1:9/v1",
                                              model="가상모델")], default_provider="compat", **kw)


def external_settings() -> Settings:
    return Settings(providers=[ProviderConfig(id="ext", kind="openai_compat", base_url="https://api.example.com/v1",
                                              model="가상모델")], default_provider="ext")


class Scripted:
    """요청을 기록하고 정해진 응답을 차례로 돌려준다. 동시에 들어온 요청 수 최댓값을 센다."""

    def __init__(self, config, replies: list, log: list, state: dict):
        self.config = config
        self.replies = replies
        self.log = log
        self.state = state

    async def generate(self, req: GenRequest) -> GenResult:
        self.log.append(req)
        self.state["now"] = self.state.get("now", 0) + 1
        self.state["max"] = max(self.state.get("max", 0), self.state["now"])
        try:
            await asyncio.sleep(0.01)
            r = self.replies.pop(0) if self.replies else GOOD
            text, finish = r if isinstance(r, tuple) else (r, "stop")
            return GenResult(text=text, model="가상모델", provider_id=self.config.id, finish_reason=finish,
                             usage=Usage(output_tokens=1000))
        finally:
            self.state["now"] -= 1

    async def check(self):  # pragma: no cover
        return None


def install(monkeypatch, replies: list | None = None):
    from app.llm import router as llm_router
    log: list[GenRequest] = []
    state: dict = {}
    rep = list(replies or [])
    monkeypatch.setattr(llm_router, "make_provider", lambda c, s: Scripted(c, rep, log, state))
    return log, state


def fake_checker(issues: list[PromoIssue] | None = None, *, by_call: list[list[PromoIssue]] | None = None):
    """렌더 없이 검사 결과를 돌려주는 가짜. by_call을 주면 부를 때마다 차례로 쓴다."""
    calls = list(by_call or [])

    def check(built, settings, cancel):
        its = calls.pop(0) if calls else list(issues or [])
        res = PromoFormatResult(format_id=built.fmt.id, frame=built.fmt.frame, font_sha256="f" * 64,
                                source_sha256="", fit_steps=0, fs_scale=1.0, issues=its)
        return gen.CheckRun(result=res, thumb=b"\x89PNG\r\n\x1a\nfake", seconds=0.01, fit_reason="pass")
    return check


class FakeJob:
    def __init__(self):
        self.states: list[tuple[str, str]] = []
        self.released = 0
        self.generation = None

    def set_state(self, s, step=""):
        self.states.append((s, step))

    def set_step(self, step):
        self.states.append(("step", step))

    def set_generation(self, g):
        self.generation = g

    def release_slot(self):
        self.released += 1


def write_inputs(folder, inputs: PromoInputs) -> None:
    ps.write_inputs(folder, "poster", inputs)
