"""Settings stay in memory, change without a restart, and survive a database outage."""

import asyncio
import time

import asyncpg
import openai
import pytest

from gateway.errors import GatewayError
from gateway.settings.memory_copy import MemoryCopy
from shared.keys import hash_key
from shared.redis import announce_settings_change, connect_redis
from tests.conftest import DATABASE_URL, REDIS_URL
from tests.test_chat import ask


def test_value_is_loaded_once_until_settings_change():
    async def test():
        loads = []

        async def load():
            loads.append(1)
            return len(loads)

        copy = MemoryCopy()
        assert [await copy.get("k", load) for _ in range(3)] == [1, 1, 1]
        copy.refresh()
        assert await copy.get("k", load) == 2

    asyncio.run(test())


def test_old_value_is_used_while_the_database_is_down():
    async def test():
        async def load():
            return "old"

        async def fail():
            raise OSError

        copy = MemoryCopy()
        await copy.get("k", load)
        copy.refresh()
        assert await copy.get("k", fail) == "old"
        with pytest.raises(GatewayError) as caught:
            await copy.get("never loaded", fail)
        assert caught.value.status == 503

    asyncio.run(test())


def test_a_change_applies_without_a_restart(new_client):
    client = new_client()
    client.chat.completions.create(model="auto", messages=ask("hi"))

    async def revoke():
        connection = await asyncpg.connect(DATABASE_URL)
        await connection.execute("UPDATE api_keys SET revoked_at = now() WHERE key_hash = $1", hash_key(client.api_key))
        await connection.close()
        redis = connect_redis(REDIS_URL)
        await announce_settings_change(redis)
        await redis.aclose()

    asyncio.run(revoke())
    time.sleep(0.2)
    with pytest.raises(openai.AuthenticationError):
        client.chat.completions.create(model="auto", messages=ask("hi"))
