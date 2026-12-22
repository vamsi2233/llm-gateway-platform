"""Part 3: every request leaves one trace, and saving it never delays an answer."""

import asyncio
from decimal import Decimal

import asyncpg
import openai
import pytest

from gateway.core.trace import to_rupees
from gateway.tracing import recorder as recorder_module
from gateway.tracing.recorder import TraceRecorder
from shared.redis import connect_redis
from shared.trace import Trace, TraceAttempt
from tests import fake_provider
from tests.conftest import DATABASE_URL, REDIS_URL
from tests.test_chat import ask
from trace_writer import main as writer


def call(client, text="hi", stream=False, **headers) -> str:
    """Make a call and return its request ID."""
    reply = client.chat.completions.with_raw_response.create(
        model="auto", messages=ask(text), stream=stream, extra_headers=headers
    )
    result = reply.parse()
    if stream:
        list(result)
    return reply.headers["x-request-id"]


@pytest.mark.parametrize("stream", [False, True])
def test_trace_has_tokens_cost_and_times(client, saved_trace, stream):
    row, outcomes = saved_trace(call(client, stream=stream, **{"X-Conversation-Id": "talk-1"}))
    assert (row["input_tokens"], row["output_tokens"], row["tokens_estimated"]) == (10, 5, False)
    assert row["cost_inr"] == Decimal("0.000270")
    assert (row["status_code"], row["error_code"], row["streamed"]) == (200, None, stream)
    assert row["requested_model"] == "auto" and row["conversation_id"] == "talk-1"
    assert row["route_id"] and row["model_id"] and row["team_id"] and row["api_key_id"]
    assert 0 <= row["overhead_ms"] <= row["latency_ms"]
    assert (row["first_text_ms"] is not None) == stream
    assert outcomes == ["ok"]


def test_trace_shows_the_fallback(client, saved_trace):
    row, outcomes = saved_trace(call(client, **{"X-Tomato-Chaos": "fail-provider=fake"}))
    assert row["chaos"] is True
    assert outcomes == ["server_error", "server_error", "ok"]


def test_refused_and_failed_requests_leave_a_trace_too(new_client, saved_trace, monkeypatch):
    client = new_client(monthly_tokens=0)
    with pytest.raises(openai.RateLimitError) as caught:
        client.chat.completions.create(model="auto", messages=ask("hi"))
    row, outcomes = saved_trace(caught.value.response.headers["x-request-id"])
    assert (row["status_code"], row["error_code"], outcomes) == (429, "token_budget_exceeded", [])

    fake_provider.broken.update({"fake": "fail 429", "fake-backup": "fail 429"})
    with pytest.raises(openai.InternalServerError) as caught:
        new_client().chat.completions.create(model="auto", messages=ask("hi"))
    row, outcomes = saved_trace(caught.value.response.headers["x-request-id"])
    assert (row["status_code"], outcomes) == (503, ["rate_limited", "rate_limited"])


def example(request_id: str, **changes) -> Trace:
    values = dict.fromkeys(Trace.__dataclass_fields__)
    values |= dict.fromkeys(["streamed", "chaos", "private_data", "json_repaired", "tokens_estimated"], False)
    values |= dict.fromkeys(["input_tokens", "output_tokens", "latency_ms"], 0)
    values |= dict.fromkeys(["cost_inr", "check_inr", "saved_inr"], "0")
    values |= {"request_id": request_id, "created_at": "2026-12-22T10:00:00+00:00", "status_code": 200, "cache": "miss"}
    return Trace(**{**values, "attempts": [], **changes})


def test_writer_survives_repeats_and_broken_traces():
    ids = [f"00000000-0000-0000-0000-00000000000{number}" for number in range(4)]

    async def test():
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            good = example(ids[0], attempts=[TraceAttempt(1, "ok", 5)])
            await writer.save_batch(pool, [good])
            broken = [example(ids[1], cache="nonsense"), example("not a uuid"), example(ids[2], team_id=999_999)]
            await writer.save_batch(pool, [good, *broken, example(ids[3], request={"text": "₹5"})])
            saved = await pool.fetch("SELECT request_id::TEXT FROM traces WHERE request_id = ANY($1)", ids)
            assert sorted(row["request_id"] for row in saved) == [ids[0], ids[3]]

    asyncio.run(asyncio.wait_for(test(), 10))


def test_clean_up_removes_old_text_but_keeps_numbers():
    async def test():
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            old, new = "10000000-0000-0000-0000-000000000000", "20000000-0000-0000-0000-000000000000"
            text = {"request": {"a": 1}, "response": {"b": 2}, "input_tokens": 7}
            await writer.save_batch(pool, [example(old, **text), example(new, **text)])
            await pool.execute(
                "UPDATE traces SET created_at = now() - make_interval(days => $2) WHERE request_id = $1", old, 8
            )
            await pool.execute("UPDATE traces SET created_at = now() WHERE request_id = $1", new)
            await writer.clean_up(pool)
            row = await pool.fetchrow("SELECT * FROM traces WHERE request_id = $1", old)
            assert (row["request"], row["response"], row["input_tokens"]) == (None, None, 7)
            assert (await pool.fetchrow("SELECT * FROM traces WHERE request_id = $1", new))["request"] is not None

    asyncio.run(test())


def test_another_writer_takes_over_abandoned_traces(monkeypatch):
    monkeypatch.setattr(writer, "ABANDONED_MS", 0)

    async def test():
        redis = connect_redis(REDIS_URL, timeout_seconds=None)
        await writer.create_group(redis)
        await writer.create_group(redis)  # the second time must not fail
        await redis.xadd("traces", {"trace": "x"})
        assert len(await writer.read_batch(redis, "crashed", wait_ms=10)) == 1
        assert len(await writer.read_batch(redis, "healthy", wait_ms=10)) == 1
        await redis.aclose()

    asyncio.run(test())


def test_full_queue_drops_traces_and_waits_for_redis(monkeypatch):
    monkeypatch.setattr(recorder_module, "MAX_WAITING", 2)

    async def test():
        broken = TraceRecorder(connect_redis("redis://localhost:1/0"))
        for number in range(5):
            broken.add(example(str(number)))  # returns at once, although Redis is down
        assert broken.dropped == 3

        redis = connect_redis(REDIS_URL)
        working = TraceRecorder(redis)
        working.add(example("1"))
        task = asyncio.create_task(working.run())
        await working.flush(seconds=1)
        assert await redis.xlen("traces") == 1
        task.cancel()
        await redis.aclose()

    asyncio.run(test())


def test_money_text_is_exact():
    assert to_rupees(270) == "0.000270"
    assert to_rupees(12_345_678) == "12.345678"
