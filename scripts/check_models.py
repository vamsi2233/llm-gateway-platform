"""Ask every model we have a key for six short questions: python -m scripts.check_models

It calls the providers directly, so it shows what they really support. Each run costs a few tokens.
"""

import asyncio
import json
import time

import httpx

from gateway.providers.base import ProviderError
from gateway.providers.catalog import Model, load_catalog
from shared.config import load_config
from shared.db import connect

TOOL = {
    "type": "function",
    "function": {
        "name": "get_order",
        "description": "Look up an order",
        "parameters": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}},
            "required": ["order_id"],
        },
    },
}
CITY_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "city",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    },
}


def request(model: Model, text: str, **extra) -> dict:
    messages = [{"role": "user", "content": text}]
    return {**model.extra_body, "model": model.name, "messages": messages, "max_tokens": 1000, **extra}


async def normal_answer(model: Model) -> str:
    answer = await model.provider.complete(request(model, "Say hello in three words."))
    text = answer.body["choices"][0]["message"]["content"]
    assert text, "the answer was empty"
    assert answer.usage, "no token counts"
    return f"{text!r}, usage: {json.dumps(answer.body['usage'])}"


async def streamed_answer(model: Model) -> str:
    start, first_ms, pieces, usage = time.perf_counter(), None, 0, None
    async for piece in model.provider.stream(request(model, "Count from 1 to 20.")):
        first_ms = first_ms or (time.perf_counter() - start) * 1000
        pieces += 1
        usage = piece.usage or usage
    assert pieces > 3, f"only {pieces} pieces, so it does not really stream"
    assert usage, "no token counts"
    total_ms = (time.perf_counter() - start) * 1000
    return f"{pieces} pieces, first after {first_ms:.0f} ms, all after {total_ms:.0f} ms"


async def tool_call(model: Model) -> str:
    answer = await model.provider.complete(request(model, "Where is order ORD-1?", tools=[TOOL]))
    call = answer.body["choices"][0]["message"]["tool_calls"][0]["function"]
    return f"{call['name']}({json.loads(call['arguments'])})"


async def streamed_tool_call(model: Model) -> str:
    name, arguments = "", ""
    async for piece in model.provider.stream(request(model, "Where is order ORD-1?", tools=[TOOL])):
        for choice in piece.body.get("choices") or []:
            for call in (choice.get("delta") or {}).get("tool_calls") or []:
                assert "index" in call, "a tool call has no index, and OpenAI clients need it"
                name += call["function"].get("name") or ""
                arguments += call["function"].get("arguments") or ""
    return f"{name}({json.loads(arguments)})"


async def tool_result_from_another_model(model: Model) -> str:
    """After a fallback, a model has to continue a conversation in which another model asked for the tool."""
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "get_order", "arguments": '{"order_id": "ORD-1"}'},
    }
    if model.provider.name != "google":
        call["extra_content"] = {"google": {"thought_signature": "abc"}}  # as if Gemini had asked for it
    body = request(model, "Where is order ORD-1?", tools=[TOOL])
    body["messages"] += [
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": '{"status": "delivered"}'},
    ]
    answer = await model.provider.complete(body)
    text = answer.body["choices"][0]["message"]["content"]
    assert text, "the answer was empty"
    return repr(text[:80])


async def json_answer(model: Model) -> str:
    body = request(model, "What is the capital of France?", response_format=CITY_SCHEMA)
    answer = await model.provider.complete(body)
    data = json.loads(answer.body["choices"][0]["message"]["content"])
    assert list(data) == ["city"], f"wrong shape: {data}"
    return str(data)


CHECKS = (
    normal_answer,
    streamed_answer,
    tool_call,
    streamed_tool_call,
    tool_result_from_another_model,
    json_answer,
)


async def main() -> None:
    config = load_config()
    pool = await connect(config.database_url)
    async with httpx.AsyncClient(timeout=None) as client:
        catalog = await load_catalog(pool, client, config)
        if not catalog.models:
            print("No models. Check that the key is in .env and that PROVIDERS_FILE is right.")
        for model in catalog.models:
            print(f"\n{model.provider.name}: {model.name}")
            for check in CHECKS:
                try:
                    result = "OK     " + await check(model)
                except ProviderError as error:
                    result = f"FAILED {error.reason}: {error.message}"
                except (AssertionError, KeyError, IndexError, TypeError, ValueError) as error:
                    result = f"FAILED {type(error).__name__}: {error}"
                print(f"  {check.__name__.replace('_', ' '):32} {result}")
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
