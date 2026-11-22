"""작업 관리자 — 문서 생성·내보내기·예산 제안을 백그라운드 작업으로 돌린다(stage2-design 7-4).

- 메모리(`app.state`)에만 둔다. 결과물은 작업 본문이 디스크에 쓰므로 앱을 다시 켜면 기록만 사라진다.
- 무엇을 만드는지는 모른다. 작업 본문은 `async def body(ctx: JobContext) -> 결과` 콜러블로 받는다(H가 넣음).
- 슬롯은 작업 단위로 쥔다: 공급자가 있는 작업은 번호표로 자리를 받은 뒤 본문이 끝날 때까지(또는
  `ctx.release_slot()`까지) 쥐고, 그 사이 `router.generate`는 줄을 다시 서지 않는다(`ProviderQueue.holding`).
- 상태: `[blocked →] queued → <시작 상태> → … → done | failed | cancelled`.
  본문이 `ctx.set_state()`로 drafting·checking·reviewing·rewriting·exporting을 바꾼다.
- `depends_on`: 선행 작업이 모두 done이 된 뒤에만 줄에 선다. 선행이 실패·취소되면 '선행 실패'로 끝낸다.
- 취소: 본문이 아직 시작하지 않은 작업(blocked·queued)은 즉시 cancelled로 끝낸다. 본문이 돌고 있는
  작업은 취소를 '요청'만 하고(태스크에 cancel 전달) 태스크가 실제로 멈춘 뒤에 cancelled로 확정한다.
  그 사이에는 끝나지 않은 작업으로 보므로 같은 행사·모듈의 새 작업은 409다(옛 본문의 정리와 새 본문이
  같은 문서 폴더에 동시에 쓰지 않게). 화면용 API는 `cancel_wait()`로 확정까지 잠깐 기다린다.
- 시간 기록: queue_wait_s = 작업을 받은 때부터 자리를 받을 때까지(선행 대기·줄 대기 모두 '앱 안 대기'),
  llm_s = 자리를 쥔 채 AI를 호출한 시간(겹친 호출은 합집합), elapsed_s = 작업을 받은 때부터 끝날 때까지.
  그래서 elapsed_s = queue_wait_s + llm_s + 코드 처리.
- 이벤트 루프에 묶지 않는다. 작업 태스크는 submit을 부른 루프에서 돈다. 그 루프가 닫혀 버린 작업은
  다음 조회 때 실패로 정리한다.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.contracts import JobConsole, JobState, JobView
from app.llm import progress
from app.llm.base import ProviderConfig, ProviderError
from app.llm.queue import ProviderQueue, SlotTicket, default_queue

from app.jobs.health import HealthProbe, ServerWaitingProbe

log = logging.getLogger(__name__)

TERMINAL: frozenset[str] = frozenset({"done", "failed", "cancelled"})
# 서버 대기 수를 보여 줄 상태(서버에 요청이 나가 있을 수 있는 상태)
_SERVER_STATES = frozenset({"drafting", "reviewing", "rewriting"})
# 본문이 바꿀 수 있는 상태. running = 3단계 주차 래퍼 실행 중
_BODY_STATES = frozenset({"drafting", "checking", "reviewing", "rewriting", "exporting", "running"})
# 화면에 보이는 작업 갈래(JobView.kind). 그 밖의 내부 종류(generate·export·budget_suggest·bundle_try)는 'doc'.
# 4단계 'promo' = 홍보물 시안 생성·말로 고치기·판형 AI 시안·출력(docs/stage4-design.md 7-4)
# 5단계 'attendee_page' = 참석자 페이지 응답 가져오기·주관식 요약(docs/stage5-design.md 7-4)
# 6단계 'accounting' = 영수증 인식(docs/stage6-design.md 7-4)
# 7단계 'retro' = 회고 AI 제안 1회, 'feedback' = 기능 요청 분석(@global, docs/stage7-design.md 6-4)
_VIEW_KINDS = frozenset({"print", "parking", "parking_session", "promo", "attendee_page", "accounting",
                         "retro", "feedback", "event_import"})   # event_import = 새 행사 가져오기(@import)


def view_kind(kind: str) -> str:
    """작업 관리자 안의 kind → JobView.kind(docs/stage3-design.md 7-1)."""
    return kind if kind in _VIEW_KINDS else "doc"
DEPENDENCY_FAILED = "선행 실패"
MAX_FINISHED = 200     # 끝난 작업 기록을 이만큼만 남긴다

JobBody = Callable[["JobContext"], Awaitable[Any]]


class JobConflict(Exception):
    """같은 행사·모듈에 끝나지 않은 작업이 이미 있다(409 'job')."""

    def __init__(self, existing: JobView):
        super().__init__(f"이 문서는 이미 작업 중입니다 — 지금 작업이 끝난 뒤 다시 하세요 (상태: {existing.state})")
        self.existing = existing


class JobNotFound(KeyError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _Job:
    id: str
    event_id: str
    module_id: str
    kind: str
    body: JobBody
    provider: ProviderConfig | None
    initial_state: JobState
    depends_on: list[str]
    state: JobState = "queued"
    step: str = ""
    error: str | None = None
    generation_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_mono: float = field(default_factory=time.monotonic)
    queued_mono: float | None = None
    started_mono: float | None = None
    finished_mono: float | None = None
    queue_wait_s: float = 0.0
    llm_done_s: float = 0.0          # 일찍 돌려준 번호표에서 센 AI 시간
    ticket: SlotTicket | None = None
    task: asyncio.Task | None = None
    result: Any = None
    server_waiting: int | None = None
    cancel_requested: bool = False
    committed: bool = False          # 본문이 '쓰기 시작'을 알림(begin_commit) — 그 뒤 취소는 받지 않는다
    # AI 작업 화면(app.llm.progress) — 본문이 도는 동안 contextvar로 CLI 공급자에 건넨다. 메모리에만 둔다.
    console: progress.ConsoleLog = field(default_factory=progress.ConsoleLog)

    @property
    def llm_s(self) -> float:
        return self.llm_done_s + (self.ticket.llm_s if self.ticket is not None else 0.0)

    @property
    def active(self) -> bool:
        return self.state not in TERMINAL

    @property
    def busy(self) -> bool:
        """끝나지 않았거나, 본문이 시작된 태스크가 아직 멈추지 않았다(중복 검사 기준).

        본문이 시작되기 전에 취소된 작업은 태스크가 남아 있어도 본문을 돌리지 않으므로 넣지 않는다.
        """
        if self.active:
            return True
        t = self.task
        return (self.started_mono is not None and t is not None and not t.done()
                and not t.get_loop().is_closed())


class JobContext:
    """작업 본문에 넘기는 손잡이. 본문은 이것으로 진행 상태를 알리고 시간 기록을 읽는다."""

    def __init__(self, manager: JobManager, job: _Job) -> None:
        self._m = manager
        self._job = job

    @property
    def job_id(self) -> str:
        return self._job.id

    @property
    def event_id(self) -> str:
        return self._job.event_id

    @property
    def module_id(self) -> str:
        return self._job.module_id

    @property
    def provider(self) -> ProviderConfig | None:
        return self._job.provider

    @property
    def queue_wait_s(self) -> float:
        """앱 안 대기(작업을 받은 때부터 자리를 받기까지 — 선행 대기 포함). GenerationRecord.queue_wait_s에 쓴다."""
        return round(self._job.queue_wait_s, 3)

    @property
    def llm_s(self) -> float:
        """자리를 쥔 채 AI를 호출한 시간(서버 쪽 대기 포함, 겹친 호출은 한 번만 셈). GenerationRecord.llm_s에 쓴다."""
        return round(self._job.llm_s, 3)

    @property
    def elapsed_s(self) -> float:
        """작업을 받은 때부터 지금까지(선행 대기 포함). GenerationRecord.elapsed_s에 쓴다."""
        return round(time.monotonic() - self._job.created_mono, 3)

    def set_state(self, state: JobState, step: str = "") -> None:
        if state not in _BODY_STATES:
            raise ValueError(f"작업 본문이 바꿀 수 없는 상태입니다: {state}")
        if self._job.active and not self._job.cancel_requested:
            self._job.state = state
            self._job.step = step

    def set_step(self, step: str) -> None:
        if self._job.active and not self._job.cancel_requested:
            self._job.step = step

    @property
    def cancel_requested(self) -> bool:
        """취소를 받았는가. 스레드에서 도는 본문(asyncio.to_thread)은 태스크 취소로 멈추지 않으므로,
        쓰기 직전에 이것을 보고 아무것도 쓰지 않고 끝낸다(5단계 가져오기, docs/stage5-design.md 7-4)."""
        return self._job.cancel_requested or not self._job.active

    def begin_commit(self) -> bool:
        """쓰기 직전에 부른다. 이미 취소를 받았으면 False(아무것도 쓰지 말 것). 아니면 참을 돌려주고, 그 뒤로는
        취소 요청을 받지 않는다 — 스레드 본문이 원본을 쓰고 구글 쪽을 지우는 동안 작업이 '취소됨(쓰지 않음)'으로
        먼저 확정되어 결과가 버려지는 일을 막는다(5단계 가져오기, 7-4)."""
        with self._m._lock:
            if self._job.cancel_requested or not self._job.active:
                return False
            self._job.committed = True
            return True

    @property
    def console(self) -> progress.ConsoleLog:
        """AI 작업 화면 버퍼(CLI 공급자는 contextvar로 받아 쓴다 — 본문이 직접 쓸 수도 있다)."""
        return self._job.console

    def set_generation(self, generation_id: str | None) -> None:
        self._job.generation_id = generation_id

    def release_slot(self) -> None:
        """AI 단계가 모두 끝났을 때 자리를 일찍 돌려준다(이후 코드 처리 동안 다음 작업이 돈다)."""
        t = self._job.ticket
        if t is None:
            return
        ProviderQueue.forget(t)
        self._job.llm_done_s += t.llm_s
        self._job.ticket = None
        t.release()


class JobManager:
    def __init__(self, *, queue: ProviderQueue | None = None,
                 server_probe: ServerWaitingProbe | None = None,
                 dependency_resolver: Callable[[str], list[str]] | None = None) -> None:
        self._queue = queue or default_queue
        self._probe: ServerWaitingProbe = server_probe or HealthProbe()
        self._reads = dependency_resolver or _reads_artifacts
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.Lock()

    @property
    def queue(self) -> ProviderQueue:
        """작업 자리를 받는 줄. 작업 본문은 router.generate(..., queue=이 줄)로 쥔 자리를 이어 쓴다."""
        return self._queue

    def active_count(self) -> int:
        """모든 행사를 통틀어 끝나지 않은 작업 수(행사별 목록과 같은 기준 j.active)."""
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.active)

    # ---- 제출 -----------------------------------------------------------------

    def submit(self, event_id: str, module_id: str, body: JobBody, *,
               provider: ProviderConfig | None = None, kind: str = "generate",
               initial_state: JobState = "drafting", step: str = "",
               depends_on: list[str] | None = None) -> JobView:
        """작업을 받아 바로 돌린다(실행 중인 이벤트 루프 안에서 불러야 한다).

        provider를 주면 그 공급자 줄에서 자리를 받은 뒤 본문을 돌린다. 없으면(내보내기 등) 바로 돈다.
        depends_on이 None이면 모듈 선언의 reads_artifacts 중 같은 행사에서 진행 중인 작업을 선행으로 삼는다
        (reads_inputs는 넣지 않는다). 같은 행사·모듈에 끝나지 않은 작업이 있으면 JobConflict.
        """
        if initial_state not in _BODY_STATES:
            raise ValueError(f"시작 상태로 쓸 수 없습니다: {initial_state}")
        loop = asyncio.get_running_loop()
        with self._lock:
            self._reap_locked()
            for j in self._jobs.values():
                if j.busy and j.event_id == event_id and j.module_id == module_id:
                    raise JobConflict(self._view(j))
            if depends_on is None:
                reads = set(self._reads(module_id))
                deps = [j.id for j in self._jobs.values()
                        if j.active and j.event_id == event_id and j.module_id in reads]
            else:
                deps = list(dict.fromkeys(depends_on))
                for d in deps:
                    if d not in self._jobs:
                        raise JobNotFound(d)
            job = _Job(id="j_" + secrets.token_hex(8), event_id=event_id, module_id=module_id,
                       kind=kind, body=body, provider=provider, initial_state=initial_state,
                       depends_on=deps, step=step)
            job.state = "blocked" if any(self._jobs[d].active for d in deps) else "queued"
            self._jobs[job.id] = job
            self._prune_locked()
        job.task = loop.create_task(self._run(job), name=f"job:{job.id}")
        return self._view(job)

    async def _run(self, job: _Job) -> None:
        try:
            if job.depends_on:
                deps = [self._jobs[d] for d in job.depends_on if d in self._jobs]
                loop = asyncio.get_running_loop()
                pending = {d.task for d in deps if d.active and d.task is not None and not d.task.done()
                           and d.task.get_loop() is loop}
                if pending:
                    self._set(job, "blocked")
                    await asyncio.wait(pending)   # 선행 작업을 취소하지 않고 기다린다
                if len(deps) != len(job.depends_on) or any(d.state != "done" for d in deps):
                    self._finish(job, "failed", DEPENDENCY_FAILED)
                    return
            self._set(job, "queued")
            job.queued_mono = time.monotonic()
            if job.provider is not None:
                job.ticket = self._queue.take(job.provider)
                await job.ticket.wait()
            # 선행 대기(blocked)도 앱 안 대기로 센다 — elapsed_s = queue_wait_s + llm_s + 코드 처리
            job.queue_wait_s = time.monotonic() - job.created_mono
            self._set(job, job.initial_state)
            job.started_at = _now()
            job.started_mono = time.monotonic()
            hold = ProviderQueue.holding(job.ticket) if job.ticket is not None else nullcontext()
            with hold, progress.bind(job.console):
                result = await job.body(JobContext(self, job))
            if job.cancel_requested:     # 본문이 취소를 삼키고 끝났어도 결과는 버린다
                self._finish(job, "cancelled")
            else:
                job.result = result
                self._finish(job, "done")
        except asyncio.CancelledError:
            self._finish(job, "cancelled")
        except ProviderError as e:
            self._finish(job, "cancelled" if job.cancel_requested else "failed",
                         None if job.cancel_requested else str(e))
        except Exception as e:   # noqa: BLE001 — 작업 하나의 오류가 앱을 멈추지 않게
            if job.cancel_requested:
                self._finish(job, "cancelled")
            else:
                log.exception("작업 %s 실패", job.id)
                self._finish(job, "failed", f"작업 중 오류가 났습니다: {type(e).__name__}: {e}"[:300])
        finally:
            if job.ticket is not None:
                self._job_release(job)

    def _job_release(self, job: _Job) -> None:
        t = job.ticket
        if t is None:
            return
        job.llm_done_s += t.llm_s
        job.ticket = None
        t.release()

    @staticmethod
    def _set(job: _Job, state: JobState) -> None:
        if job.active:   # 취소된 뒤에는 상태를 되돌리지 않는다
            job.state = state

    def _finish(self, job: _Job, state: JobState, error: str | None = None) -> None:
        if not job.active:
            return
        job.state = state
        job.error = error
        job.finished_at = _now()
        job.finished_mono = time.monotonic()

    # ---- 취소 -----------------------------------------------------------------

    def cancel(self, job_id: str) -> JobView:
        """취소한다. 끝난 작업은 그대로 돌려준다.

        본문이 아직 시작하지 않았으면(blocked·queued) 즉시 cancelled로 끝내고 줄에서 뺀다.
        본문이 돌고 있으면 태스크에 취소를 보내고 '취소하는 중'으로만 표시한다 — 태스크가 실제로 멈춘 뒤
        `_run`이 cancelled로 확정한다. 그때까지 같은 행사·모듈의 새 작업은 409다.
        """
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        with self._lock:
            job = self._get_locked(job_id)
            if not job.active or job.cancel_requested or job.committed:
                # 이미 취소를 보낸 작업에 다시 보내면 본문의 정리(finally)까지 끊기므로 그대로 둔다.
                # 쓰기를 시작한 작업(begin_commit)은 끝까지 가게 둔다(결과를 사실대로 보이기 위해).
                return self._view(job)
            task = job.task
            # 같은 루프에서 부르면 이 사이에 본문이 시작될 수 없다. 다른 스레드면 안전하게 '요청'으로 둔다.
            same_loop = task is not None and task.get_loop() is running
            if job.started_mono is None and (same_loop or task is None):
                self._finish(job, "cancelled")
            else:
                job.cancel_requested = True
                job.step = "취소하는 중"
        if job.ticket is not None and not job.ticket.granted:
            # 줄에만 서 있었으면 즉시 줄에서 뺀다(뒤 작업의 순번이 바로 당겨진다).
            self._job_release(job)
        if task is not None and not task.done():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            loop = task.get_loop()
            if loop is running:
                task.cancel()
            elif not loop.is_closed():
                loop.call_soon_threadsafe(task.cancel)
        return self._view(job)

    def cancel_all(self) -> None:
        """끝나지 않은 작업을 모두 취소한다(앱 종료)."""
        with self._lock:
            ids = [j.id for j in self._jobs.values() if j.active]
        for job_id in ids:
            try:
                self.cancel(job_id)
            except JobNotFound:
                pass

    async def cancel_wait(self, job_id: str, timeout: float = 10.0) -> JobView:
        """cancel() 뒤 태스크가 실제로 멈출 때까지(최대 timeout초) 기다린다. 화면 API용.

        시간 안에 멈추지 않으면 '취소하는 중'인 현재 상태를 돌려준다(확정은 나중에 된다).
        """
        view = self.cancel(job_id)
        with self._lock:
            task = self._get_locked(job_id).task
        if task is not None and not task.done() and task.get_loop() is asyncio.get_running_loop():
            await asyncio.wait({task}, timeout=timeout)   # 태스크를 다시 취소하지 않고 기다린다
            return self.get(job_id)
        return view

    # ---- 조회 -----------------------------------------------------------------

    def get(self, job_id: str) -> JobView:
        with self._lock:
            self._reap_locked()
            return self._view(self._get_locked(job_id))

    async def get_live(self, job_id: str) -> JobView:
        """get + OpenAI 호환 서버 대기 수 갱신(화면 폴링용)."""
        with self._lock:
            self._reap_locked()
            job = self._get_locked(job_id)
        await self._refresh_server(job)
        return self._view(job)

    def result(self, job_id: str) -> Any:
        """본문이 돌려준 값(예: BudgetSuggestion). 끝나지 않았으면 None."""
        with self._lock:
            return self._get_locked(job_id).result

    def list_event(self, event_id: str, *, include_finished: bool = False) -> list[JobView]:
        with self._lock:
            self._reap_locked()
            jobs = [j for j in self._jobs.values()
                    if j.event_id == event_id and (include_finished or j.active)]
            return [self._view(j) for j in sorted(jobs, key=lambda j: j.created_mono)]

    async def list_event_live(self, event_id: str) -> list[JobView]:
        with self._lock:
            self._reap_locked()
            jobs = sorted((j for j in self._jobs.values() if j.event_id == event_id and j.active),
                          key=lambda j: j.created_mono)
        for j in jobs:
            await self._refresh_server(j)
        return [self._view(j) for j in jobs]

    def running(self, event_id: str, module_id: str) -> JobView | None:
        """이 행사·모듈의 끝나지 않은 작업(DocView.running_job용)."""
        with self._lock:
            self._reap_locked()
            for j in self._jobs.values():
                if j.busy and j.event_id == event_id and j.module_id == module_id:
                    return self._view(j)
        return None

    def timings(self, job_id: str) -> dict[str, float]:
        """{'queue_wait_s', 'llm_s', 'elapsed_s'} — 끝난 작업이면 끝난 시점 기준."""
        with self._lock:
            j = self._get_locked(job_id)
        end = j.finished_mono if j.finished_mono is not None else time.monotonic()
        return {"queue_wait_s": round(j.queue_wait_s, 3), "llm_s": round(j.llm_s, 3),
                "elapsed_s": round(end - j.created_mono, 3)}

    async def drain(self, timeout: float | None = None) -> None:
        """시험용: 끝나지 않은 작업이 모두 끝날 때까지 기다린다(같은 루프에서 불러야 한다)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        loop = asyncio.get_running_loop()
        while True:
            with self._lock:
                self._reap_locked()
                # 다른(닫힌) 루프의 태스크는 이 루프에서 기다릴 수 없다
                tasks = {j.task for j in self._jobs.values()
                         if j.task is not None and not j.task.done() and j.task.get_loop() is loop}
            if not tasks:
                return
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            done, _ = await asyncio.wait(tasks, timeout=left)
            if deadline is not None and time.monotonic() >= deadline and not done:
                raise TimeoutError("작업이 제한 시간 안에 끝나지 않았습니다")

    # ---- 내부 -----------------------------------------------------------------

    def _get_locked(self, job_id: str) -> _Job:
        job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(job_id)
        return job

    def _reap_locked(self) -> None:
        """루프가 닫혀 버린 작업(재시작·시험 클라이언트 종료)을 실패로 정리한다."""
        for j in self._jobs.values():
            if j.active and j.task is not None and j.task.get_loop().is_closed():
                self._finish(j, "failed", "작업이 중단됐습니다 — 다시 만들어 주세요")
                if j.ticket is not None:
                    j.ticket = None   # 닫힌 루프의 줄은 버려진다

    def _prune_locked(self) -> None:
        finished = [j for j in self._jobs.values() if not j.active]
        if len(finished) <= MAX_FINISHED:
            return
        finished.sort(key=lambda j: j.finished_mono or j.created_mono)
        needed = {d for j in self._jobs.values() if j.active for d in j.depends_on}
        for j in finished[: len(finished) - MAX_FINISHED]:
            if j.id not in needed:
                del self._jobs[j.id]

    async def _refresh_server(self, job: _Job) -> None:
        if job.provider is None or job.state not in _SERVER_STATES:
            job.server_waiting = None
            return
        try:
            job.server_waiting = await self._probe(job.provider)
        except Exception:   # noqa: BLE001 — 표시용 값이라 실패해도 조회는 된다
            job.server_waiting = None

    def _view(self, job: _Job) -> JobView:
        position = None
        if job.state == "queued" and job.ticket is not None:
            position = job.ticket.position
        return JobView(
            id=job.id, event_id=job.event_id, module_id=job.module_id, state=job.state,
            step=job.step, queue_position=position,
            server_waiting=job.server_waiting if job.state in _SERVER_STATES else None,
            depends_on=list(job.depends_on),
            provider_id=job.provider.id if job.provider is not None else None,
            started_at=job.started_at, finished_at=job.finished_at, error=job.error,
            generation_id=job.generation_id, kind=view_kind(job.kind),
            console=self._console(job),
        )

    @staticmethod
    def _console(job: _Job) -> JobConsole | None:
        """AI를 부르는 작업(공급자가 있음)이거나 이미 글이 쌓인 작업만 작업 화면을 보인다."""
        lines, seq = job.console.snapshot()
        if job.provider is None and not lines:
            return None
        return JobConsole(lines=lines, seq=seq)


def _reads_artifacts(module_id: str) -> list[str]:
    from app.modules.registry import get   # 등록부 import 순환을 피해 늦게 부른다
    m = get(module_id)
    return list(m.reads_artifacts) if m is not None else []
