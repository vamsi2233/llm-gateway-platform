"""The admin page for teams: what is changed there must reach the gateway."""

import time
import uuid

import httpx
import pytest

from tests.conftest import REDIS_URL, run_sql


@pytest.fixture
def ask_with(gateway):
    def ask(key: str, text: str = "hello") -> httpx.Response:
        return httpx.post(
            f"{gateway[0]}/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": text}]},
        )

    return ask


def wait_for(check):
    """The gateway hears about a change through Redis, which takes a moment."""
    for _ in range(40):
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("the gateway did not notice the change")


@pytest.fixture
def new_team(admin):
    def create(**settings) -> tuple[dict, str]:
        name = f"page-{uuid.uuid4()}"
        answer = admin.post("/api/admin/teams", json={"name": name, "cache_enabled": False, **settings})
        assert answer.status_code == 200, answer.text
        return find_team(admin, name), answer.json()["api_key"]

    return create


def find_team(admin, name: str) -> dict:
    [team] = [team for team in admin.get("/api/admin/teams").json()["teams"] if team["name"] == name]
    return team


def settings_of(team: dict, **changes) -> dict:
    fields = ("policy", "monthly_inr", "monthly_tokens", "blocked_topics")
    return {"rpm": 60, "cache_enabled": False, **{field: team[field] for field in fields}, **changes}


def test_create_a_team(admin, new_team, ask_with):
    team, key = new_team(rpm=7, policy="fastest", monthly_inr=12.5, blocked_topics=[" politics "])
    assert (team["policy"], team["monthly_inr"], team["monthly_tokens"]) == ("fastest", 12.5, None)
    assert (team["blocked_topics"], team["keys"][0]["rpm"]) == (["politics"], 7)
    assert key not in str(team)  # only the first characters
    assert ask_with(key).status_code == 200
    assert admin.post("/api/admin/teams", json={"name": team["name"]}).status_code == 409


@pytest.mark.parametrize(
    "wrong",
    [
        {"name": " "},
        {"rpm": 0},
        {"policy": "random"},
        {"monthly_inr": -1},
        {"cache_threshold": 2},
        {"blocked_topics": [""]},
    ],
)
def test_wrong_settings_are_refused(admin, wrong):
    assert admin.post("/api/admin/teams", json={"name": f"page-{uuid.uuid4()}", **wrong}).status_code == 422


def test_a_change_reaches_the_gateway_at_once(admin, new_team, ask_with):
    team, key = new_team()
    path = f"/api/admin/teams/{team['id']}"
    assert ask_with(key).status_code == 200

    assert admin.post(path, json=settings_of(team, monthly_inr=0)).status_code == 200
    wait_for(lambda: ask_with(key).status_code == 429)
    assert ask_with(key).json()["error"]["code"] == "cost_budget_exceeded"

    assert admin.post(path, json=settings_of(team, blocked_topics=["cricket"])).status_code == 200
    wait_for(lambda: ask_with(key).status_code == 200)
    assert ask_with(key, "who won the cricket match").status_code == 400

    assert admin.post(path, json=settings_of(team, rpm=1)).status_code == 200
    wait_for(lambda: ask_with(key).status_code == 429)
    assert find_team(admin, team["name"])["keys"][0]["rpm"] == 1
    assert admin.post("/api/admin/teams/999999999", json=settings_of(team)).status_code == 404


def test_a_second_key_and_switching_off_the_first(admin, new_team, ask_with):
    team, first = new_team(rpm=9)
    path = f"/api/admin/teams/{team['id']}/keys"
    second = admin.post(path, json={}).json()["api_key"]
    keys = find_team(admin, team["name"])["keys"]
    assert [key["rpm"] for key in keys] == [9, 9]
    assert ask_with(first).status_code == ask_with(second).status_code == 200

    revoke = f"{path}/{keys[0]['id']}/revoke"
    assert admin.post(revoke, json={}).status_code == 200
    wait_for(lambda: ask_with(first).status_code == 401)
    assert ask_with(second).status_code == 200
    assert admin.post(revoke, json={}).status_code == 404  # already off
    assert admin.post("/api/admin/teams/999999999/keys", json={}).status_code == 404

    other, _ = new_team()
    wrong_team = f"/api/admin/teams/{other['id']}/keys/{keys[1]['id']}/revoke"
    assert admin.post(wrong_team, json={}).status_code == 404


def test_each_route_has_its_own_policy(admin, new_team, gateway):
    team, key = new_team(policy="cheapest")
    path = f"/api/admin/teams/{team['id']}/routes"

    def route_used(model: str) -> str:
        reply = httpx.post(
            f"{gateway[0]}/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": [{"role": "user", "content": "hello"}]},
        )
        assert reply.status_code == 200
        return reply.headers["x-tomato-route"]

    assert route_used("reports") == "default"  # the gateway doesn't know this name yet
    assert admin.post(path, json={"name": "reports", "policy": "best"}).status_code == 200
    wait_for(lambda: route_used("reports") == "reports")
    assert route_used("auto") == "default"

    assert admin.post(path, json={"name": "reports", "policy": "fastest"}).status_code == 200
    [route] = find_team(admin, team["name"])["routes"]
    assert (route["name"], route["policy"]) == ("reports", "fastest")

    other, _ = new_team()
    assert admin.post(f"/api/admin/teams/{other['id']}/routes/{route['id']}/remove", json={}).status_code == 404
    assert admin.post(f"{path}/{route['id']}/remove", json={}).status_code == 200
    wait_for(lambda: route_used("reports") == "default")
    assert admin.post(f"{path}/{route['id']}/remove", json={}).status_code == 404
    assert find_team(admin, team["name"])["routes"] == []

    assert admin.post(path, json={"name": "reports", "policy": "best"}).status_code == 200  # it can come back
    wait_for(lambda: route_used("reports") == "reports")


@pytest.mark.parametrize("name", ["auto", "default", "", "Reports", "gemini-3.1-flash-lite", "a/b"])
def test_wrong_route_names_are_refused(admin, new_team, name):
    team, _ = new_team()
    path = f"/api/admin/teams/{team['id']}/routes"
    assert admin.post(path, json={"name": name, "policy": "best"}).status_code == 422


def test_nobody_can_switch_off_the_refund_agent(admin):
    from scripts import seed_refund_agent
    from shared.redis import connect_redis

    run_sql(lambda pool: seed_refund_agent.seed(pool, connect_redis(REDIS_URL), "tmt_refund-agent-in-tests"))
    team = find_team(admin, "refund-agent")
    assert team["is_ours"]
    path = f"/api/admin/teams/{team['id']}/keys"
    assert admin.post(path, json={}).status_code == 409
    assert admin.post(f"{path}/{team['keys'][0]['id']}/revoke", json={}).status_code == 409


def test_usage_of_this_month(admin, new_team):
    team, _ = new_team()
    assert (team["used_inr"], team["used_tokens"]) == (0, 0)

    async def insert(pool):
        await pool.execute(
            """
            INSERT INTO traces (request_id, created_at, team_id, status_code, latency_ms, cost_inr, input_tokens, output_tokens)
            SELECT gen_random_uuid(), time, $1, 200, 5, 0.5, 30, 12
            FROM unnest(ARRAY[now(), now() - interval '40 days']) AS time
            """,
            team["id"],
        )

    run_sql(insert)
    team = find_team(admin, team["name"])
    assert (team["used_inr"], team["used_tokens"]) == (0.5, 42)
