"""Part 2 through the real gateway: one provider fails, and the client must not notice."""

import openai
import pytest

from tests import fake_provider
from tests.test_chat import TOOLS, ask

FAIL_FIRST = {"X-Tomato-Chaos": "fail-provider=fake"}


def call(client, text="echo hi", stream=False, headers=None, **extra):
    """Returns the text of the answer and the response headers."""
    reply = client.chat.completions.with_raw_response.create(
        model="auto", messages=ask(text), stream=stream, extra_headers=headers or {}, **extra
    )
    result = reply.parse()
    if stream:
        return "".join(chunk.choices[0].delta.content or "" for chunk in result), reply.headers
    return result.choices[0].message.content, reply.headers


def providers_called() -> list[str]:
    return [request["provider"] for request in fake_provider.received]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("problem", "calls"),
    [
        ("fail 500", ["fake", "fake", "fake-backup"]),  # a server error gets a second chance
        ("fail 429", ["fake", "fake-backup"]),
        ("fail 401", ["fake", "fake-backup"]),
        ("hang", ["fake", "fake-backup"]),
    ],
)
def test_another_provider_answers(client, problem, calls, stream):
    fake_provider.broken["fake"] = problem
    text, headers = call(client, stream=stream)
    assert text == "echo hi"
    assert headers["x-tomato-provider"] == "fake-backup"
    assert headers["x-tomato-fallback"] == "true"
    assert providers_called() == calls


def test_no_fallback_when_all_is_well(client):
    _, headers = call(client)
    assert headers["x-tomato-provider"] == "fake"
    assert headers["x-tomato-fallback"] == "false"


def test_wrong_request_is_not_sent_to_another_provider(client):
    with pytest.raises(openai.BadRequestError):
        call(client, "fail 400")
    assert providers_called() == ["fake"]


def test_no_switch_after_the_first_piece(client):
    fake_provider.broken["fake"] = "cut off"
    with pytest.raises(openai.APIError, match="stopped in the middle"):
        call(client, stream=True)
    assert providers_called() == ["fake"]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("failing", ["fake", "fake-backup"])
def test_chaos_header(client, failing, stream):
    for _ in range(8):  # more than enough to open the chaos breaker
        text, headers = call(client, stream=stream, headers={"X-Tomato-Chaos": f"fail-provider={failing}"})
        assert text == "echo hi"
        assert headers["x-tomato-provider"] != failing
    assert failing not in providers_called(), "a simulated failure must not cost a real call"


def test_chaos_header_with_tools(client):
    reply = client.chat.completions.create(model="auto", messages=ask("order?"), tools=TOOLS, extra_headers=FAIL_FIRST)
    assert reply.choices[0].message.tool_calls[0].function.name == "get_order"


def test_chaos_does_not_block_the_provider_for_others(client):
    for _ in range(8):
        call(client, headers=FAIL_FIRST)
    _, headers = call(client)
    assert headers["x-tomato-provider"] == "fake"


@pytest.mark.parametrize("header", ["fail-provider=unknown", "fail-provider=", "nonsense"])
def test_unknown_chaos_header_changes_nothing(client, header):
    _, headers = call(client, headers={"X-Tomato-Chaos": header})
    assert headers["x-tomato-provider"] == "fake"


def test_open_breaker_skips_the_provider(client):
    fake_provider.broken["fake"] = "fail 429"
    for _ in range(5):
        call(client)
    fake_provider.received.clear()
    _, headers = call(client)
    assert providers_called() == ["fake-backup"]
    assert headers["x-tomato-fallback"] == "true"


def test_skipped_provider_is_tried_when_nothing_else_works(client):
    fake_provider.broken["fake"] = "fail 429"
    for _ in range(5):
        call(client)
    fake_provider.broken.clear()  # it works again, but its breaker is still open
    text, headers = call(client, headers={"X-Tomato-Chaos": "fail-provider=fake-backup"})
    assert text == "echo hi"
    assert headers["x-tomato-provider"] == "fake"


def test_clear_error_when_every_provider_fails(client):
    fake_provider.broken.update({"fake": "fail 500", "fake-backup": "fail 429"})
    with pytest.raises(openai.InternalServerError) as caught:
        call(client)
    assert caught.value.status_code == 503
    assert caught.value.code == "provider_unavailable"
