"""Shadow traffic, with the real gateway and database. 'fake' is the current model, 'fake-large' the candidate."""

import asyncio
import json
import uuid

import asyncpg
import httpx
import pytest

from control_api.teams.create import CacheSettings, create_team
from eval_runner.shadow import ShadowRunner
from scripts import seed_evals
from shared.answers import to_text
from shared.redis import connect_redis
from shared.trace import Trace
from tests import fake_provider
from tests.conftest import DATABASE_URL, REDIS_URL, run_sql
from trace_writer import main as writer

RUNNER_KEY = "tmt_eval-runner-in-tests"
SAME, DIFFERENT = '{"same": true}', '{"same": false}'


@pytest.fixture
def team(gateway):
    """A new team without a cache: its name and its key."""
    name = f"shadow-{uuid.uuid4()}"

    async def create(pool):
        await seed_evals.seed(pool, connect_redis(REDIS_URL), RUNNER_KEY)
        await pool.execute("DELETE FROM shadow_settings")
        return await create_team(pool, name, cache=CacheSettings(enabled=False))

    return name, run_sql(create)


@pytest.fixture
def ask(gateway, team):
    def send(text: str = "where is my order?", headers: dict | None = None, **settings) -> httpx.Response:
        body = {"model": "auto", "messages": [{"role": "user", "content": text}], **settings}
        headers = {"Authorization": f"Bearer {team[1]}", **(headers or {})}
        response = httpx.post(f"{gateway[0]}/v1/chat/completions", headers=headers, json=body)
        assert response.status_code == 200
        return response

    return send


@pytest.fixture
def copy_all(gateway):
    """Save the traces, make every copy, and save the traces of the copies. Returns how many copies were made."""

    async def save_traces(pool):
        redis = connect_redis(REDIS_URL, timeout_seconds=None)
        await writer.create_group(redis)
        await asyncio.sleep(0.2)
        entries = await writer.read_batch(redis, "test", wait_ms=200)
        await writer.save_batch(pool, [Trace.from_json(fields["trace"]) for _, fields in entries])

    async def work():
        async with asyncpg.create_pool(DATABASE_URL) as pool, httpx.AsyncClient(timeout=30) as client:
            await save_traces(pool)
            runner = ShadowRunner(pool, client, gateway[0], RUNNER_KEY)
            copies = 0
            while await runner.copy_next():
                copies += 1
            await save_traces(pool)
            return copies

    return lambda: asyncio.run(work())


@pytest.fixture
def start(admin, team):
    def start_shadow(percent: int = 100, model: str = "fake-large") -> int:
        wanted = {"team": team[0], "model": model, "percent": percent}
        return admin.post("/api/admin/shadow/start", json=wanted).status_code

    return start_shadow


def test_copies_a_call_and_compares_it(admin, team, ask, start, copy_all):
    assert start() == 200
    fake_provider.replies.extend(["It arrives at 8 pm.", "At 8 in the evening.", SAME])
    ask(temperature=0.3, stream=True)
    assert copy_all() == 1

    first, copy, judge = fake_provider.received
    assert (first["provider"], copy["provider"], copy["model"]) == ("fake", "fake-backup", "fake-large")
    assert (copy["messages"], copy["temperature"], "stream" in copy) == (first["messages"], 0.3, False)
    assert "8 pm" in str(judge["messages"]) and "8 in the evening" in str(judge["messages"])

    page = admin.get("/api/admin/shadow").json()
    [row] = [row for row in page["report"] if row["team"] == team[0]]
    assert (row["current"], row["candidate"], row["copies"], row["failed"]) == ("fake-small", "fake-large", 1, 0)
    assert (row["judged"], row["same_rate"]) == (1, 1)
    assert 0 < row["current_cost_inr"] < row["candidate_cost_inr"]
    pair = page["pairs"][0]
    assert (pair["question"], pair["same_meaning"]) == ("where is my order?", True)
    assert (pair["current_answer"], pair["candidate_answer"]) == ("It arrives at 8 pm.", "At 8 in the evening.")
    assert copy_all() == 0  # never twice


def test_a_different_answer_and_no_verdict(admin, ask, start, copy_all):
    start()
    fake_provider.replies[:] = ["yes, approved", "no, rejected", DIFFERENT]
    ask()
    copy_all()
    assert admin.get("/api/admin/shadow").json()["pairs"][0]["same_meaning"] is False

    fake_provider.replies[:] = ["yes, approved", "no, rejected", "I am not sure", "still not sure"]
    ask()
    copy_all()
    pair = admin.get("/api/admin/shadow").json()["pairs"][0]
    assert (pair["same_meaning"], pair["error"]) == (None, None)


def test_a_candidate_that_fails(admin, team, ask, start, copy_all):
    start()
    ask()
    fake_provider.broken["fake-backup"] = "fail 500"
    assert copy_all() == 1
    page = admin.get("/api/admin/shadow").json()
    assert "another model answered" in page["pairs"][0]["error"]
    [row] = [row for row in page["report"] if row["team"] == team[0]]
    assert (row["copies"], row["failed"], row["judged"], row["candidate_p50_ms"]) == (1, 1, 0, None)


def test_what_is_not_copied(admin, team, ask, start, copy_all):
    ask()  # before the start
    assert start() == 200
    ask(headers={"X-Tomato-Chaos": "fail-provider=fake-backup"})
    ask(model="fake-large")  # the candidate itself
    assert copy_all() == 0
    admin.post("/api/admin/shadow/stop", json={"team": team[0]})
    ask()
    assert copy_all() == 0


def test_only_a_share_is_copied(ask, start, copy_all):
    start(percent=50)
    for number in range(40):
        ask(f"question {number}")
    assert 8 <= copy_all() <= 32  # about 20, but the IDs are random


def test_wrong_settings(admin, team, start):
    assert start(percent=0) == start(percent=101) == 422
    assert start(model="unknown") == 404
    wanted = {"team": "eval-runner", "model": "fake-large", "percent": 10}
    assert admin.post("/api/admin/shadow/start", json=wanted).status_code == 404  # copies of copies would never end
    assert "eval-runner" not in admin.get("/api/admin/shadow").json()["choices"]["teams"]


def test_private_data_stays_private(ask, start, copy_all):
    start()
    ask("call me on 98765 43210")
    copy_all()
    assert "98765" not in json.dumps(fake_provider.received)


def test_text_of_an_answer():
    call = {"function": {"name": "get_order", "arguments": '{"id": 1}'}}
    assert to_text({"choices": [{"message": {"content": "hello"}}]}) == "hello"
    assert to_text({"choices": [{"message": {"content": None, "tool_calls": [call]}}]}) == 'get_order({"id": 1})'
    assert to_text(None) == to_text({"choices": []}) == ""
