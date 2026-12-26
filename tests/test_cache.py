"""Part 5: a repeated question reuses the answer, and a different question never does."""

import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path

import asyncpg
import pytest

from control_api.teams.create import CacheSettings
from gateway.cache.details import same_details
from gateway.cache.semantic_cache import SemanticCache, can_be_saved, read_question
from gateway.embeddings.embedder import Embedder, similarity
from gateway.routing.yes_no import SideCalls
from gateway.settings.team_settings import Team
from tests import fake_provider
from tests.conftest import DATABASE_URL
from tests.test_chat import ask

PAIRS = json.loads((Path(__file__).parent / "data/question_pairs.json").read_text())


def query(sql, *values):
    async def run():
        connection = await asyncpg.connect(DATABASE_URL)
        try:
            return await connection.fetchval(sql, *values)
        finally:
            await connection.close()

    return asyncio.run(run())


def wait_for_wording(text):
    """A new wording is saved in the background."""
    deadline = time.time() + 2
    while not query("SELECT count(*) FROM cache_entries WHERE question = $1", text):
        assert time.time() < deadline
        time.sleep(0.01)


@pytest.fixture
def cached(new_client):
    """Create a client whose team uses the cache. Calling it asks a question and returns the reply."""

    def create(**settings):
        client = new_client(cache=CacheSettings(**settings), blocked_topics=[])

        def send(text, headers=None, **options):
            before = query("SELECT count(*) FROM cache_entries")
            messages = options.pop("messages", None) or ask(text)
            reply = client.chat.completions.with_raw_response.create(
                model=options.pop("model", "auto"), messages=messages, extra_headers=headers or {}, **options
            )
            result = reply.parse()
            chunks = list(result) if options.get("stream") else None
            state = reply.headers["x-tomato-cache"]
            deadline = time.time() + 0.5
            while state == "miss" and time.time() < deadline and query("SELECT count(*) FROM cache_entries") == before:
                time.sleep(0.01)  # an answer is saved in the background
            return state, chunks or result, reply.headers

        return send

    return create


@pytest.mark.parametrize("stream", [False, True])
def test_same_question_is_answered_from_the_cache(cached, saved_trace, stream):
    send = cached()
    assert send("What is  your refund policy?")[0] == "miss"
    state, answer, headers = send("What is your refund policy?", stream=stream)
    assert state == "hit" and len(fake_provider.received) == 1
    assert "x-tomato-provider" not in headers
    if stream:
        text = "".join(chunk.choices[0].delta.content or "" for chunk in answer)
    else:
        text = answer.choices[0].message.content
        assert answer.usage.total_tokens == 0
    assert text == "What is  your refund policy?"  # the fake provider repeats the first question
    row, outcomes = saved_trace(headers["x-request-id"])
    assert (row["cache"], row["cost_inr"], outcomes) == ("hit", 0, [])
    assert row["saved_inr"] == Decimal("0.000270")
    assert row["route_id"] and headers["x-tomato-route"] == "default"


def test_streamed_answer_is_saved_too(cached):
    send = cached()
    send("Do you deliver at night?", stream=True)
    state, answer, _ = send("Do you deliver at night?")
    assert state == "hit" and answer.choices[0].message.content == "Do you deliver at night?"


def test_similar_question_depends_on_the_threshold(cached):
    first, second = "How do I cancel my order?", "How can I cancel an order?"
    for threshold, expected in (("0.80", "hit"), ("0.999", "miss")):
        send = cached(threshold=Decimal(threshold))
        send(first)
        assert send(second)[0] == expected


def test_same_words_with_another_meaning_do_not_match(cached):
    send = cached(threshold=Decimal("0.5"))
    send("Convert 5 USD to INR")
    assert send("Convert 5 INR to USD")[0] == "miss"
    assert send("Convert 6 USD to INR")[0] == "miss"


def test_teams_never_share_answers(cached):
    cached()("Tell me a secret")
    assert cached()("Tell me a secret")[0] == "miss"


def test_a_lookup_only_reads_the_entries_of_its_own_team(gateway):
    async def test():
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            ids = [row["id"] for row in await pool.fetch("SELECT id FROM teams ORDER BY id LIMIT 1")]
            cache = SemanticCache(pool, Embedder(Path("models/all-MiniLM-L6-v2")), yes_no=None)
            owner, other = Team(ids[0], "a", 1, 60, ()), Team(ids[0] + 1, "b", 2, 60, ())
            question = read_question({"messages": ask("Is this shared?")}, "same context")
            await cache.save(owner, question, {"choices": []}, "1.5")
            assert (await cache.find(owner, question, SideCalls())).saved_micro_inr == 1_500_000
            assert await cache.find(other, question, SideCalls()) is None
        assert await cache.find(owner, question, SideCalls()) is None  # the database is gone: not found, no error

    asyncio.run(test())


def test_other_instructions_settings_or_model_need_another_answer(cached):
    send, question = cached(), {"role": "user", "content": "Who are you?"}
    send("Who are you?")
    assert send("", messages=[{"role": "system", "content": "You are a pirate"}, question])[0] == "miss"
    assert send("Who are you?", temperature=0.9)[0] == "miss"
    assert send("Who are you?", model="fake-large")[0] == "miss"
    assert send("Who are you?", model="any-unknown-name")[0] == "hit"


def test_answers_expire(cached):
    send = cached(ttl_seconds=1)
    send("What is on the menu?")
    assert send("What is on the menu?")[0] == "hit"
    time.sleep(1.1)
    assert send("What is on the menu?")[0] == "miss"


@pytest.mark.parametrize(
    "text, headers, options",
    [
        ("call 9876543210", {}, {}),
        ("hi", {"X-Tomato-Chaos": "fail-provider=fake"}, {}),
        ("hi", {"X-Tomato-Cache": "off"}, {}),
        ("hi", {}, {"tools": [{"type": "function", "function": {"name": "get_order"}}]}),
        ("", {}, {"messages": [*ask("hi"), {"role": "assistant", "content": "hello"}, *ask("and now?")]}),
    ],
)
def test_some_requests_never_use_the_cache(cached, text, headers, options):
    send = cached()
    assert [send(text, headers, **options)[0] for _ in range(2)] == ["skipped", "skipped"]


def test_small_model_can_refuse_or_confirm_a_similar_question(cached, saved_trace):
    send = cached(threshold=Decimal("0.80"), check=True)
    send("How do I cancel my order?")
    fake_provider.replies[:] = ["no", "a new answer"]
    assert send("How can I cancel an order?")[1].choices[0].message.content == "a new answer"

    fake_provider.replies[:] = ["yes"]
    state, _, headers = send("How could I cancel my order?")
    assert state == "hit" and saved_trace(headers["x-request-id"])[0]["check_inr"] > 0
    wait_for_wording("How could I cancel my order?")
    calls = len(fake_provider.received)
    assert send("How could I cancel my order?")[0] == "hit"
    assert len(fake_provider.received) == calls  # the confirmed wording is now an exact match


def test_new_wording_is_saved_for_exact_matches_only(cached, saved_trace):
    send = cached(threshold=Decimal("0.80"))
    send("How do I cancel my booking?")
    assert send("How can I cancel a booking?")[0] == "hit"
    wait_for_wording("How can I cancel a booking?")

    find = "SELECT {} FROM cache_entries WHERE question = 'How can I cancel a booking?'"
    assert query(find.format("embedding IS NULL"))  # so nothing can match it by meaning
    original = "(SELECT expires_at FROM cache_entries WHERE question = 'How do I cancel my booking?')"
    assert query(find.format(f"expires_at = {original}"))

    state, answer, headers = send("How can I cancel a booking?")
    assert state == "hit" and answer.choices[0].message.content == "How do I cancel my booking?"
    assert saved_trace(headers["x-request-id"])[0]["saved_inr"] > 0
    assert query(find.format("count(*)")) == 1  # an exact match is not saved again


def test_only_complete_answers_are_saved():
    def answer(finish, **message):
        return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", **message}}]}

    assert can_be_saved(answer("stop", content="yes"))
    assert not can_be_saved(answer("length", content="cut"))
    assert not can_be_saved(answer("stop", content=None))
    assert not can_be_saved(answer("tool_calls", content="x", tool_calls=[{}]))


def test_long_question_matches_only_exactly(cached):
    long = "Please help me with this. " * 20
    send = cached(threshold=Decimal("0.1"))
    send(long)
    assert send(long)[0] == "hit"
    assert send(long + "Thanks.")[0] == "miss"


def test_no_wrong_match_in_our_question_pairs():
    """20 pairs with the same meaning and 20 with a different one, at a lower threshold than our default."""
    embedder = Embedder(Path("models/all-MiniLM-L6-v2"))

    async def matches(pairs):
        found = 0
        for a, b in pairs:
            is_close = similarity(await embedder.embed(a), await embedder.embed(b)) >= 0.90
            found += is_close and same_details(a, b)
        return found

    assert asyncio.run(matches(PAIRS["different"])) == 0
    assert asyncio.run(matches(PAIRS["same"])) >= 10


def test_no_vector_for_a_request_that_waits_too_long():
    embedder = Embedder(Path("models/all-MiniLM-L6-v2"))

    async def many():
        slow = [asyncio.create_task(embedder.embed("word " * 250)) for _ in range(40)]
        await asyncio.sleep(0)
        started = time.perf_counter()
        result = await embedder.embed("short", max_queue_seconds=0.02)
        waited = time.perf_counter() - started
        await asyncio.gather(*slow)
        return result, waited

    result, waited = asyncio.run(many())
    assert result is None and waited < 0.2


def test_same_text_is_embedded_only_once():
    embedder = Embedder(Path("models/all-MiniLM-L6-v2"))

    async def twice():
        return await embedder.embed("Where is\n my order?"), await embedder.embed("Where is my order?")

    first, second = asyncio.run(twice())
    assert first is second


def test_question_keeps_the_user_name_out_of_the_context():
    base = {"messages": ask("hi")}
    assert read_question({**base, "user": "asha"}, "1:") == read_question({**base, "stream": True}, "1:")
