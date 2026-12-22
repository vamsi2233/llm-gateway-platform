"""Keeps settings in memory, so that most requests need no database read."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from redis.exceptions import RedisError

from gateway.errors import GatewayError
from shared.db import DATABASE_IS_DOWN
from shared.redis import SETTINGS_CHANGED, connect_redis

log = logging.getLogger("gateway")

KEEP_SECONDS = 30
RETRY_SECONDS = 5  # while the database is down, try it again after this time


class MemoryCopy:
    def __init__(self):
        self._values: dict = {}  # key -> (when it was loaded, value)
        self._changed_at = 0.0

    async def get(self, key, load: Callable[[], Awaitable]):
        """Return the saved value, or load it again if it is older than 30 seconds or settings have changed."""
        now = time.monotonic()
        loaded_at, value = self._values.get(key, (None, None))
        if loaded_at is not None and loaded_at > max(now - KEEP_SECONDS, self._changed_at):
            return value
        try:
            async with asyncio.timeout(2):
                fresh = await load()
        except DATABASE_IS_DOWN:
            if loaded_at is None:
                raise GatewayError(503, "settings_unavailable", "settings cannot be loaded", "server_error") from None
            log.warning("the database is down, using old settings")
            self._values[key] = (now - KEEP_SECONDS + RETRY_SECONDS, value)
            return value
        if fresh is None:
            self._values.pop(key, None)  # do not remember wrong keys, or anyone could fill our memory
        else:
            self._values[key] = (now, fresh)
        return fresh

    def refresh(self) -> None:
        """Load everything again when it is next needed. Old values stay, in case the database is down."""
        self._changed_at = time.monotonic()


async def follow_changes(redis_url: str, copies: list[MemoryCopy]) -> None:
    """Wait for 'settings changed' messages. Runs in the background as long as the gateway does."""
    redis = connect_redis(redis_url, timeout_seconds=None)
    while True:
        try:
            async with redis.pubsub() as messages:
                await messages.subscribe(SETTINGS_CHANGED)
                # The first message confirms the subscription. Refresh then too: we may have missed a change.
                async for _ in messages.listen():
                    for copy in copies:
                        copy.refresh()
        except RedisError:
            await asyncio.sleep(1)
