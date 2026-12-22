"""Use Redis while it works, and this gateway's own memory while it does not."""

import logging
import time
from collections.abc import Awaitable, Callable

from redis.exceptions import RedisError

log = logging.getLogger("gateway")

RETRY_SECONDS = 5  # after a Redis error, use memory for this long before trying Redis again


class WithBackup[Store]:
    """Holds two versions of the same store: one shared by all gateway copies, and one in memory."""

    def __init__(self, shared: Store, local: Store):
        self._shared = shared
        self._local = local
        self._use_local_until = 0.0

    async def run(self, action: Callable[[Store], Awaitable]):
        """Run an action on the shared store. If Redis has a problem, run it on the local one instead."""
        if time.monotonic() >= self._use_local_until:
            try:
                return await action(self._shared)
            except RedisError as error:
                log.warning("Redis is not available, using memory: %s", type(error).__name__)
                self._use_local_until = time.monotonic() + RETRY_SECONDS
        return await action(self._local)
