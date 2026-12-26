"""A small server that behaves like real LLM providers, so tests are free and need no keys.

The address contains the provider's name, so one server can play several providers.

The last message decides what happens:
  "fail 500"   answers with that error status
  "cut off"    stops in the middle of a stream
  "hang"       never answers
  "slow"       streams for a long time
  "echo ..."   any other text is sent back
A test can also put exact answers in 'replies'. They are used first, one for each request.
The reply "call get_order {...}" asks for that tool with those arguments.
If the request has tools, it asks for the first tool once, then answers with the tool's result.
"""

import asyncio
import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
received: list[dict] = []  # every request, so tests can check what the gateway sent
broken: dict[str, str] = {}  # provider name -> one of the texts above, to make only that provider fail
replies: list[str] = []
# For the load test: a real model needs time to start, and then writes word by word.
FIRST_WORD_SECONDS = float(os.environ.get("FAKE_FIRST_WORD_SECONDS", "0"))
NEXT_WORD_SECONDS = float(os.environ.get("FAKE_NEXT_WORD_SECONDS", "0"))
open_streams = 0  # so tests can check that the gateway hangs up


@app.post("/{provider}/v1/chat/completions")
async def chat_completions(provider: str, request: Request):
    body = await request.json()
    received.append({**body, "provider": provider})
    last = body["messages"][-1]
    is_scripted = bool(replies)
    text = broken.get(provider) or (replies.pop(0) if replies else last.get("content")) or ""

    if text.startswith("fail "):
        status = int(text.split()[1])
        return JSONResponse({"error": {"message": f"fake error {status}"}}, status_code=status)
    if text == "hang":
        await asyncio.sleep(60)

    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    wants_tool = is_scripted and text.startswith("call ")
    if wants_tool or (body.get("tools") and last["role"] != "tool" and not is_scripted):
        name, arguments = body["tools"][0]["function"]["name"], '{"order_id": "ORD-1"}'
        if wants_tool:
            _, name, arguments = text.split(" ", 2)
        call = {"id": "call_1", "type": "function", "function": {"name": name, "arguments": arguments}}
        message, finish = {"role": "assistant", "content": None, "tool_calls": [call]}, "tool_calls"
    else:
        message, finish = {"role": "assistant", "content": text}, "stop"

    if body.get("stream"):
        return StreamingResponse(stream(body["model"], message, finish, usage), media_type="text/event-stream")
    choice = {"index": 0, "message": message, "finish_reason": finish}
    return {
        "id": "fake",
        "object": "chat.completion",
        "created": 0,
        "model": body["model"],
        "choices": [choice],
        "usage": usage,
    }


async def stream(model: str, message: dict, finish: str, usage: dict):
    global open_streams
    open_streams += 1
    try:
        await asyncio.sleep(FIRST_WORD_SECONDS)
        yield ": this comment only keeps the connection open\n\n"
        yield event(model, {"role": "assistant", "content": ""})
        if message.get("tool_calls"):
            call = message["tool_calls"][0]
            arguments = call["function"]["arguments"]
            start = {**call, "index": 0, "function": {**call["function"], "arguments": ""}}
            yield event(model, {"tool_calls": [start]})
            for part in (arguments[:8], arguments[8:]):
                yield event(model, {"tool_calls": [{"index": 0, "function": {"arguments": part}}]})
        else:
            words = message["content"].split(" ")
            for number, word in enumerate(words):
                await asyncio.sleep(NEXT_WORD_SECONDS)
                yield event(model, {"content": word if number == 0 else " " + word})
            if message["content"] == "cut off":
                return
            if message["content"] == "slow":
                for _ in range(600):
                    await asyncio.sleep(0.1)
                    yield event(model, {"content": "."})
        yield event(model, {}, finish)
        yield event(model, None, usage=usage)
        yield "data: [DONE]\n\n"
    finally:
        open_streams -= 1


def event(model: str, delta: dict | None, finish: str | None = None, usage: dict | None = None) -> str:
    choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
    chunk = {"id": "fake", "object": "chat.completion.chunk", "created": 0, "model": model, "choices": choices}
    if usage:
        chunk["usage"] = usage
    return f"data: {json.dumps(chunk)}\n\n"
