"""생성 작업 줄 세우기 — 같은 AI 서버(주소·모델)별 동시 실행 수 제한과 FIFO 번호표.

2단계(stage2-design 7-4)에서 바뀐 점:
- 줄 이름(키)은 공급자 id가 아니라 `(base_url, model)`이다. 같은 서버를 가리키는 프로필(정밀 모드 등)이
  동시 실행 수를 나눠 쓴다. 주소가 없는 CLI·API 공급자는 종류(kind)를 주소 자리에 쓴다.
- asyncio.Semaphore는 대기 순번을 알려 주지 않으므로 줄을 직접 세운다(번호표 `SlotTicket`).
  빈자리가 나면 줄 맨 앞 사람에게 자리를 넘긴다(뒤에 온 호출이 끼어들지 못함).
- 작업 관리자가 번호표로 자리를 받아 "쥐고 있음"을 표시하면(`holding`), 같은 작업 안에서
  `router.generate`가 `slot()`을 다시 불러도 줄을 새로 서지 않고 그 자리를 이어 쓴다.
  이때 `slot()` 안에서 보낸 시간을 번호표의 `llm_s`(AI 호출 시간)에 더한다. 본문이 gather로 동시에
  부른 호출은 겹친 구간을 한 번만 센다(합집합) — llm_s가 작업 전체 시간보다 커지지 않는다.
- 이벤트 루프에 묶지 않는다: 루프가 바뀌면(시험·재시작) 그 루프용 줄을 새로 만든다.
"""
from __future__ import annotations

import asyncio
import contextvars
import time
from collections import deque
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

from app.llm.base import ProviderConfig

LaneKey = tuple[str, str]


def lane_key(config: ProviderConfig) -> LaneKey:
    """(주소, 모델). 주소 끝의 '/' 차이는 같은 서버로 본다."""
    base = (config.base_url or "").strip().rstrip("/")
    return (base or config.kind, config.model or "")


class _LaneState:
    """한 줄의 실제 상태. 동시 수가 바뀌어도 상태는 이어진다."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.active = 0
        self.waiters: deque[SlotTicket] = deque()

    def wake(self) -> None:
        while self.waiters and self.active < self.limit:
            t = self.waiters.popleft()
            if t._fut is None or t._fut.done():
                continue
            self.active += 1
            t._granted = True
            t._fut.set_result(None)

    def release_one(self) -> None:
        self.active = max(0, self.active - 1)
        self.wake()


class Lane:
    """`ProviderQueue.semaphore()`가 돌려주는 손잡이. 동시 수가 바뀌면 새 손잡이가 같은 상태를 가리킨다."""

    def __init__(self, state: _LaneState, concurrency: int) -> None:
        self.state = state
        self.concurrency = concurrency

    @property
    def active(self) -> int:
        return self.state.active

    @property
    def waiting(self) -> int:
        return len(self.state.waiters)


class SlotTicket:
    """번호표 하나. `ProviderQueue.take()`로 받는 즉시 줄에 선다."""

    def __init__(self, key: LaneKey, state: _LaneState) -> None:
        self.key = key
        self._state = state
        self._fut: asyncio.Future[None] | None = None
        self._granted = False
        self._released = False
        self._llm_done = 0.0      # 끝난 구간의 합
        self._depth = 0           # 지금 진행 중인 slot() 호출 수
        self._since = 0.0         # depth가 0→1이 된 시각

    @property
    def llm_s(self) -> float:
        """이 자리를 쥔 채 slot() 안에서 보낸 시간(겹친 호출은 합집합, 진행 중인 구간 포함)."""
        if self._depth:
            return self._llm_done + (time.monotonic() - self._since)
        return self._llm_done

    def _enter_call(self) -> None:
        if self._depth == 0:
            self._since = time.monotonic()
        self._depth += 1

    def _exit_call(self) -> None:
        self._depth -= 1
        if self._depth == 0:
            self._llm_done += time.monotonic() - self._since

    @property
    def granted(self) -> bool:
        return self._granted and not self._released

    @property
    def position(self) -> int | None:
        """줄에서 몇 번째인가(1부터). 자리를 받았거나 줄에서 빠졌으면 None."""
        if self._granted or self._released:
            return None
        for i, t in enumerate(self._state.waiters):
            if t is self:
                return i + 1
        return None

    async def wait(self) -> None:
        """자리를 받을 때까지 기다린다. 기다리다 취소되면 줄에서 빠진다."""
        if self._granted:
            return
        if self._fut is None:   # take()가 루프 밖에서 불린 경우는 없지만 방어
            self._fut = asyncio.get_running_loop().create_future()
        try:
            await self._fut
        except asyncio.CancelledError:
            if self._granted:
                self.release()       # 자리를 받은 직후 취소됐으면 다음 사람에게 넘긴다
            else:
                self._leave()
            raise

    def _leave(self) -> None:
        self._released = True
        try:
            self._state.waiters.remove(self)
        except ValueError:
            pass
        # 앞사람이 빠지면서 자리가 날 수 있다(동시 수가 늘어난 직후 등).
        self._state.wake()

    def release(self) -> None:
        """자리를 돌려준다. 여러 번 불러도 된다. 줄에 서 있기만 했으면 줄에서 빠진다."""
        if self._released:
            return
        if not self._granted:
            if self._fut is not None and not self._fut.done():
                self._fut.cancel()
            self._leave()
            return
        self._released = True
        self._state.release_one()


# 지금 작업(태스크)이 쥐고 있는 자리: 줄 키 → 번호표
_HELD: contextvars.ContextVar[dict[LaneKey, SlotTicket] | None] = contextvars.ContextVar(
    "uou_held_slots", default=None)


class ProviderQueue:
    def __init__(self) -> None:
        # 줄 키 → (이벤트 루프, 상태, 손잡이)
        self._lanes: dict[LaneKey, tuple[asyncio.AbstractEventLoop, _LaneState, Lane]] = {}

    def semaphore(self, config: ProviderConfig) -> Lane:
        """이 설정이 쓰는 줄. 다른 루프(시험·재시작)면 새로 만들고, 동시 수가 바뀌면 한도만 고친다."""
        loop = asyncio.get_running_loop()
        key = lane_key(config)
        cur = self._lanes.get(key)
        if cur is None or cur[0] is not loop:
            state = _LaneState(config.concurrency)
            lane = Lane(state, config.concurrency)
            self._lanes[key] = (loop, state, lane)
            return lane
        _, state, lane = cur
        if lane.concurrency != config.concurrency:
            # 같은 서버를 가리키는 프로필의 동시 수가 다르면 가장 최근 설정을 따른다(이미 돌던 호출은 그대로 끝남).
            state.limit = config.concurrency
            state.wake()
            lane = Lane(state, config.concurrency)
            self._lanes[key] = (loop, state, lane)
        return lane

    lane = semaphore

    def take(self, config: ProviderConfig) -> SlotTicket:
        """번호표를 받아 줄에 선다. 빈자리가 있고 앞사람이 없으면 바로 자리를 받는다."""
        lane = self.semaphore(config)
        state = lane.state
        t = SlotTicket(lane_key(config), state)
        if state.active < state.limit and not state.waiters:
            state.active += 1
            t._granted = True
        else:
            t._fut = asyncio.get_running_loop().create_future()
            state.waiters.append(t)
        return t

    @staticmethod
    @contextmanager
    def holding(ticket: SlotTicket) -> Iterator[None]:
        """이 태스크(와 이후 만드는 자식 태스크)가 ticket의 자리를 쥐고 있다고 표시한다."""
        held = dict(_HELD.get() or {})
        held[ticket.key] = ticket
        token = _HELD.set(held)
        try:
            yield
        finally:
            try:
                _HELD.reset(token)
            except ValueError:   # 다른 컨텍스트에서 끝나는 경우 — 표시만 지운다
                cur = dict(_HELD.get() or {})
                cur.pop(ticket.key, None)
                _HELD.set(cur)

    @staticmethod
    def forget(ticket: SlotTicket) -> None:
        """쥐고 있다는 표시를 지운다(작업이 AI 단계를 일찍 끝내고 자리를 돌려줄 때)."""
        cur = _HELD.get()
        if cur and cur.get(ticket.key) is ticket:
            cur = dict(cur)
            cur.pop(ticket.key)
            _HELD.set(cur)

    @asynccontextmanager
    async def slot(self, config: ProviderConfig) -> AsyncIterator[None]:
        key = lane_key(config)
        held = (_HELD.get() or {}).get(key)
        if held is not None and held.granted:
            # 작업 관리자가 이미 쥔 자리 — 줄을 다시 서지 않는다. 안에서 보낸 시간을 AI 호출 시간으로 센다.
            held._enter_call()
            try:
                yield
            finally:
                held._exit_call()
            return
        ticket = self.take(config)
        try:
            await ticket.wait()
            yield
        finally:
            ticket.release()

    def reset(self) -> None:
        self._lanes.clear()


default_queue = ProviderQueue()
