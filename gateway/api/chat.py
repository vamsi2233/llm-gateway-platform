"""The OpenAI-compatible endpoint. It knows about HTTP and leaves the rest to the service."""

import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from gateway.api.auth import require_team
from gateway.api.errors import error_body
from gateway.core.context import RequestContext
from gateway.errors import GatewayError
from gateway.settings.team_settings import Team

router = APIRouter()


@router.post("/v1/chat/completions")
async def chat_completions(request: Request, team: Annotated[Team, Depends(require_team)]):
    service = request.app.state.service
    ctx = RequestContext(
        team,
        await read_body(request),
        failing_provider=read_chaos_header(request),
        may_use_cache=request.headers.get("X-Tomato-Cache", "").lower() != "off",
        conversation_id=request.headers.get("X-Conversation-Id"),
    )

    if not ctx.is_stream:
        answer = await service.answer(ctx)
        return JSONResponse(answer, headers=info_headers(ctx))

    # Wait for the first piece before replying. If the provider fails before that,
    # the client still gets a normal error status.
    chunks = service.stream(ctx)
    first = await anext(chunks)
    return StreamingResponse(to_sse(first, chunks), media_type="text/event-stream", headers=info_headers(ctx))


async def read_body(request: Request) -> dict:
    """Check only what we need. Everything else is passed on to the provider."""
    try:
        body = await request.json()
    except ValueError:
        raise GatewayError(400, "invalid_json", "the body is not valid JSON") from None
    messages = body.get("messages") if isinstance(body, dict) else None
    if isinstance(body, dict) and "prompt" in body and not messages:
        messages = [{}]  # a saved prompt can be used without messages
    if not isinstance(messages, list) or not messages or not all(isinstance(item, dict) for item in messages):
        raise GatewayError(400, "invalid_messages", "'messages' must be a list with at least one message")
    if not isinstance(body.get("model", ""), str):
        raise GatewayError(400, "invalid_model", "'model' must be text")
    if not isinstance(body.get("stream_options") or {}, dict):
        raise GatewayError(400, "invalid_stream_options", "'stream_options' must be an object")
    return body


def read_chaos_header(request: Request) -> str | None:
    """'X-Tomato-Chaos: fail-provider=google' makes us treat google as failing for this request."""
    action, _, provider = request.headers.get("X-Tomato-Chaos", "").partition("=")
    return provider.strip() or None if action.strip().lower() == "fail-provider" else None


async def to_sse(first: dict, chunks: AsyncIterator[dict]) -> AsyncIterator[str]:
    """Server-sent events: each piece is one 'data:' line followed by an empty line."""
    async with aclosing(chunks):  # stops the provider call if the client leaves
        try:
            yield sse_event(first)
            async for chunk in chunks:
                yield sse_event(chunk)
            yield "data: [DONE]\n\n"
        except GatewayError as error:
            # The status was already sent, so the error has to travel inside the stream.
            yield sse_event(error_body(error))


def sse_event(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def info_headers(ctx: RequestContext) -> dict[str, str]:
    headers = {"X-Request-Id": ctx.request_id, "X-Tomato-Route": ctx.route.name, "X-Tomato-Cache": ctx.cache}
    if ctx.ab_group:
        headers["X-Tomato-Ab-Group"] = ctx.ab_group
    if ctx.cache_hit:
        return headers  # no model was called
    return {
        **headers,
        "X-Tomato-Provider": ctx.model.provider.name,
        "X-Tomato-Model": ctx.model.name,
        "X-Tomato-Fallback": "true" if ctx.used_fallback else "false",
    }
