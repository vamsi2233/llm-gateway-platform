"""The test hooks from the brief, used the way the judges will: create a team here, then call the gateway with its key."""

import asyncio
from dataclasses import replace

import asyncpg
import httpx
import openai
import pytest
from openai import OpenAI

from control_api.api.eval_hooks import BUDGET_INR_IF_NOT_SET
from shared.keys import hash_key
from tests import fake_provider
from tests.conftest import DATABASE_URL, start_server
from tests.test_chat import ask


@pytest.fixture(scope="session")
def control_api(gateway):
    from control_api.main import app

    return start_server(app), app


@pytest.fixture
def hooks(control_api):
    url, _ = control_api
    with httpx.Client(base_url=url) as client:
        yield client


@pytest.fixture
def eval_client(gateway, hooks):
    """Create a team with the hook, and return an OpenAI client that uses its key."""

    def create(**settings) -> OpenAI:
        response = hooks.post("/api/eval/team", json=settings)
        assert response.status_code == 200 and list(response.json()) == ["api_key"]
        return OpenAI(base_url=f"{gateway[0]}/v1", api_key=response.json()["api_key"], max_retries=0)

    return create


async def fetch_value(query: str, *values):
    connection = await asyncpg.connect(DATABASE_URL)
    try:
        return await connection.fetchval(query, *values)
    finally:
        await connection.close()


def say(client: OpenAI, text: str = "hello"):
    return client.chat.completions.create(model="auto", messages=ask(text))


def refused(client: OpenAI, text: str = "hello") -> str:
    with pytest.raises(openai.APIStatusError) as caught:
        say(client, text)
    return caught.value.code


@pytest.mark.parametrize(
    "request_body",
    [
        {},
        {"json": {}},
        {"json": {"rpm": None, "blocked_topics": None}},
        {"content": '{"rpm": 5}', "headers": {"Content-Type": "application/x-www-form-urlencoded"}},
    ],
)
def test_every_setting_is_optional(gateway, hooks, request_body):
    key = hooks.post("/api/eval/team", **request_body).json()["api_key"]
    assert say(OpenAI(base_url=f"{gateway[0]}/v1", api_key=key, max_retries=0)).choices


def test_rpm(eval_client):
    client = eval_client(rpm=2)
    say(client), say(client)
    assert refused(client) == "rate_limit_exceeded"


def test_same_question_again_uses_up_the_budget(eval_client):
    client = eval_client(budget_inr=0.0003)  # one answer of the fake provider costs ₹0.00027
    say(client), say(client)
    assert refused(client) == "cost_budget_exceeded"


def test_no_budget_at_all(eval_client):
    assert refused(eval_client(budget_inr=0)) == "cost_budget_exceeded"


def test_blocked_topics(eval_client):
    client = eval_client(blocked_topics=["politics", "personal loan"])
    assert refused(client, "Is a personal loan a good idea?") == "blocked_topic"
    assert say(client, "My pizza arrived cold").choices


def test_team_without_a_budget_uses_the_cache(eval_client):
    client = eval_client()
    say(client), say(client)
    assert len(fake_provider.received) == 1


def test_team_without_a_budget_can_still_spend_only_a_little(hooks):
    key = hooks.post("/api/eval/team").json()["api_key"]
    query = "SELECT monthly_inr FROM budgets JOIN api_keys USING (team_id) WHERE key_hash = $1"
    assert asyncio.run(fetch_value(query, hash_key(key))) == BUDGET_INR_IF_NOT_SET


def test_every_listed_provider_works_in_the_chaos_header(eval_client, hooks):
    names = hooks.get("/api/eval/providers").json()["providers"]
    assert names == ["fake", "fake-backup"]
    client = eval_client()
    for name in names:
        reply = client.chat.completions.with_raw_response.create(
            model="auto", messages=ask("hello"), extra_headers={"X-Tomato-Chaos": f"fail-provider={name}"}
        )
        assert reply.headers["x-tomato-provider"] != name


@pytest.mark.parametrize(
    "settings",
    [{"rpm": 0}, {"rpm": "many"}, {"budget_inr": -1}, {"blocked_topics": "politics"}, {"blocked_topics": [" "]}],
)
def test_wrong_values_are_refused(hooks, settings):
    assert hooks.post("/api/eval/team", json=settings).status_code == 422


def test_broken_json_is_refused(hooks):
    assert hooks.post("/api/eval/team", content="{rpm: 5").status_code == 422


def test_hooks_can_be_switched_off(control_api, hooks, monkeypatch):
    _, app = control_api
    monkeypatch.setattr(app.state, "config", replace(app.state.config, eval_hooks=False))
    assert hooks.post("/api/eval/team").status_code == 404
    assert hooks.get("/api/eval/providers").status_code == 404
