"""The MCP server, used by a real MCP client over HTTP."""

import asyncio
import uuid
from datetime import datetime

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from control_api.stats.spend import INDIA, find_period
from tests.conftest import run_sql


@pytest.fixture
def use_mcp(control_url):
    """Connect as an AI tool does, and run some work with the client."""

    def use(work):
        async def run():
            headers = {"Authorization": "Bearer test-password"}
            async with (
                httpx2.AsyncClient(headers=headers) as http,
                Client(streamable_http_client(f"{control_url}/mcp", http_client=http)) as client,
            ):
                return await work(client)

        return asyncio.run(run())

    return use


@pytest.fixture
def call(use_mcp):
    def call_tool(name: str, **arguments) -> dict:
        result = use_mcp(lambda client: client.call_tool(name, arguments))
        assert not result.is_error, result.content
        return result.structured_content

    return call_tool


@pytest.fixture
def two_teams(control_url):
    """One team spent more today, the other one spent more yesterday."""
    names = {when: f"spent-{when}-{uuid.uuid4()}" for when in ("today", "yesterday")}

    async def insert(pool):
        await pool.execute("DELETE FROM traces")
        for when, name in names.items():
            team_id = await pool.fetchval("INSERT INTO teams (name) VALUES ($1) RETURNING id", name)
            today, yesterday = (3, 1) if when == "today" else (1, 3)
            await pool.executemany(
                """
                INSERT INTO traces (request_id, created_at, team_id, status_code, error_code, latency_ms, cost_inr,
                                    input_tokens, output_tokens)
                VALUES (gen_random_uuid(), $1, $2, $3, $4, 100, $5, 10, 5)
                """,
                [
                    (datetime.now(INDIA), team_id, 200, None, today),
                    (find_period("yesterday", datetime.now(INDIA))[0], team_id, 200, None, yesterday),
                    (datetime.now(INDIA), team_id, 429, "cost_budget_exceeded", 0),
                ],
            )

    run_sql(insert)
    return names


def test_periods_start_at_midnight_in_india():
    now = datetime.fromisoformat("2026-12-31T20:00:00+00:00")  # already 1 January, 01:30, in India
    starts = {
        "today": "2027-01-01",
        "yesterday": "2026-12-31",
        "last_7_days": "2026-12-26",
        "this_month": "2027-01-01",
    }
    for period, day in starts.items():
        assert find_period(period, now)[0].isoformat() == f"{day}T00:00:00+05:30"
    assert find_period("yesterday", now)[1].isoformat() == "2027-01-01T00:00:00+05:30"


def test_needs_the_password(control_url):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic test-password"}):
        assert httpx.post(f"{control_url}/mcp", json=message, headers=headers).status_code == 401
    assert httpx.get(f"{control_url}/mcp").status_code == 401


def test_web_pages_cannot_use_it(control_url):
    headers = {"Authorization": "Bearer test-password", "Origin": "https://example.com"}
    assert httpx.post(f"{control_url}/mcp", json={}, headers=headers).status_code == 403


def test_the_tools_only_read(use_mcp):
    tools = use_mcp(lambda client: client.list_tools()).tools
    assert {tool.name for tool in tools} == {
        "get_spend_by_team",
        "get_budgets",
        "get_health",
        "get_failed_calls",
        "get_latest_eval",
    }
    assert all(tool.annotations.read_only_hint and tool.description for tool in tools)


def test_which_team_spent_the_most(call, two_teams):
    today = call("get_spend_by_team", period="today")["teams"]
    assert [(team["team"], team["cost_inr"]) for team in today] == [
        (two_teams["today"], 3),
        (two_teams["yesterday"], 1),
    ]
    [first, _] = call("get_spend_by_team", period="yesterday")["teams"]
    assert (first["team"], first["cost_inr"], first["tokens"]) == (two_teams["yesterday"], 3, 15)


def test_a_wrong_period_is_an_error(use_mcp):
    assert use_mcp(lambda client: client.call_tool("get_spend_by_team", {"period": "last year"})).is_error


def test_health_and_failed_calls(call, two_teams):
    assert call("get_health", range="7d")["refused"] == 2
    calls = call("get_failed_calls")["calls"]
    assert {(failed["team"], failed["error_code"]) for failed in calls} == {
        (name, "cost_budget_exceeded") for name in two_teams.values()
    }
    assert "request" not in calls[0]


def test_budgets(call, admin, two_teams):
    name = f"budget-{uuid.uuid4()}"
    assert admin.post("/api/admin/teams", json={"name": name, "monthly_inr": 4}).status_code == 200

    async def spend_one_rupee(pool):
        await pool.execute(
            """
            INSERT INTO traces (request_id, created_at, team_id, status_code, latency_ms, cost_inr)
            SELECT gen_random_uuid(), now(), id, 200, 5, 1 FROM teams WHERE name = $1
            """,
            name,
        )

    run_sql(spend_one_rupee)
    teams = call("get_budgets")["teams"]
    [team] = [team for team in teams if team["team"] == name]
    assert (team["used_inr"], team["used_percent"], team["budget_tokens"]) == (1, 25, None)
    assert teams == sorted(teams, key=lambda team: -team["used_percent"])


def test_latest_eval(call):
    assert "run" in call("get_latest_eval")
