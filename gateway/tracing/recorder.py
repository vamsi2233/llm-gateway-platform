"""Step 8, second half: send traces to Redis in the background. A request never waits for this."""

import asyncio
import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from shared.trace import TRACE_STREAM, Trace

log = logging.getLogger("gateway")

MAX_WAITING = 10_000  # traces kept in memory while Redis is down
MAX_IN_REDIS = 100_000  # traces kept in Redis while the trace writer is down
BATCH = 100


class TraceRecorder:
    def __init__(self, redis: Redis):
        self._redis = redis
        self._waiting: asyncio.Queue[Trace] = asyncio.Queue(MAX_WAITING)
        self.dropped = 0

    def add(self, trace: Trace) -> None:
        """This is where the hot path ends. If there is no room, drop the trace instead of waiting."""
        try:
            self._waiting.put_nowait(trace)
        except asyncio.QueueFull:
            self.dropped += 1
            log.warning("trace queue is full, %d traces dropped so far", self.dropped)

    async def run(self) -> None:
        """Send traces for as long as the gateway runs."""
        while True:
            batch = [await self._waiting.get()]
            while len(batch) < BATCH and not self._waiting.empty():
                batch.append(self._waiting.get_nowait())
            while not await self._send(batch):
                await asyncio.sleep(1)
            for _ in batch:
                self._waiting.task_done()

    async def flush(self, seconds: float) -> None:
        """Before the gateway stops, give waiting traces a moment to leave."""
        try:
            await asyncio.wait_for(self._waiting.join(), seconds)
        except TimeoutError:
            log.warning("stopped with %d traces not sent", self._waiting.qsize())

    async def _send(self, batch: list[Trace]) -> bool:
        try:
            async with self._redis.pipeline(transaction=False) as steps:
                for trace in batch:
                    steps.xadd(TRACE_STREAM, {"trace": trace.to_json()}, maxlen=MAX_IN_REDIS, approximate=True)
                await steps.execute()
            return True
        except RedisError:
            return False
