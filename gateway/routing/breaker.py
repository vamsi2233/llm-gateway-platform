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
from enum import Enum

from gateway.redis_backup import WithBackup
from gateway.routing.breaker_store import BreakerStore, MemoryBreakerStore

log = logging.getLogger("gateway")

FORGET_SECONDS = 3600  # an open breaker is forgotten after an hour without any calls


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
        self._store = WithBackup(shared, MemoryBreakerStore())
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

        return await self._store.run(check_in)

    async def succeeded(self, name: str, state: State) -> None:
        """'state' is what check() returned for this call."""
        if state is State.CLOSED:
            return  # the normal case needs no write at all
        log.warning("breaker closed: %s", name)
        await self._store.run(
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

        await self._store.run(count_in)
