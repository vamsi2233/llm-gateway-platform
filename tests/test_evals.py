"""Evals, with the real gateway and database. The fake models always give the same decision, so we know the accuracy."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import httpx
import pytest

from control_api.evals.datasets import save_dataset
from control_api.evals.runs import compare, find_status, start_run
from eval_runner.evaluator import Evaluator
from eval_runner.main import do_next_run
from gateway.providers.catalog import load_catalog, load_quality_scores
from refund_agent.policy import Order, decide
from scripts import seed_evals, seed_refund_agent
from scripts.seed_evals import CASES_FILE, DATASET, PROMPT, VARIABLES, VERSION_1, VERSION_2
from shared.config import load_config
from shared.prompts import find_variables
from shared.redis import connect_redis
from shared.trace import Trace
from tests import fake_provider
from tests.conftest import DATABASE_URL, REDIS_URL
from trace_writer import main as writer

KEY = "tmt_eval-runner-in-tests"
CASES = json.loads(CASES_FILE.read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["message"][:30])
def test_expected_decisions_follow_our_refund_rules(case):
    """If someone changes policy.py, this shows which test cases must change too."""
    now = datetime.now(UTC)
    order = Order(
        id="ORD-1",
        items="",
        amount_inr=Decimal(case["price"]),
        status=case["status"],
        ordered_at=now - timedelta(hours=case["hours_ago"]),
        refunded=case["refunded"] == "yes",
    )
    assert decide(order, case["problem"], now).decision == case["expected"]


def test_both_prompts_use_every_variable():
    assert find_variables(VERSION_1) == find_variables(VERSION_2) == sorted(VARIABLES)


@pytest.fixture
def with_evals(gateway):
    """Runs a function with the database and an evaluator that does not wait between calls."""

    def run(work):
        async def prepare_and_work():
            redis = connect_redis(REDIS_URL, timeout_seconds=None)
            async with asyncpg.create_pool(DATABASE_URL) as pool, httpx.AsyncClient(timeout=30) as client:
                await seed_evals.seed(pool, redis, KEY)
                await seed_refund_agent.seed(pool, redis, "tmt_refund-agent-in-tests")
                await pool.execute("UPDATE models SET quality_score = 0.5")
                return await work(pool, Evaluator(pool, client, gateway[0], KEY, 0, (0, 0)))

        return asyncio.run(prepare_and_work())

    return run


async def save_traces(pool):
    """Do what the trace writer does, once."""
    redis = connect_redis(REDIS_URL, timeout_seconds=None)
    await writer.create_group(redis)
    await asyncio.sleep(0.3)
    entries = await writer.read_batch(redis, "test", wait_ms=500)
    await writer.save_batch(pool, [Trace.from_json(fields["trace"]) for _, fields in entries])


async def read_scores(pool) -> dict[str, float]:
    return {row["provider_name"]: float(row["quality_score"]) for row in await pool.fetch("SELECT * FROM models")}


def test_compares_two_prompts_on_two_models(with_evals):
    fake_provider.broken.update({"fake": '{"decision": "approve"}', "fake-backup": '{"decision": "reject"}'})

    async def work(pool, evaluator):
        run_id = await start_run(pool, DATASET, PROMPT, [1, 2])
        assert await find_status(pool, run_id) == "queued"
        assert await do_next_run(pool, evaluator) is True
        assert await do_next_run(pool, evaluator) is False
        assert await find_status(pool, run_id) == "done"
        await save_traces(pool)

        rows = await compare(pool, run_id)
        assert [(row["version"], row["provider"], row["correct"], row["answers"]) for row in rows] == [
            (1, "fake", 8, 20),
            (1, "fake-backup", 7, 20),
            (2, "fake", 8, 20),
            (2, "fake-backup", 7, 20),
        ]
        assert [row["accuracy"] for row in rows] == [0.4, 0.35, 0.4, 0.35]
        assert all(row["failed"] == 0 and row["cost_inr"] > 0 and 0 < row["p50_ms"] <= row["p95_ms"] for row in rows)
        assert await read_scores(pool) == {"fake": 0.4, "fake-backup": 0.35}

        async with httpx.AsyncClient() as client:
            catalog = await load_catalog(pool, client, load_config())
            await pool.execute("UPDATE models SET quality_score = 0.9 WHERE provider_name = 'fake-backup'")
            await load_quality_scores(pool, catalog)
            assert {model.provider.name: model.quality_score for model in catalog.models}["fake-backup"] == 0.9

    with_evals(work)
    asked = [body["messages"][0]["content"] for body in fake_provider.received]
    assert len(asked) == 80
    assert sum("Go through these rules" in text for text in asked) == 40
    assert not any("{{" in text for text in asked)


def test_an_answer_from_the_backup_does_not_count(with_evals):
    fake_provider.broken.update({"fake": "fail 500", "fake-backup": '{"decision": "reject"}'})

    async def work(pool, evaluator):
        await save_dataset(pool, "small", [({name: "1" for name in VARIABLES}, "reject")] * 2)
        run_id = await start_run(pool, "small", PROMPT, [1])
        await do_next_run(pool, evaluator)
        broken, working = await compare(pool, run_id)
        assert (broken["answers"], broken["failed"], broken["accuracy"]) == (0, 2, None)
        assert (working["answers"], working["failed"], working["accuracy"]) == (2, 0, 1.0)
        assert await read_scores(pool) == {"fake": 0.5, "fake-backup": 1.0}

    with_evals(work)


def test_continues_after_a_restart(with_evals):
    fake_provider.broken.update({"fake": '{"decision": "approve"}', "fake-backup": '{"decision": "approve"}'})

    async def work(pool, evaluator):
        run_id = await start_run(pool, DATASET, PROMPT, [1])
        await do_next_run(pool, evaluator)
        # As if the runner had stopped with 5 answers missing.
        await pool.execute("UPDATE eval_runs SET status = 'running' WHERE id = $1", run_id)
        await pool.execute(
            "DELETE FROM eval_results WHERE ctid IN (SELECT ctid FROM eval_results WHERE run_id = $1 LIMIT 5)", run_id
        )
        before = len(fake_provider.received)
        await do_next_run(pool, evaluator)
        assert len(fake_provider.received) - before == 5
        assert sum(row["answers"] for row in await compare(pool, run_id)) == 40

    with_evals(work)


def test_an_unexpected_error_ends_the_run(with_evals, monkeypatch):
    async def work(pool, evaluator):
        async def crash(_):
            raise KeyError("a bug")

        monkeypatch.setattr(evaluator, "_ask", crash)
        run_id = await start_run(pool, DATASET, PROMPT, [1])
        await do_next_run(pool, evaluator)
        assert await find_status(pool, run_id) == "failed"

    with_evals(work)


@pytest.mark.parametrize(
    ("dataset", "prompt", "versions"),
    [
        ("nothing", PROMPT, [1]),
        (DATASET, "nothing", [1]),
        (DATASET, PROMPT, [1, 9]),
        (DATASET, PROMPT, []),
        (DATASET, "refund-agent", [1]),
    ],
)
def test_wrong_names_start_nothing(with_evals, dataset, prompt, versions):
    async def work(pool, _):
        assert await start_run(pool, dataset, prompt, versions) is None

    with_evals(work)
