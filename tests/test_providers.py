"""Details of single providers, tested without a network."""

import asyncio
import json

import httpx
import pytest

from gateway.providers.base import ProviderError
from gateway.providers.google import SKIP_CHECK, GoogleProvider
from gateway.providers.openai_compatible import OpenAICompatibleProvider
from shared.config import Config

CONFIG = Config(
    database_url="",
    redis_url="",
    embedding_model_folder="",
    platform_daily_inr=None,
    first_text_seconds=1,
    next_text_seconds=1,
    full_answer_seconds=1,
)
ANSWER = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}


def call(provider_class, body: dict, reply) -> tuple:
    """Send one request to a pretend provider. Returns the answer and what the provider received."""
    received = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(json.loads(request.content))
        return reply

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await provider_class("test", "http://test/v1", "key", client, CONFIG).complete(body)

    return asyncio.run(run()), received[0]


def conversation(*tool_calls: dict) -> dict:
    return {
        "model": "m",
        "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "tool_calls": [*tool_calls]}],
    }


def test_google_marks_tool_calls_from_other_models():
    body = conversation({"id": "1"}, {"id": "2"})
    _, received = call(GoogleProvider, body, httpx.Response(200, json=ANSWER))
    first, second = received["messages"][1]["tool_calls"]
    assert first["extra_content"]["google"]["thought_signature"] == SKIP_CHECK
    assert "extra_content" not in second
    assert "extra_content" not in body["messages"][1]["tool_calls"][0], "the client's own request must not change"


def test_google_keeps_its_own_signature():
    signed = {"id": "1", "extra_content": {"google": {"thought_signature": "real"}}}
    _, received = call(GoogleProvider, conversation(signed), httpx.Response(200, json=ANSWER))
    assert received["messages"][1]["tool_calls"] == [signed]


def test_error_message_inside_a_list_is_read():
    reply = httpx.Response(400, json=[{"error": {"message": "missing a signature"}}])
    with pytest.raises(ProviderError, match="missing a signature"):
        call(OpenAICompatibleProvider, conversation({"id": "1"}), reply)


@pytest.mark.parametrize(
    ("usage", "output_tokens"),
    [
        ({"prompt_tokens": 36, "completion_tokens": 46, "total_tokens": 82}, 46),
        ({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 40}, 30),  # 25 thinking tokens left out
        ({"prompt_tokens": 10, "completion_tokens": 5}, 5),
    ],
)
def test_thinking_tokens_are_counted(usage, output_tokens):
    answer, _ = call(
        OpenAICompatibleProvider, conversation({"id": "1"}), httpx.Response(200, json={**ANSWER, "usage": usage})
    )
    assert answer.usage.output_tokens == output_tokens


def test_google_streamed_tool_calls_get_a_number():
    def event(*calls, finish=None) -> str:
        return f"data: {json.dumps({'choices': [{'delta': {'tool_calls': calls}, 'finish_reason': finish}]})}\n\n"

    first = {"id": "1", "function": {"name": "get_order", "arguments": "{}"}}
    second = {"id": "2", "function": {"name": "check_policy", "arguments": "{}"}}
    text = event(first) + event(second, finish="tool_calls") + "data: [DONE]\n\n"

    async def run():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=text))
        async with httpx.AsyncClient(transport=transport) as client:
            provider = GoogleProvider("google", "http://test/v1", "key", client, CONFIG)
            return [piece.body async for piece in provider.stream(conversation())]

    calls = [chunk["choices"][0]["delta"]["tool_calls"][0] for chunk in asyncio.run(run())]
    assert [call["index"] for call in calls] == [0, 1]
