"""The same counters in this gateway's memory. Used while Redis is down.

There is no 'await' inside these methods, so nothing else can run in the middle of one. That makes each a single step.
"""

import time
from collections import defaultdict, deque

from gateway.limits.base import Amount, Budget, HoldResult, LimitStore
from gateway.limits.redis_store import HOLD_SECONDS


class MemoryLimitStore(LimitStore):
    def __init__(self):
        self._requests = defaultdict(deque)  # key -> times of its requests in the last minute
        self._used: dict[str, Amount] = {}
        self._holds = defaultdict(dict)  # scope -> request id -> (when it ends, estimate)

    async def take_request(self, key: str, limit: int) -> float:
        now = time.monotonic()
        times = self._requests[key]
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) < limit:
            times.append(now)
            return 0
        return times[0] + 60 - now

    async def start(self, scope: str, used: Amount) -> None:
        self._used.setdefault(scope, used)

    async def hold(self, scope: str, request_id: str, estimate: Amount, budget: Budget) -> HoldResult:
        if scope not in self._used:
            return HoldResult.UNKNOWN
        now = time.monotonic()
        running = {id: hold for id, hold in self._holds[scope].items() if hold[0] > now}
        self._holds[scope] = running
        tokens = self._used[scope].tokens + sum(held.tokens for _, held in running.values())
        micro_inr = self._used[scope].micro_inr + sum(held.micro_inr for _, held in running.values())
        if budget.tokens is not None and tokens >= budget.tokens:
            return HoldResult.NO_TOKENS
        if budget.micro_inr is not None and micro_inr >= budget.micro_inr:
            return HoldResult.NO_MONEY
        running[request_id] = (now + HOLD_SECONDS, estimate)
        return HoldResult.OK

    async def settle(self, scope: str, request_id: str, real: Amount) -> bool:
        self._holds[scope].pop(request_id, None)
        if scope not in self._used:
            return False
        used = self._used[scope]
        self._used[scope] = Amount(used.tokens + real.tokens, used.micro_inr + real.micro_inr)
        return True
