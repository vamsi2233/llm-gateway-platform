"""Part 3: requests per minute and budgets. First the counters alone, then through the gateway."""

import asyncio
import time

import asyncpg
import openai
import pytest

from gateway.limits.base import Amount, Budget, HoldResult
from gateway.limits.limiter import Limiter, to_micro
from gateway.limits.memory_store import MemoryLimitStore
from gateway.limits.redis_store import RedisLimitStore
from gateway.settings.team_settings import Team
from shared.redis import connect_redis
from tests import fake_provider
from tests.conftest import DATABASE_URL, REDIS_URL
from tests.test_chat import ask

ONE_CALL_INR = (10 * 0.10 + 5 * 0.40) * 90 / 1_000_000  # the fake provider's tokens and prices, at ₹90 for a dollar


@pytest.fixture(params=["redis", "memory"])
def run(request):
    def run_test(test):
        async def with_store():
            redis = connect_redis(REDIS_URL)
            await test(RedisLimitStore(redis) if request.param == "redis" else MemoryLimitStore())
            await redis.aclose()

        asyncio.run(with_store())

    return run_test


def test_requests_per_minute(run):
    async def test(store):
        waits = await asyncio.gather(*[store.take_request("key", 5) for _ in range(8)])
        assert sorted(waits)[:5] == [0] * 5
        assert all(59 < wait <= 60 for wait in sorted(waits)[5:])
        assert await store.take_request("another key", 5) == 0

    run(test)


def test_budget_counts_running_calls_and_real_costs(run):
    async def test(store):
        budget = Budget(tokens=100)
        assert await store.hold("s", "a", Amount(60, 1), budget) is HoldResult.UNKNOWN
        await store.start("s", Amount(0, 0))
        assert await store.hold("s", "a", Amount(60, 1), budget) is HoldResult.OK
        assert await store.hold("s", "b", Amount(60, 1), budget) is HoldResult.OK  # 60 held, so some is left
        assert await store.hold("s", "c", Amount(60, 1), budget) is HoldResult.NO_TOKENS
        assert await store.settle("s", "a", Amount(10, 1))
        assert await store.settle("s", "b", Amount(10, 1))
        assert await store.hold("s", "c", Amount(60, 1), budget) is HoldResult.OK  # only 20 were really used
        await store.settle("s", "c", Amount(80, 1))
        assert await store.hold("s", "d", Amount(1, 1), budget) is HoldResult.NO_TOKENS

    run(test)


def test_money_budget_and_no_budget(run):
    async def test(store):
        await store.start("s", Amount(0, 999))
        assert await store.hold("s", "a", Amount(1, 0), Budget(micro_inr=1000)) is HoldResult.OK
        assert await store.settle("s", "a", Amount(1, 1))
        assert await store.hold("s", "b", Amount(1, 0), Budget(micro_inr=1000)) is HoldResult.NO_MONEY
        assert await store.hold("s", "b", Amount(1, 0), Budget()) is HoldResult.OK
        assert await store.hold("s", "c", Amount(1, 0), Budget(tokens=0)) is HoldResult.NO_TOKENS

    run(test)


def test_starting_again_does_not_erase_usage(run):
    async def test(store):
        await store.start("s", Amount(5, 5))
        await store.start("s", Amount(0, 0))
        assert await store.hold("s", "a", Amount(1, 1), Budget(tokens=5)) is HoldResult.NO_TOKENS

    run(test)


def test_rate_limit_gives_a_clear_429(new_client):
    client = new_client(rpm=3)
    for _ in range(3):
        client.chat.completions.create(model="auto", messages=ask("hi"))
    with pytest.raises(openai.RateLimitError) as caught:
        client.chat.completions.create(model="auto", messages=ask("hi"))
    assert caught.value.code == "rate_limit_exceeded"
    assert "3 requests per minute" in caught.value.message
    assert 0 < int(caught.value.response.headers["retry-after"]) <= 60


@pytest.mark.parametrize("stream", [False, True])
def test_money_budget_stops_at_the_right_call(new_client, stream):
    client = new_client(monthly_inr=round(ONE_CALL_INR * 2.5, 6))
    for _ in range(3):  # after two calls there is still something left, so a third one is allowed
        reply = client.chat.completions.create(model="auto", messages=ask("hi"), stream=stream)
        if stream:
            list(reply)
    fake_provider.received.clear()
    with pytest.raises(openai.RateLimitError) as caught:
        client.chat.completions.create(model="auto", messages=ask("hi"), stream=stream)
    assert caught.value.code == "cost_budget_exceeded"
    assert not fake_provider.received, "a refused call must not reach a provider"


def test_token_budget_and_zero_budget(new_client):
    client = new_client(monthly_tokens=15)
    client.chat.completions.create(model="auto", messages=ask("hi"))
    with pytest.raises(openai.RateLimitError, match="token budget"):
        client.chat.completions.create(model="auto", messages=ask("hi"))
    with pytest.raises(openai.RateLimitError):
        new_client(monthly_inr=0).chat.completions.create(model="auto", messages=ask("hi"))


def test_failed_calls_cost_nothing(new_client):
    client = new_client(monthly_tokens=1)
    fake_provider.broken.update({"fake": "fail 500", "fake-backup": "fail 500"})
    for _ in range(2):
        with pytest.raises(openai.InternalServerError):
            client.chat.completions.create(model="auto", messages=ask("hi"))
    fake_provider.broken.clear()
    client.chat.completions.create(model="auto", messages=ask("hi"))


def test_client_that_leaves_pays_an_estimate(new_client, saved_trace):
    client = new_client(monthly_tokens=3)
    reply = client.chat.completions.with_raw_response.create(model="auto", messages=ask("slow"), stream=True)
    pieces = iter(reply.parse())
    next(pieces), next(pieces)
    reply.http_response.close()
    row, _ = saved_trace(reply.headers["x-request-id"])
    assert (row["status_code"], row["error_code"], row["tokens_estimated"]) == (499, "client_left", True)
    assert row["output_tokens"] > 0
    with pytest.raises(openai.RateLimitError):
        client.chat.completions.create(model="auto", messages=ask("hi"))


def test_usage_is_loaded_from_traces_when_redis_lost_it_and_when_redis_is_down(new_client, saved_trace):
    client = new_client(monthly_tokens=100)
    reply = client.chat.completions.with_raw_response.create(model="auto", messages=ask("hi"))
    row, _ = saved_trace(reply.headers["x-request-id"])
    team = Team(row["team_id"], "team", 1, 60, (), monthly_tokens=15)

    async def check(redis_url):
        redis = connect_redis(redis_url)
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            await connect_redis(REDIS_URL).flushdb()
            limiter = Limiter(RedisLimitStore(redis), pool)
            with pytest.raises(Exception, match="token budget is used up"):
                await limiter.hold_budget(team, "request", Amount(1, 1))
        await redis.aclose()

    asyncio.run(check(REDIS_URL))
    asyncio.run(check("redis://localhost:1/0"))


def test_platform_budget_covers_all_teams():
    async def test():
        redis = connect_redis(REDIS_URL)
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            limiter = Limiter(RedisLimitStore(redis), pool, platform_daily_inr=1000)
            # IDs that no other test uses, so that these teams have no earlier traces.
            first, second = Team(10**6, "a", 1, 60, ()), Team(10**6 + 1, "b", 2, 60, (), monthly_tokens=5)
            await limiter.hold_budget(first, "1", Amount(1, 1))
            await limiter.settle(first, "1", Amount(1, to_micro(600)))
            await limiter.add_platform_cost("1", Amount(1, to_micro(400)))
            for request_id in "234":
                with pytest.raises(Exception, match="platform's daily budget"):
                    await limiter.hold_budget(second, request_id, Amount(5, 1))
        await redis.aclose()

    asyncio.run(test())


def test_limits_do_not_slow_down_when_redis_is_down():
    async def test():
        redis = connect_redis("redis://localhost:1/0")
        limiter = Limiter(RedisLimitStore(redis), pool=None)
        team = Team(1, "a", 1, 3, ())
        start = time.perf_counter()
        for _ in range(3):
            await limiter.check_rate(team)
        with pytest.raises(Exception, match="3 requests per minute"):
            await limiter.check_rate(team)
        assert time.perf_counter() - start < 0.5
        await redis.aclose()

    asyncio.run(test())
