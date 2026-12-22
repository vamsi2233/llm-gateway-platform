"""Starts two fake providers and the real gateway, on a fresh test database."""

import asyncio
import json
import os
import socket
import threading
import time
from pathlib import Path

import asyncpg
import pytest
import uvicorn
from openai import OpenAI
from redis import Redis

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


async def prepare_database(providers_file: str) -> str:
    from control_api.teams import create_team
    from scripts.sync_providers import sync_providers

    server, name = DATABASE_URL.rsplit("/", 1)
    assert name.endswith("_test"), "tests delete the database, so its name must end with _test"
    admin = await asyncpg.connect(f"{server}/postgres")
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{name}"')
    await admin.close()

    async with asyncpg.create_pool(DATABASE_URL) as pool:
        await pool.execute((ROOT / "db/schema.sql").read_text())
        await sync_providers(pool, providers_file)
        return await create_team(pool, "test-team")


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
    with Redis.from_url(REDIS_URL) as redis:
        redis.flushdb()


@pytest.fixture
def client(gateway) -> OpenAI:
    """The official OpenAI client, pointed at our gateway."""
    url, key = gateway
    return OpenAI(base_url=f"{url}/v1", api_key=key, max_retries=0)
