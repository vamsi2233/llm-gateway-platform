"""Part 5: saved prompts, with versions that can be promoted and rolled back."""

import asyncio
import uuid

import asyncpg
import openai
import pytest

from control_api.prompts.versions import promote, save_version
from shared.prompts import fill, find_variables
from shared.redis import connect_redis
from tests import fake_provider
from tests.conftest import DATABASE_URL, REDIS_URL
from tests.test_chat import ask


def in_control_api(action):
    async def run():
        redis = connect_redis(REDIS_URL)
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            result = await action(pool, redis)
        await redis.aclose()
        return result

    return asyncio.run(run())


@pytest.fixture
def prompt():
    """A prompt with two versions. The first one is in production."""
    name = f"greeting-{uuid.uuid4()}"

    async def create(pool, redis):
        assert await save_version(pool, name, "Say hello to {{name}}") == 1
        assert await save_version(pool, name, "Say good morning to {{ name }}") == 2
        assert await promote(pool, redis, name, 1)

    in_control_api(create)
    return name


def send(client, prompt, messages=()):
    client.chat.completions.create(model="auto", messages=list(messages), extra_body={"prompt": prompt})
    return fake_provider.received[-1]


def test_prompt_alone_becomes_the_question(client, prompt):
    sent = send(client, {"name": prompt, "variables": {"name": "Asha"}})
    assert sent["messages"] == [{"role": "user", "content": "Say hello to Asha"}]
    assert "prompt" not in sent


def test_prompt_with_messages_becomes_the_instructions(client, prompt):
    sent = send(client, {"name": prompt, "version": 2, "variables": {"name": "Asha"}}, ask("hi"))
    assert sent["messages"] == [{"role": "system", "content": "Say good morning to Asha"}, *ask("hi")]


def test_promote_and_roll_back_take_effect_quickly(client, prompt, saved_trace):
    def current() -> str:
        return send(client, {"name": prompt, "variables": {"name": "A"}})["messages"][0]["content"]

    async def wait_until(expected):
        for _ in range(40):
            if await asyncio.to_thread(current) == expected:
                return
            await asyncio.sleep(0.05)
        pytest.fail("the change did not arrive")

    assert current() == "Say hello to A"
    for version, expected in ((2, "Say good morning to A"), (1, "Say hello to A")):
        in_control_api(lambda pool, redis, version=version: promote(pool, redis, prompt, version))
        asyncio.run(wait_until(expected))


def test_trace_knows_the_prompt_version(client, prompt, saved_trace):
    reply = client.chat.completions.with_raw_response.create(
        model="auto", messages=[], extra_body={"prompt": {"name": prompt, "variables": {"name": "A"}}}
    )
    assert saved_trace(reply.headers["x-request-id"])[0]["prompt_version_id"] is not None


@pytest.mark.parametrize(
    "change, status, code",
    [
        ({"variables": {}}, 400, "missing_variables"),
        ({"version": 9}, 404, "prompt_not_found"),
        ({"name": "nothing"}, 404, "prompt_not_found"),
        ({"version": "one"}, 400, "invalid_prompt"),
        ({"name": None}, 400, "invalid_prompt"),
    ],
)
def test_wrong_prompt_requests_are_refused(client, prompt, change, status, code):
    with pytest.raises(openai.APIStatusError) as caught:
        send(client, {"name": prompt, "variables": {"name": "A"}, **change})
    assert (caught.value.status_code, caught.value.code) == (status, code)


def test_unknown_version_cannot_be_promoted(prompt):
    assert in_control_api(lambda pool, redis: promote(pool, redis, prompt, 9)) is False


def test_a_value_is_never_filled_again():
    assert fill("{{a}} and {{ b }}", {"a": "{{b}}", "b": 2}) == "{{b}} and 2"
    assert find_variables("{{b}} {{ a }} {{b}} {c}") == ["a", "b"]
