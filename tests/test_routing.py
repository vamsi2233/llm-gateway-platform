"""Which model goes first: policies, routes and what each model can do."""

from dataclasses import replace

import pytest

from gateway.errors import GatewayError
from gateway.providers.base import Provider
from gateway.providers.catalog import Model, ModelCatalog
from gateway.routing.router import Router, alternate_providers
from gateway.routing.stats import ModelStats
from gateway.settings.team_settings import Route, Team


class NamedProvider(Provider):
    def __init__(self, name: str):
        self.name = name

    async def complete(self, body): ...

    def stream(self, body): ...


def model(id: int, provider: str, output_price: float = 10, quality: float = 0.5, tools=True, json=True) -> Model:
    return Model(id, f"model-{id}", NamedProvider(provider), tools, json, 1, output_price, quality)


CHEAP = model(1, "a", output_price=10, quality=0.6)
SMART = model(2, "b", output_price=50, quality=0.9)


def order(models, policy="cheapest", stats=None, allowed=(), **body) -> list[int]:
    """The ids of the models, in the order the router would try them."""
    routes = (
        Route(1, "default", policy, True, frozenset(allowed)),
        Route(2, "reports", "best", False, frozenset()),
    )
    team = Team(1, "team", 1, 60, routes)
    body = {"messages": [{"role": "user", "content": "hello"}], **body}
    result = Router(ModelCatalog(models), stats or ModelStats()).order(team.find_route(body.get("model", "auto")), body)
    return [model.id for model in result]


def test_cheapest():
    assert order([SMART, CHEAP]) == [1, 2]


def test_cheapest_counts_how_much_a_model_writes():
    stats = ModelStats()
    for _ in range(5):
        stats.add_output_tokens(CHEAP.id, 450)  # it thinks a lot, so it is not the cheapest after all
        stats.add_output_tokens(SMART.id, 5)
    assert order([SMART, CHEAP], stats=stats) == [2, 1]
    assert order([SMART, CHEAP], stats=stats, max_tokens=5) == [1, 2]


def test_a_model_without_numbers_is_assumed_to_write_as_much_as_the_others():
    stats = ModelStats()
    for _ in range(5):
        stats.add_output_tokens(SMART.id, 5)
    assert order([SMART, CHEAP], stats=stats) == [1, 2]


def test_fastest_uses_the_middle_wait_and_keeps_streams_apart():
    stats = ModelStats()
    for wait in (100, 110, 9000):  # one slow call does not matter
        stats.add_wait(SMART.id, streamed=True, wait_ms=wait)
        stats.add_wait(CHEAP.id, streamed=True, wait_ms=500)
    stats.add_wait(SMART.id, streamed=False, wait_ms=3000)
    stats.add_wait(CHEAP.id, streamed=False, wait_ms=1000)
    assert order([SMART, CHEAP], "fastest", stats, stream=True) == [2, 1]
    assert order([SMART, CHEAP], "fastest", stats) == [1, 2]


def test_fastest_tries_a_model_it_knows_nothing_about():
    stats = ModelStats()
    stats.add_wait(CHEAP.id, streamed=False, wait_ms=10)
    assert order([SMART, CHEAP], "fastest", stats) == [2, 1]


def test_best_quality_and_equal_scores_go_to_the_cheaper_one():
    assert order([CHEAP, SMART], "best") == [2, 1]
    assert order([model(3, "c", output_price=99), model(4, "d", output_price=5)], "best") == [4, 3]


def test_route_name_model_name_and_unknown_name():
    assert order([CHEAP, SMART], model="reports") == [2, 1], "a route name uses that route's policy"
    assert order([CHEAP, SMART], model="model-2") == [2, 1], "a real model goes first, the other is its backup"
    assert order([CHEAP, SMART], model="gpt-whatever") == [1, 2], "any other name uses the default route"


def test_route_can_limit_the_models():
    assert order([CHEAP, SMART], allowed=[2]) == [2]
    assert order([CHEAP, SMART], allowed=[2], model="model-1") == [2]


def test_only_models_that_can_do_the_job():
    basic = model(3, "c", output_price=1, tools=False, json=False)
    assert order([basic, CHEAP]) == [3, 1]
    assert order([basic, CHEAP], tools=[{}]) == [1]
    assert order([basic, CHEAP], response_format={"type": "json_schema"}) == [1]
    with pytest.raises(GatewayError):
        order([basic], tools=[{}])


def test_a_backup_provider_goes_last_unless_the_client_names_its_model():
    backup = replace(model(3, "c", output_price=1, quality=1), backup_only=True)  # the best and the cheapest
    for policy in ("cheapest", "fastest", "best"):
        assert order([backup, SMART, CHEAP], policy)[-1] == 3
    assert order([backup, SMART, CHEAP], model="model-3") == [3, 1, 2]


def test_second_choice_comes_from_another_provider():
    models = [model(1, "a"), model(2, "a"), model(3, "b"), model(4, "b")]
    assert [each.id for each in alternate_providers(models)] == [1, 3, 2, 4]
