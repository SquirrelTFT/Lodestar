"""Limits on what one visitor, or one runaway loop, can cost.

Everything here exists so that a page load stays cheap and a flood of page loads stays bounded:

* ``since_unix``       the "last N days" window, rounded down to the hour. The upstream cache is keyed by the exact query, so a
                       window that moved every second never matched a saved answer; now identical requests share one for an hour.
* ``UpstreamBudget``   a token bucket on calls that really leave this server. When it is empty the caller gets the same
                       "the Deadlock API is rate limiting" answer a real rate limit would give, instead of a stampede.
* ``BudgetedSource``   wraps the data source: identical calls made at the same moment share one answer.
* ``Gate``/``offload`` bounded concurrency, and heavy pure-Python work moved off the event loop so one big analysis cannot
                       freeze every other visitor.
* ``NegativeCache``    remembers that something just failed, so a retry loop does not hammer the API with the same failing call.

Settings (all optional; ``0`` switches a limit off):

* ``LODESTAR_UPSTREAM_PER_MIN``  calls to the Deadlock API per minute for the whole server (public mode 300, local mode off)
* ``LODESTAR_CPU_JOBS``          heavy computations running at once (default 2)
"""

from __future__ import annotations

import asyncio
import inspect
import math
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable

from deadlock_sdk import DeadlockError
from starlette.concurrency import run_in_threadpool

from .config import env_int, is_public

HOUR_S = 3600
DAY_S = 86400


def since_unix(days: int, now: float | None = None) -> int:
    """Start of a "last N days" window, rounded DOWN to the hour so that repeated requests ask the API the same question."""
    current = time.time() if now is None else now
    return int(current) // HOUR_S * HOUR_S - int(days) * DAY_S


# ---------------------------------------------------------------------- settings


def upstream_per_minute() -> int:
    return env_int("LODESTAR_UPSTREAM_PER_MIN", 300 if is_public() else 0, low=0, high=100_000)


# ---------------------------------------------------------------------- the upstream budget


class UpstreamBudget:
    """A token bucket: ``per_minute`` calls a minute, with a full minute's worth available at once."""

    def __init__(self, per_minute: int, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = max(1, int(per_minute))
        self._clock = clock
        self._tokens = float(self.per_minute)
        self._stamp = clock()
        self._lock = threading.Lock()
        self.spent = 0
        self.refused = 0

    @property
    def rate_per_s(self) -> float:
        return self.per_minute / 60.0

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(float(self.per_minute), self._tokens + (now - self._stamp) * self.rate_per_s)
        self._stamp = now

    def remaining(self) -> int:
        with self._lock:
            self._refill()
            return int(self._tokens)

    def take(self, cost: float = 1.0) -> None:
        """Spend one call, or raise the error a real upstream rate limit would."""
        with self._lock:
            self._refill()
            if self._tokens >= cost:
                self._tokens -= cost
                self.spent += 1
                return
            self.refused += 1
            wait = max(1, math.ceil((cost - self._tokens) / self.rate_per_s))
        raise DeadlockError(
            "This server has used its share of Deadlock API calls for the moment.",
            code="RATE_LIMITED",
            status=429,
            retry_after=float(wait),
        )


# ---------------------------------------------------------------------- the data source wrapper


class BudgetedSource:
    """Shares one answer between identical calls made at the same moment, and optionally charges each call to a budget.

    With the real SDK source the budget is charged where a request actually leaves this server (see
    ``SdkSource.attach_budget``), so a call answered from the SDK's own cache costs nothing and ``per_call`` stays False.
    For any other source, ``per_call=True`` charges every call.
    """

    def __init__(self, inner: Any, budget: UpstreamBudget | None = None, *, per_call: bool = False) -> None:
        self._inner = inner
        self._budget = budget
        self._per_call = per_call and budget is not None
        self._inflight: dict[Any, asyncio.Future[Any]] = {}
        self.coalesced = 0

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)  # AttributeError for an unknown name, as the inner source would raise
        if name.startswith("_") or name == "aclose" or not inspect.iscoroutinefunction(attr):
            return attr

        async def call(*args: Any, **kwargs: Any) -> Any:
            key = self._key(name, args, kwargs)
            if key is None:
                return await self._run(attr, args, kwargs)
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.ensure_future(self._run(attr, args, kwargs))
                self._inflight[key] = task
                task.add_done_callback(lambda done, k=key: self._finished(k, done))
            else:
                self.coalesced += 1
            return await asyncio.shield(task)

        return call

    @staticmethod
    def _key(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        try:
            key = (id(asyncio.get_running_loop()), name, args, tuple(sorted(kwargs.items())))
            hash(key)
        except TypeError:  # an argument that cannot be a key (a list, say): just make the call
            return None
        return key

    def _finished(self, key: Any, task: "asyncio.Future[Any]") -> None:
        if self._inflight.get(key) is task:
            del self._inflight[key]
        if not task.cancelled():
            task.exception()  # nobody may still be waiting; mark a failure as seen so it is not reported twice

    async def _run(self, attr: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        if self._per_call and self._budget is not None:
            self._budget.take()
        return await attr(*args, **kwargs)


# ---------------------------------------------------------------------- bounded concurrency


class Gate:
    """At most ``limit`` things at once, across every request. Safe if the server's event loop is ever replaced (as in tests)."""

    def __init__(self, limit: int) -> None:
        self.limit = max(1, int(limit))
        self._loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None

    def _current(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or loop is not self._loop:
            self._loop, self._semaphore = loop, asyncio.Semaphore(self.limit)
        return self._semaphore

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        async with self._current():
            yield


CPU_GATE = Gate(env_int("LODESTAR_CPU_JOBS", 2, low=1, high=16))


async def offload(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run slow, pure computation in a worker thread (at most a couple at once) so the server keeps answering other people."""
    async with CPU_GATE.slot():
        return await run_in_threadpool(func, *args, **kwargs)


# ---------------------------------------------------------------------- remembering a failure for a moment


class NegativeCache:
    """Keys that failed in the last ``ttl`` seconds. Bounded, so it cannot grow without limit."""

    def __init__(self, ttl: float = 60.0, max_entries: int = 512, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl = ttl
        self.max_entries = max_entries
        self._clock = clock
        self._until: dict[Any, float] = {}

    def hit(self, key: Any) -> bool:
        until = self._until.get(key)
        if until is None:
            return False
        if self._clock() >= until:
            del self._until[key]
            return False
        return True

    def add(self, key: Any) -> None:
        now = self._clock()
        if len(self._until) >= self.max_entries:
            for stale in [k for k, until in self._until.items() if until <= now]:
                del self._until[stale]
            while len(self._until) >= self.max_entries:
                del self._until[min(self._until, key=self._until.get)]  # type: ignore[arg-type]
        self._until[key] = now + self.ttl

    def clear(self) -> None:
        self._until.clear()


# ---------------------------------------------------------------------- building the source the app uses


def build_source(api_key: str | None) -> Any:
    """The data source for this process: the SDK, wrapped with the upstream budget when one is set."""
    from .source import SdkSource

    source = SdkSource(api_key=api_key)
    per_minute = upstream_per_minute()
    if per_minute <= 0:
        return source
    budget = UpstreamBudget(per_minute)
    counted_at_the_wire = source.attach_budget(budget)
    wrapped = BudgetedSource(source, budget, per_call=not counted_at_the_wire)
    wrapped.budget = budget  # type: ignore[attr-defined]
    return wrapped
