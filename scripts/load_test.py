"""Measure how much time the gateway adds with 50 streams open. deploy/README.md shows how to run it.

It needs the fake provider, so it costs nothing and no provider can slow it down. The time comes from our own
traces: 'overhead_ms' is the whole request without the waiting for the provider and for the client.
"""

import asyncio
import os
import random
import time
from dataclasses import dataclass, field

import asyncpg
import httpx

from control_api.teams.create import CacheSettings, create_team
from shared.config import load_config
from shared.db import connect

STREAMS = 50
STEADY_SECONDS = 20
BURSTS = 5
TARGET_MS = 50

ACTIONS = ["cancel", "change", "track", "return", "repeat", "rate", "share", "gift", "split", "schedule"]
THINGS = ["order", "pizza", "biryani", "coupon", "address", "wallet", "refund", "invoice", "table", "delivery"]

CASES = {
    "No cache": {"cache": CacheSettings(enabled=False)},
    "Cache, new questions": {},
    "Cache and blocked topics, new questions": {"blocked_topics": ["politics"]},
}


@dataclass
class Result:
    """What the clients saw."""

    first_text_ms: list[float] = field(default_factory=list)
    failed: int = 0


def team_name(load: str) -> str:
    return f"load-{load}-{random.randint(1, 1_000_000)}"  # names must be unique, and the test can run again


def new_question() -> str:
    return f"How do I {random.choice(ACTIONS)} my {random.choice(THINGS)} number {random.randint(1, 1_000_000)}?"


async def read_stream(client: httpx.AsyncClient, key: str, result: Result) -> None:
    """Ask one question and read the whole answer, like a chat app does."""
    body = {"model": "auto", "stream": True, "messages": [{"role": "user", "content": new_question()}]}
    started, first_text_ms, is_complete = time.perf_counter(), None, False
    try:
        async with client.stream(
            "POST", "/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"}
        ) as reply:
            async for line in reply.aiter_lines():
                if first_text_ms is None and '"content": "' in line and '"content": ""' not in line:
                    first_text_ms = (time.perf_counter() - started) * 1000
                is_complete = is_complete or line == "data: [DONE]"
    except httpx.HTTPError:
        pass
    if is_complete and first_text_ms is not None:
        result.first_text_ms.append(first_text_ms)
    else:
        result.failed += 1


async def steady(client: httpx.AsyncClient, key: str) -> Result:
    """50 people who each ask a new question as soon as they have read the last answer."""
    result, end = Result(), time.perf_counter() + STEADY_SECONDS

    async def person() -> None:
        await asyncio.sleep(random.uniform(0, 3))  # people do not all start at the same moment
        while time.perf_counter() < end:
            await read_stream(client, key, result)

    await asyncio.gather(*(person() for _ in range(STREAMS)))
    return result


async def bursts(client: httpx.AsyncClient, key: str) -> Result:
    """The worst case: 50 questions in the same instant, a few times."""
    result = Result()
    for _ in range(BURSTS):
        await asyncio.gather(*(read_stream(client, key, result) for _ in range(STREAMS)))
    return result


async def overhead(pool: asyncpg.Pool, team: str, requests: int) -> asyncpg.Record:
    """The gateway's own time, from the traces. They are saved in the background, so wait for the last one."""
    for _ in range(100):
        row = await pool.fetchrow(
            """
            SELECT count(*) AS requests,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY overhead_ms) AS p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY overhead_ms) AS p95
            FROM traces JOIN teams ON teams.id = traces.team_id WHERE teams.name = $1
            """,
            team,
        )
        if row["requests"] >= requests:
            break
        await asyncio.sleep(0.2)
    return row


async def main() -> None:
    config = load_config()
    if "fake" not in os.environ.get("PROVIDERS_FILE", ""):
        raise SystemExit("this test sends hundreds of requests, so run it with the fake provider only")
    pool = await connect(config.database_url)
    limits = httpx.Limits(max_connections=STREAMS * 2)
    async with httpx.AsyncClient(base_url=config.gateway_url, timeout=60, limits=limits) as client:
        await warm_up(pool, client)
        print(f"{STREAMS} streams at once, {os.cpu_count()} CPUs. Times in ms. Target: p95 under {TARGET_MS}.\n")
        print(f"{'':42}{'load':14}{'requests':>9}{'failed':>8}{'first text p50':>16}{'added p50':>11}{'added p95':>11}")
        for name, settings in CASES.items():
            for load in (steady, bursts):
                team = team_name(load.__name__)
                key = await create_team(pool, team, rpm=1_000_000, **settings)
                result = await load(client, key)
                requests = len(result.first_text_ms) + result.failed
                row = await overhead(pool, team, requests)
                first_text = sorted(result.first_text_ms)[len(result.first_text_ms) // 2] if result.first_text_ms else 0
                print(
                    f"{name:42}{load.__name__:14}{requests:9}{result.failed:8}"
                    f"{first_text:16.0f}{row['p50']:11.0f}{row['p95']:11.0f}"
                    f"   {'ok' if row['p95'] < TARGET_MS and not result.failed else 'over the target'}",
                    flush=True,
                )
    await pool.close()


async def warm_up(pool: asyncpg.Pool, client: httpx.AsyncClient) -> None:
    """Wait until the gateway is ready. Its first requests open connections, so they are not measured."""
    for _ in range(60):
        try:
            await client.get("/healthz")
            break
        except httpx.HTTPError:
            await asyncio.sleep(1)
    key = await create_team(pool, team_name("warm-up"), rpm=1_000_000)
    await asyncio.gather(*(read_stream(client, key, Result()) for _ in range(STREAMS)))


if __name__ == "__main__":
    asyncio.run(main())
