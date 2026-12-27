"""A/B tests, with the real gateway and database. 'fake-small' is model A and 'fake-large' is model B."""

import time
import uuid

import httpx
import pytest

from control_api.teams.create import CacheSettings, create_team
from gateway.routing.ab_test import AbTest
from tests import fake_provider
from tests.conftest import run_sql

MODELS = {"A": "fake-small", "B": "fake-large"}


@pytest.fixture
def team(gateway):
    """A new team with a cache: its name and its key."""
    name = f"ab-{uuid.uuid4()}"
    return name, run_sql(lambda pool: create_team(pool, name, rpm=10_000, cache=CacheSettings(enabled=True)))


@pytest.fixture
def start(admin, team):
    def start_test(percent_b: int = 50, model_b: str = "fake-large", **changes) -> int:
        wanted = {"team": team[0], "model_a": "fake-small", "model_b": model_b, "percent_b": percent_b, **changes}
        status = admin.post("/api/admin/ab-tests/start", json=wanted).status_code
        time.sleep(0.1)  # the gateway hears about it through Redis
        return status

    return start_test


@pytest.fixture
def ask(gateway, team):
    def send(conversation: str | None = None, text: str | None = None, model="auto", **headers) -> httpx.Response:
        headers = {"Authorization": f"Bearer {team[1]}", "X-Tomato-Cache": "off", **headers}
        if conversation:
            headers["X-Conversation-Id"] = conversation
        body = {"model": model, "messages": [{"role": "user", "content": text or f"question {uuid.uuid4()}"}]}
        return httpx.post(f"{gateway[0]}/v1/chat/completions", headers=headers, json=body)

    return send


@pytest.fixture
def groups(admin, team, saved_trace):
    """The report of the newest test: the row of A and the row of B, after this answer's trace is saved."""

    def read(last: httpx.Response) -> list[dict]:
        saved_trace(last.headers["X-Request-Id"])
        rows = [row for row in admin.get("/api/admin/ab-tests").json()["groups"] if row["team"] == team[0]]
        assert [row["ab_group"] for row in rows[:2]] == ["A", "B"]
        return rows[:2]

    return read


def talk_in(group: str, ask) -> tuple[str, httpx.Response]:
    """Start conversations until one lands in this group."""
    for number in range(50):
        response = ask(f"talk-{number}")
        if response.headers["X-Tomato-Ab-Group"] == group:
            return f"talk-{number}", response
    pytest.fail(f"no conversation is in group {group}")


def test_the_share_is_right_and_a_conversation_keeps_its_group():
    test = AbTest(1, model_a=10, model_b=20, percent_b=10)
    chosen = [test.choose_group(f"talk-{number}") for number in range(10_000)]
    assert 900 < chosen.count("B") < 1100
    assert chosen == [test.choose_group(f"talk-{number}") for number in range(10_000)]
    assert (test.model_of("A"), test.model_of("B")) == (10, 20)
    other = AbTest(2, model_a=10, model_b=20, percent_b=10)
    assert chosen != [other.choose_group(f"talk-{number}") for number in range(10_000)]  # a new test, new groups


def test_each_group_gets_its_model(start, ask, groups):
    assert "X-Tomato-Ab-Group" not in ask().headers
    assert start() == 200
    for group, model in MODELS.items():
        talk, response = talk_in(group, ask)
        assert response.headers["X-Tomato-Model"] == model
        for _ in range(3):
            response = ask(talk)
            assert (response.headers["X-Tomato-Ab-Group"], response.headers["X-Tomato-Model"]) == (group, model)
    a, b = groups(response)
    assert (a["model"], b["model"]) == ("fake-small", "fake-large")
    assert a["requests"] >= 4 and b["requests"] >= 4
    assert a["failed"] == b["failed"] == a["fallbacks"] == b["fallbacks"] == 0
    assert 0 < a["cost_inr"] < b["cost_inr"]
    assert a["p50_ms"] <= a["p95_ms"]


def test_a_model_that_the_client_names_is_not_part_of_the_test(start, ask):
    start(percent_b=99)
    response = ask(model="fake-small")
    assert response.headers["X-Tomato-Model"] == "fake-small"
    assert "X-Tomato-Ab-Group" not in response.headers


def test_another_model_answers_if_the_chosen_one_fails(start, ask, groups):
    start()
    talk, _ = talk_in("B", ask)
    fake_provider.broken["fake-backup"] = "fail 500"
    response = ask(talk)
    assert (response.status_code, response.headers["X-Tomato-Model"]) == (200, "fake-small")
    assert response.headers["X-Tomato-Ab-Group"] == "B"
    fake_provider.broken["fake"] = "fail 500"
    failed = ask(talk)
    assert failed.status_code == 503
    fake_provider.broken.clear()
    _, b = groups(ask(model="fake-small"))
    assert (b["fallbacks"], b["failed"]) == (1, 1)


def test_the_groups_do_not_share_cached_answers(start, ask):
    start()
    (talk_a, _), (talk_b, _) = talk_in("A", ask), talk_in("B", ask)
    question = "how do I change my delivery address?"

    def cache(talk: str) -> str:
        time.sleep(0.2)  # answers are saved in the background
        return ask(talk, question, **{"X-Tomato-Cache": "on"}).headers["X-Tomato-Cache"]

    assert [cache(talk_a), cache(talk_a), cache(talk_b), cache(talk_b)] == ["miss", "hit", "miss", "hit"]


def test_a_new_test_ends_the_old_one_and_stop_ends_the_last(admin, team, start, ask):
    start()
    start(percent_b=99)
    rows = [row for row in admin.get("/api/admin/ab-tests").json()["groups"] if row["team"] == team[0]]
    assert [(row["percent_b"], bool(row["ended_at"])) for row in rows[::2]] == [(99, False), (50, True)]
    assert admin.post("/api/admin/ab-tests/stop", json={"id": rows[0]["id"]}).status_code == 200
    time.sleep(0.1)
    assert "X-Tomato-Ab-Group" not in ask().headers


def test_wrong_settings(start):
    assert start(percent_b=0) == start(percent_b=100) == 422
    assert start(model_b="fake-small") == 400
    assert start(model_b="unknown") == start(team="unknown") == start(team="eval-runner") == 404
