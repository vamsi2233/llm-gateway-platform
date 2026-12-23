"""The admin pages: login, the numbers on the dashboard, and managing prompts."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import httpx
import pytest

from control_api.auth.sessions import Sessions
from tests.conftest import DATABASE_URL, start_server
from tests.test_chat import ask


@pytest.fixture(scope="session")
def url(gateway):
    from control_api.main import app

    return start_server(app)


@pytest.fixture
def visitor(url):
    with httpx.Client(base_url=url) as client:
        yield client


@pytest.fixture
def admin(visitor):
    assert visitor.post("/api/login", json={"password": "test-password"}).status_code == 200
    return visitor


def run_sql(work):
    async def run():
        async with asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=1) as pool:
            return await work(pool)

    return asyncio.run(run())


def test_sessions(monkeypatch):
    sessions = Sessions("secret")
    session = sessions.create()
    assert sessions.is_valid(session)
    ends_at, signature = session.split(".")
    for wrong in ("", ".", "abc", "abc.def", f"{int(ends_at) + 1}.{signature}", f"{ends_at}.{signature}x", "1.é"):
        assert not sessions.is_valid(wrong)
    assert not Sessions("other").is_valid(session)
    monkeypatch.setattr(time, "time", lambda: int(ends_at) + 1)
    assert not sessions.is_valid(session)


def test_without_a_password_nobody_can_log_in():
    sessions = Sessions("")
    assert not sessions.is_password("")
    assert not sessions.is_valid(sessions.create())


def test_everything_needs_a_login(visitor):
    for page in ("/", "/prompts"):
        response = visitor.get(page)
        assert (response.status_code, response.headers["location"]) == (303, "/login")
    paths = visitor.get("/openapi.json").json()["paths"]
    admin_paths = [(path, method) for path, methods in paths.items() for method in methods if "/admin/" in path]
    assert len(admin_paths) == 8
    for path, method in admin_paths:
        assert visitor.request(method, path.format(request_id=uuid.uuid4(), run_id=1)).status_code == 401
    assert visitor.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert visitor.get("/login").status_code == visitor.get("/static/common.js").status_code == 200


def test_login_cookie_and_logout(admin):
    assert "Tomato AI Platform" in admin.get("/").text
    admin.post("/api/logout")
    assert admin.get("/").status_code == 303
    secure = admin.post("/api/login", json={"password": "test-password"}, headers={"X-Forwarded-Proto": "https"})
    cookie = secure.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie


@pytest.fixture
def known_traces(gateway):
    """Ten traces of one new team, so that we know the right numbers."""
    name = f"numbers-{uuid.uuid4()}"

    async def insert(pool):
        await pool.execute("DELETE FROM traces")
        team_id = await pool.fetchval("INSERT INTO teams (name) VALUES ($1) RETURNING id", name)
        now = datetime.now(UTC)
        # status, latency, cost, cache
        rows = [(200, ms, 0.5, "miss") for ms in (100, 200, 300, 400, 500, 600)]
        rows += [(200, 10, 0, "hit"), (200, 20, 0, "hit"), (429, 1, 0, "skipped"), (503, 9000, 0, "skipped")]
        await pool.executemany(
            """
            INSERT INTO traces (request_id, created_at, team_id, status_code, latency_ms, cost_inr, cache, saved_inr)
            VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, $6, $7)
            """,
            [
                (now - timedelta(minutes=5), team_id, status, ms, cost, cache, 0.25 if cache == "hit" else 0)
                for status, ms, cost, cache in rows
            ],
        )
        await pool.execute(
            """
            INSERT INTO traces (request_id, created_at, team_id, status_code, latency_ms, cost_inr)
            VALUES (gen_random_uuid(), now() - interval '3 days', $1, 200, 7000, 9)
            """,
            team_id,
        )

    run_sql(insert)
    return name


def test_numbers(admin, known_traces):
    stats = admin.get("/api/admin/stats?range=1h").json()
    expected = {
        "requests": 10,
        "p50_ms": 200,  # of the eight answers: 10 20 100 200 300 400 500 600
        "p95_ms": 600,
        "error_rate": 0.1,
        "refused": 1,
        "cost_inr": 3.0,
        "saved_inr": 0.5,
        "cache_hit_rate": 0.25,
    }
    assert stats["total"] == {**expected, "p95_overhead_ms": None}
    assert stats["teams"] == [{"team": known_traces, **expected}]
    assert sum(1 for point in stats["points"] if point["p95_ms"] == 600) == 1

    week = admin.get("/api/admin/stats?range=7d").json()
    assert (week["total"]["requests"], week["total"]["cost_inr"], len(week["points"])) == (11, 12.0, 2)
    assert len(admin.get("/api/admin/traces?range=1h").json()["traces"]) == 10
    assert admin.get("/api/admin/stats?range=1y").status_code == 422


def test_no_traces(admin):
    run_sql(lambda pool: pool.execute("DELETE FROM traces"))
    stats = admin.get("/api/admin/stats").json()
    assert (stats["total"]["requests"], stats["total"]["error_rate"], stats["teams"], stats["points"]) == (
        0,
        None,
        [],
        [],
    )


def test_one_trace_with_the_fallback(admin, client, saved_trace):
    reply = client.chat.completions.with_raw_response.create(
        model="auto", messages=ask("my number is 98765 43210"), extra_headers={"X-Tomato-Chaos": "fail-provider=fake"}
    )
    request_id = reply.headers["x-request-id"]
    saved_trace(request_id)
    trace = admin.get(f"/api/admin/traces/{request_id}").json()
    assert (trace["provider"], trace["fallback"], trace["chaos"]) == ("fake-backup", True, True)
    assert [attempt["provider"] for attempt in trace["attempts"]][-1] == "fake-backup"
    assert "[PHONE]" in str(trace["request"]) and "98765" not in str(trace)
    assert trace["response"]
    assert admin.get(f"/api/admin/traces/{uuid.uuid4()}").status_code == 404


def test_prompts(admin):
    name = f"hello-{uuid.uuid4()}"
    for number, text in ((1, "Hi {{name}}"), (2, "Hello {{name}}")):
        assert admin.post("/api/admin/prompts", json={"name": name, "template": text}).json() == {"version": number}
    assert admin.post("/api/admin/prompts/promote", json={"name": name, "version": 2}).status_code == 200
    assert admin.post("/api/admin/prompts/promote", json={"name": name, "version": 3}).status_code == 404
    assert admin.post("/api/admin/prompts", json={"name": " ", "template": "x"}).status_code == 422
    saved = [prompt for prompt in admin.get("/api/admin/prompts").json()["prompts"] if prompt["name"] == name]
    assert [(prompt["version"], prompt["in_production"]) for prompt in saved] == [(2, True), (1, False)]


def test_only_one_eval_run_at_a_time(admin):
    from scripts import seed_evals
    from shared.redis import connect_redis
    from tests.conftest import REDIS_URL

    run_sql(lambda pool: seed_evals.seed(pool, connect_redis(REDIS_URL), "tmt_eval-runner-in-tests"))
    run_sql(lambda pool: pool.execute("UPDATE eval_runs SET status = 'done'"))
    wanted = {"dataset": "refund-decisions", "prompt": "refund-decision", "versions": [1, 2]}
    assert admin.post("/api/admin/evals", json={**wanted, "versions": [7]}).status_code == 404
    run_id = admin.post("/api/admin/evals", json=wanted).json()["run_id"]
    assert admin.post("/api/admin/evals", json=wanted).status_code == 409
    [run] = [run for run in admin.get("/api/admin/prompts").json()["runs"] if run["id"] == run_id]
    assert (run["status"], run["finished_calls"], run["all_calls"]) == ("queued", 0, 80)
    assert admin.get(f"/api/admin/evals/{run_id}").json() == {"rows": []}
    run_sql(lambda pool: pool.execute("UPDATE eval_runs SET status = 'done'"))


def test_the_refund_agent_uses_the_best_model(gateway):
    from scripts import seed_refund_agent
    from shared.redis import connect_redis
    from tests.conftest import REDIS_URL

    async def seed_twice(pool):
        await seed_refund_agent.seed(pool, connect_redis(REDIS_URL), "tmt_refund-agent-in-tests")
        await pool.execute("UPDATE routes SET policy = 'cheapest'")  # a database from before this change
        await seed_refund_agent.seed(pool, connect_redis(REDIS_URL), "tmt_refund-agent-in-tests")
        return await pool.fetchval(
            "SELECT policy FROM routes JOIN teams ON teams.id = team_id WHERE teams.name = 'refund-agent'"
        )

    assert run_sql(seed_twice) == "best"
