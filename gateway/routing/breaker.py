"""Circuit breaker: stop calling a provider that keeps failing.

CLOSED  Normal. Calls go through and failures are counted. Enough failures open the breaker.
OPEN    No calls for a while.
TRIAL   After that pause, one call goes through. Success closes the breaker, failure starts a new pause.

Three keys for each provider:
  failures   how many failures in the current window
  open       exists while the breaker is not closed
  pause      exists while no call may go through
"""

import logging
import time
from collections.abc import Awaitable, Callable
from enum import Enum

from redis.exceptions import RedisError

from gateway.routing.breaker_store import BreakerStore, MemoryBreakerStore

log = logging.getLogger("gateway")

FORGET_SECONDS = 3600  # an open breaker is forgotten after an hour without any calls
REDIS_RETRY_SECONDS = 5  # after a Redis error, use memory for this long before trying Redis again


class State(Enum):
    CLOSED = "closed"
    OPEN = "open"
    TRIAL = "trial"


class CircuitBreaker:
    def __init__(
        self,
        shared: BreakerStore,
        max_failures: int = 5,
        window_seconds: float = 30,
        pause_seconds: float = 20,
    ):
        self._shared = shared
        self._local = MemoryBreakerStore()
        self._use_local_until = 0.0
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._pause_seconds = pause_seconds

    async def check(self, name: str) -> State:
        """Ask this before every call. Do not call the provider if the answer is OPEN."""

        async def check_in(store: BreakerStore) -> State:
            if not await store.exists(f"breaker:{name}:open"):
                return State.CLOSED
            # Only one caller can create the key, so only one gets the trial. It also starts the next pause,
            # which means that a trial that never reports back does not block the provider forever.
            is_first = await store.set(f"breaker:{name}:pause", self._pause_seconds, only_if_missing=True)
            return State.TRIAL if is_first else State.OPEN

        return await self._run(check_in)

    async def succeeded(self, name: str, state: State) -> None:
        """'state' is what check() returned for this call."""
        if state is State.CLOSED:
            return  # the normal case needs no write at all
        log.warning("breaker closed: %s", name)
        await self._run(
            lambda store: store.delete(f"breaker:{name}:open", f"breaker:{name}:pause", f"breaker:{name}:failures")
        )

    async def failed(self, name: str, state: State) -> None:
        async def count_in(store: BreakerStore) -> None:
            if state is State.CLOSED:
                failures = await store.count(f"breaker:{name}:failures", self._window_seconds)
                if failures < self._max_failures:
                    return
                if failures == self._max_failures:  # calls that were already running can add more failures
                    log.warning("breaker opened: %s failed %d times", name, failures)
            await store.set(f"breaker:{name}:open", FORGET_SECONDS)
            await store.set(f"breaker:{name}:pause", self._pause_seconds)

        await self._run(count_in)

    async def _run(self, action: Callable[[BreakerStore], Awaitable]):
        """Use Redis, or our own memory while Redis is down."""
        if time.monotonic() >= self._use_local_until:
            try:
                return await action(self._shared)
            except RedisError as error:
                log.warning("Redis is not available, the breaker uses memory: %s", type(error).__name__)
                self._use_local_until = time.monotonic() + REDIS_RETRY_SECONDS
        return await action(self._local)
