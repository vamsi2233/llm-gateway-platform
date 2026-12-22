"""Where the circuit breaker keeps its state. Both versions do the same four things."""

import time
from abc import ABC, abstractmethod

from redis.asyncio import Redis


class BreakerStore(ABC):
    @abstractmethod
    async def exists(self, key: str) -> bool: ...

    @abstractmethod
    async def set(self, key: str, seconds: float, only_if_missing: bool = False) -> bool:
        """Save a key that disappears by itself. Returns False if it was already there and had to be missing."""

    @abstractmethod
    async def count(self, key: str, seconds: float) -> int:
        """Add one and return the total. The count starts again some seconds after the first one."""

    @abstractmethod
    async def delete(self, *keys: str) -> None: ...


class RedisBreakerStore(BreakerStore):
    """Shared by all gateway copies."""

    def __init__(self, redis: Redis):
        self._redis = redis

    async def exists(self, key: str) -> bool:
        return bool(await self._redis.exists(key))

    async def set(self, key: str, seconds: float, only_if_missing: bool = False) -> bool:
        return bool(await self._redis.set(key, 1, px=int(seconds * 1000), nx=only_if_missing))

    async def count(self, key: str, seconds: float) -> int:
        async with self._redis.pipeline(transaction=True) as both:  # both commands run as one step
            both.set(key, 0, px=int(seconds * 1000), nx=True)
            both.incr(key)
            _, total = await both.execute()
        return total

    async def delete(self, *keys: str) -> None:
        await self._redis.delete(*keys)


class MemoryBreakerStore(BreakerStore):
    """Used while Redis is down. Each gateway copy then has its own view."""

    def __init__(self):
        self._values: dict[str, tuple[int, float]] = {}  # key -> (number, when it disappears)

    async def exists(self, key: str) -> bool:
        return self._get(key) is not None

    async def set(self, key: str, seconds: float, only_if_missing: bool = False) -> bool:
        if only_if_missing and self._get(key) is not None:
            return False
        self._values[key] = (1, time.monotonic() + seconds)
        return True

    async def count(self, key: str, seconds: float) -> int:
        total, expires_at = self._get(key) or (0, time.monotonic() + seconds)
        self._values[key] = (total + 1, expires_at)
        return total + 1

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self._values.pop(key, None)

    def _get(self, key: str) -> tuple[int, float] | None:
        value = self._values.get(key)
        return value if value and value[1] > time.monotonic() else None
