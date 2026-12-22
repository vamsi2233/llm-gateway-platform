"""The circuit breaker, with Redis and with memory."""

import asyncio

import pytest

from gateway.routing.breaker import CircuitBreaker, State
from gateway.routing.breaker_store import MemoryBreakerStore, RedisBreakerStore
from shared.redis import connect_redis
from tests.conftest import REDIS_URL


@pytest.fixture(params=["redis", "memory"])
def run(request):
    """Run a test that gets a function to create breakers. All of them share one store, like gateway copies do."""

    def run_test(test):
        async def with_store():
            redis = connect_redis(REDIS_URL)
            store = RedisBreakerStore(redis) if request.param == "redis" else MemoryBreakerStore()
            await test(lambda: CircuitBreaker(store, max_failures=3, window_seconds=0.5, pause_seconds=0.2))
            await redis.aclose()

        asyncio.run(with_store())

    return run_test


async def fail(breaker: CircuitBreaker, times: int) -> None:
    for _ in range(times):
        await breaker.failed("p", State.CLOSED)


def test_opens_after_enough_failures_and_only_for_that_provider(run):
    async def test(new_breaker):
        breaker = new_breaker()
        await fail(breaker, 2)
        assert await breaker.check("p") is State.CLOSED
        await fail(breaker, 1)
        assert await breaker.check("p") is State.OPEN
        assert await breaker.check("other") is State.CLOSED

    run(test)


def test_another_gateway_copy_sees_the_open_breaker(run):
    async def test(new_breaker):
        await fail(new_breaker(), 3)
        assert await new_breaker().check("p") is State.OPEN

    run(test)


def test_old_failures_are_forgotten(run):
    async def test(new_breaker):
        breaker = new_breaker()
        await fail(breaker, 2)
        await asyncio.sleep(0.6)
        await fail(breaker, 2)
        assert await breaker.check("p") is State.CLOSED

    run(test)


def test_one_trial_after_the_pause_and_success_closes(run):
    async def test(new_breaker):
        breaker = new_breaker()
        await fail(breaker, 3)
        await asyncio.sleep(0.3)
        answers = await asyncio.gather(*[breaker.check("p") for _ in range(10)])
        assert answers.count(State.TRIAL) == 1
        assert answers.count(State.OPEN) == 9
        await breaker.succeeded("p", State.TRIAL)
        assert await breaker.check("p") is State.CLOSED

    run(test)


def test_failed_trial_starts_a_new_pause(run):
    async def test(new_breaker):
        breaker = new_breaker()
        await fail(breaker, 3)
        await asyncio.sleep(0.3)
        assert await breaker.check("p") is State.TRIAL
        await breaker.failed("p", State.TRIAL)
        assert await breaker.check("p") is State.OPEN
        await asyncio.sleep(0.3)
        assert await breaker.check("p") is State.TRIAL

    run(test)


def test_memory_takes_over_when_redis_is_down():
    async def test():
        redis = connect_redis("redis://localhost:1/0")  # nothing listens here
        breaker = CircuitBreaker(RedisBreakerStore(redis), max_failures=3)
        start = asyncio.get_running_loop().time()
        await fail(breaker, 3)
        assert await breaker.check("p") is State.OPEN
        assert asyncio.get_running_loop().time() - start < 0.5, "a broken Redis must not slow down requests"
        await redis.aclose()

    asyncio.run(test())
