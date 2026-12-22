"""Part 1: normal answers, streaming, tool calls and errors, through the official OpenAI client."""

import time

import httpx
import openai
import pytest

from tests import fake_provider

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}},
        },
    }
]


def ask(text: str) -> list[dict]:
    return [{"role": "user", "content": text}]


def test_normal_answer(client):
    answer = client.chat.completions.create(model="auto", messages=ask("echo hello there"))
    assert answer.choices[0].message.content == "echo hello there"
    assert answer.usage.prompt_tokens == 10
    assert answer.usage.completion_tokens == 5


def test_streamed_answer(client):
    chunks = list(client.chat.completions.create(model="auto", messages=ask("echo hello there"), stream=True))
    pieces = [chunk.choices[0].delta.content for chunk in chunks if chunk.choices[0].delta.content]
    assert pieces == ["echo", " hello", " there"]
    assert chunks[-1].choices[0].finish_reason == "stop"


def test_stream_shows_usage_only_when_asked(client):
    hidden = list(client.chat.completions.create(model="auto", messages=ask("echo hi"), stream=True))
    assert all(chunk.usage is None for chunk in hidden)

    shown = list(
        client.chat.completions.create(
            model="auto", messages=ask("echo hi"), stream=True, stream_options={"include_usage": True}
        )
    )
    assert shown[-1].usage.total_tokens == 15


def test_tool_call_and_its_result(client):
    messages = ask("where is my order?")
    first = client.chat.completions.create(model="auto", messages=messages, tools=TOOLS)
    call = first.choices[0].message.tool_calls[0]
    assert first.choices[0].finish_reason == "tool_calls"
    assert call.function.name == "get_order"

    messages += [first.choices[0].message, {"role": "tool", "tool_call_id": call.id, "content": "delivered"}]
    second = client.chat.completions.create(model="auto", messages=messages, tools=TOOLS)
    assert second.choices[0].message.content == "delivered"


def test_streamed_tool_call(client):
    chunks = client.chat.completions.create(model="auto", messages=ask("order?"), tools=TOOLS, stream=True)
    calls = [call for chunk in chunks for call in chunk.choices[0].delta.tool_calls or []]
    assert calls[0].function.name == "get_order"
    assert "".join(call.function.arguments for call in calls) == '{"order_id": "ORD-1"}'


def test_unknown_model_is_replaced_and_other_settings_are_passed_on(client):
    client.chat.completions.create(model="no-such-model", messages=ask("echo hi"), temperature=0.3)
    assert fake_provider.received[-1]["model"] == "fake-small"
    assert fake_provider.received[-1]["temperature"] == 0.3


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic abc"}])
def test_wrong_key_gets_401(gateway, headers):
    reply = httpx.post(f"{gateway[0]}/v1/chat/completions", json={"messages": ask("hi")}, headers=headers)
    assert reply.status_code == 401
    assert reply.json()["error"]["code"] == "invalid_api_key"


@pytest.mark.parametrize("body", ["not json", "[]", "{}", '{"messages": []}', '{"messages": ["hi"]}'])
def test_wrong_body_gets_400(gateway, body):
    url, key = gateway
    reply = httpx.post(f"{url}/v1/chat/completions", content=body, headers={"Authorization": f"Bearer {key}"})
    assert reply.status_code == 400
    assert reply.json()["error"]["type"] == "invalid_request_error"


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("text", "status"), [("fail 500", 503), ("fail 429", 503), ("fail 401", 503), ("hang", 503), ("fail 400", 400)]
)
def test_provider_failure_becomes_a_clear_status(client, text, status, stream):
    with pytest.raises(openai.APIStatusError) as caught:
        client.chat.completions.create(model="auto", messages=ask(text), stream=stream)
    assert caught.value.status_code == status


def test_failure_in_the_middle_of_a_stream_is_reported(client):
    received = []
    with pytest.raises(openai.APIError, match="stopped in the middle"):
        for chunk in client.chat.completions.create(model="auto", messages=ask("cut off"), stream=True):
            received.append(chunk.choices[0].delta.content)
    assert received[-2:] == ["cut", " off"]


def test_provider_call_stops_when_the_client_leaves(client):
    stream = client.chat.completions.create(model="auto", messages=ask("slow"), stream=True)
    next(iter(stream))
    assert fake_provider.open_streams == 1
    stream.close()
    for _ in range(30):
        if fake_provider.open_streams == 0:
            return
        time.sleep(0.1)
    pytest.fail("the gateway kept the provider call open")
