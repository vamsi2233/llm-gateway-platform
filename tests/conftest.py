"""Starts two fake providers and the real gateway, on a fresh test database."""

import asyncio
import json
import os
import socket
import threading
import time
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest
import uvicorn
from openai import OpenAI
from redis import Redis

from shared.redis import connect_redis
from shared.trace import Trace

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://tomato:tomato@localhost:5432/tomato_test")
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")  # tests empty this Redis database
ROOT = Path(__file__).parent.parent


def start_server(app) -> str:
    """Run an app in a background thread and return its address."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return f"http://127.0.0.1:{port}"
        time.sleep(0.05)
    raise RuntimeError("the server did not start")


def run_sql(work):
    async def run():
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            return await work(pool)

    return asyncio.run(run())


async def prepare_database(providers_file: str) -> str:
    from control_api.teams.create import CacheSettings, create_team
    from scripts.sync_providers import sync_providers

    server, name = DATABASE_URL.rsplit("/", 1)
    assert name.endswith("_test"), "tests delete the database, so its name must end with _test"
    admin = await asyncpg.connect(f"{server}/postgres")
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{name}"')
    await admin.close()

    async with asyncpg.create_pool(DATABASE_URL) as pool:
        for file in ("schema.sql", "changes.sql"):
            await pool.execute((ROOT / "db" / file).read_text())
        await sync_providers(pool, providers_file)
        return await create_team(pool, "test-team", cache=CacheSettings(enabled=False))


@pytest.fixture(scope="session")
def gateway(tmp_path_factory):
    """The address of a running gateway, and a valid key."""
    from tests import fake_provider

    provider_url = start_server(fake_provider.app)
    providers = json.loads((ROOT / "config/providers.fake.json").read_text())
    for name, provider in providers["providers"].items():
        provider["base_url"] = f"{provider_url}/{name}/v1"
    providers_file = tmp_path_factory.mktemp("config") / "providers.json"
    providers_file.write_text(json.dumps(providers))

    os.environ.update(
        DATABASE_URL=DATABASE_URL,
        REDIS_URL=REDIS_URL,
        FAKE_PROVIDER_KEY="fake",
        FIRST_TEXT_SECONDS="1",
        NEXT_TEXT_SECONDS="1",
        FULL_ANSWER_SECONDS="1",
        EVAL_HOOKS="true",
        ADMIN_PASSWORD="test-password",
    )
    key = asyncio.run(prepare_database(str(providers_file)))

    from gateway.main import app

    return start_server(app), key


@pytest.fixture(autouse=True)
def clean_start():
    """No broken providers and no open breakers left over from the test before."""
    from tests import fake_provider

    fake_provider.broken.clear()
    fake_provider.received.clear()
    fake_provider.replies.clear()
    with Redis.from_url(REDIS_URL) as redis:
        redis.flushdb()


@pytest.fixture(scope="session")
def control_url(gateway):
    """The address of a running control API. All tests share it, because one app can't run twice."""
    from control_api.main import app

    return start_server(app)


@pytest.fixture
def visitor(control_url):
    with httpx.Client(base_url=control_url) as client:
        yield client


@pytest.fixture
def admin(visitor):
    assert visitor.post("/api/login", json={"password": "test-password"}).status_code == 200
    return visitor


@pytest.fixture
def new_client(gateway):
    """Create a team with its own settings, and return an OpenAI client that uses its key.

    The cache is off unless a test turns it on, so that a repeated question really reaches the fake provider.
    """

    def create(**settings) -> OpenAI:
        async def create_team_in_database() -> str:
            from control_api.teams.create import CacheSettings, create_team

            all_settings = {"cache": CacheSettings(enabled=False), **settings}
            async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
                return await create_team(pool, f"team-{uuid.uuid4()}", **all_settings)

        return OpenAI(base_url=f"{gateway[0]}/v1", api_key=asyncio.run(create_team_in_database()), max_retries=0)

    return create


@pytest.fixture
def saved_trace(gateway):
    """Do what the trace writer does, then return one trace from Postgres."""

    def find(request_id: str) -> asyncpg.Record:
        async def write_and_find():
            from trace_writer import main as writer

            redis = connect_redis(REDIS_URL, timeout_seconds=None)
            async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
                await writer.create_group(redis)
                for _ in range(20):
                    entries = await writer.read_batch(redis, "test", wait_ms=100)
                    await writer.save_batch(pool, [Trace.from_json(fields["trace"]) for _, fields in entries])
                    row = await pool.fetchrow("SELECT * FROM traces WHERE request_id = $1", request_id)
                    if row:
                        attempts = await pool.fetch(
                            "SELECT outcome FROM provider_attempts WHERE request_id = $1 ORDER BY attempt", request_id
                        )
                        return row, [attempt["outcome"] for attempt in attempts]
            pytest.fail("the trace was not saved")

        return asyncio.run(write_and_find())

    return find


@pytest.fixture
def client(gateway) -> OpenAI:
    """The official OpenAI client, pointed at our gateway."""
    url, key = gateway
    return OpenAI(base_url=f"{url}/v1", api_key=key, max_retries=0)
