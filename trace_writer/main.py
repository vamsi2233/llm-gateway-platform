"""Moves traces from Redis to Postgres, and cleans up old data once an hour.

Start it with: python -m trace_writer.main

A trace is removed from Redis only after it is saved. If this program stops in between, the trace is read again
later, and Postgres ignores a request ID that it already has. So nothing is lost and nothing is counted twice.
"""

import asyncio
import json
import logging
import socket
import time
from datetime import datetime
from decimal import Decimal

import asyncpg
from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError

from shared.config import load_config
from shared.db import DATABASE_IS_DOWN, connect
from shared.redis import connect_redis
from shared.trace import TRACE_STREAM, Trace

log = logging.getLogger("trace_writer")

GROUP = "trace-writers"  # Redis gives each trace to one member of this group
BATCH = 200
ABANDONED_MS = 60_000  # a trace that another writer took this long ago, and never finished, is taken over
CLEAN_UP_SECONDS = 3600
KEEP_TEXT_DAYS = 7

TRACE_COLUMNS = [name for name in Trace.__dataclass_fields__ if name != "attempts"]
INSERT_TRACE = f"""
    INSERT INTO traces ({", ".join(TRACE_COLUMNS)})
    VALUES ({", ".join(f"${number}" for number in range(1, len(TRACE_COLUMNS) + 1))})
    ON CONFLICT (request_id) DO NOTHING
"""
INSERT_ATTEMPT = """
    INSERT INTO provider_attempts (request_id, attempt, model_id, outcome, latency_ms) VALUES ($1, $2, $3, $4, $5)
    ON CONFLICT DO NOTHING
"""


async def read_batch(redis: Redis, name: str, wait_ms: int = 5000) -> list[tuple[str, dict]]:
    """Abandoned traces first, then new ones."""
    _, abandoned, _ = await redis.xautoclaim(TRACE_STREAM, GROUP, name, ABANDONED_MS, count=BATCH)
    if abandoned:
        return abandoned
    reply = await redis.xreadgroup(GROUP, name, {TRACE_STREAM: ">"}, count=BATCH, block=wait_ms)
    return reply[0][1] if reply else []


async def save(pool: asyncpg.Pool, traces: list[Trace]) -> None:
    """Save them all, or none."""
    async with pool.acquire() as connection, connection.transaction():
        await connection.executemany(INSERT_TRACE, [_to_row(trace) for trace in traces])
        await connection.executemany(
            INSERT_ATTEMPT,
            [
                (trace.request_id, number, attempt.model_id, attempt.outcome, attempt.latency_ms)
                for trace in traces
                for number, attempt in enumerate(trace.attempts, start=1)
            ],
        )


async def save_batch(pool: asyncpg.Pool, traces: list[Trace]) -> None:
    """Keep trying while Postgres is down. If one trace is broken, save the others without it."""
    while True:
        try:
            return await save(pool, traces)
        except (ValueError, asyncpg.DataError, asyncpg.IntegrityConstraintViolationError) as error:
            if len(traces) == 1:
                return log.error("trace %s cannot be saved: %r", traces[0].request_id, error)
            for trace in traces:
                await save_batch(pool, [trace])
            return None
        except DATABASE_IS_DOWN:
            log.warning("the database is down, trying again")
            await asyncio.sleep(1)


async def clean_up(pool: asyncpg.Pool) -> None:
    """Remove the text of old traces but keep their numbers, and remove expired cache entries."""
    await pool.execute(
        """
        UPDATE traces SET request = NULL, response = NULL
        WHERE created_at < now() - make_interval(days => $1) AND request IS NOT NULL
        """,
        KEEP_TEXT_DAYS,
    )
    await pool.execute("DELETE FROM cache_entries WHERE expires_at < now()")


async def create_group(redis: Redis) -> None:
    try:
        await redis.xgroup_create(TRACE_STREAM, GROUP, id="0", mkstream=True)
    except ResponseError as error:
        if "BUSYGROUP" not in str(error):  # that one only means that the group already exists
            raise


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config()
    pool = await connect(config.database_url)
    redis = connect_redis(config.redis_url, timeout_seconds=None)
    name = socket.gethostname()
    next_clean_up = 0.0
    log.info("trace writer started")

    while True:
        try:
            await create_group(redis)
            while True:
                if time.monotonic() >= next_clean_up:
                    next_clean_up = time.monotonic() + CLEAN_UP_SECONDS
                    await clean_up(pool)
                entries = await read_batch(redis, name)
                if entries:
                    await save_batch(pool, [Trace.from_json(fields["trace"]) for _, fields in entries])
                    ids = [id for id, _ in entries]
                    await redis.xack(TRACE_STREAM, GROUP, *ids)
                    await redis.xdel(TRACE_STREAM, *ids)
        except (RedisError, *DATABASE_IS_DOWN) as error:
            log.warning("trying again in a second: %s", type(error).__name__)
            await asyncio.sleep(1)


def _to_row(trace: Trace) -> list:
    changes = {
        "created_at": datetime.fromisoformat(trace.created_at),
        "cost_inr": Decimal(trace.cost_inr),
        "check_inr": Decimal(trace.check_inr),
        "saved_inr": Decimal(trace.saved_inr),
        "request": json.dumps(trace.request) if trace.request is not None else None,
        "response": json.dumps(trace.response) if trace.response is not None else None,
    }
    return [changes.get(name, getattr(trace, name)) for name in TRACE_COLUMNS]


if __name__ == "__main__":
    asyncio.run(main())
