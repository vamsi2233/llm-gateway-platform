"""Runs the steps of a request in order.

So far there are steps 6, 7 and a simple 8. Step 1, the key, is in api/auth.py.
"""

import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing

from gateway.core.context import RequestContext
from gateway.providers.base import ProviderAnswer, ProviderError
from gateway.routing.fallback import FallbackCaller, ModelCall
from gateway.routing.router import Router

log = logging.getLogger("gateway")


class GatewayService:
    def __init__(self, router: Router, caller: FallbackCaller):
        self._router = router
        self._caller = caller

    async def answer(self, ctx: RequestContext) -> dict:
        """Return the whole answer at once."""
        try:
            call = self._prepare(ctx)
            answer = await self._caller.complete(call)  # step 7
            ctx.usage = answer.usage
            ctx.outcome = "ok"
            return answer.body
        except ProviderError as error:
            ctx.outcome = error.reason
            raise
        finally:
            self._record(ctx)

    async def stream(self, ctx: RequestContext) -> AsyncIterator[dict]:
        """Yield the answer piece by piece."""
        try:
            call = self._prepare(ctx)
            async with aclosing(self._caller.stream(call)) as pieces:  # step 7
                async for piece in pieces:
                    ctx.usage = piece.usage or ctx.usage
                    chunk = self._chunk_for_client(piece, ctx)
                    if chunk is not None:
                        yield chunk
            ctx.outcome = "ok"
        except ProviderError as error:
            ctx.outcome = error.reason
            raise
        finally:
            self._record(ctx)

    def _prepare(self, ctx: RequestContext) -> ModelCall:
        """The steps before the call. Both kinds of answer need the same ones."""
        ctx.outcome = "no_model"
        ctx.route, models = self._router.order(ctx.team, ctx.body)  # step 6
        ctx.outcome = "client_left"
        return ModelCall(models, ctx.body, ctx.attempts, ctx.failing_provider)

    def _chunk_for_client(self, piece: ProviderAnswer, ctx: RequestContext) -> dict | None:
        """We always ask providers for token counts. Hide them if the client did not ask."""
        if piece.usage is None or ctx.wants_usage:
            return piece.body
        chunk = {key: value for key, value in piece.body.items() if key != "usage"}
        return chunk if chunk.get("choices") else None

    def _record(self, ctx: RequestContext) -> None:
        """Step 8. For now a log line, never with the messages themselves."""
        log.info(
            "request=%s team=%s route=%s outcome=%s tries=%s input_tokens=%s output_tokens=%s ms=%.0f",
            ctx.request_id,
            ctx.team.id,
            ctx.route.name if ctx.route else "-",
            ctx.outcome,
            ",".join(f"{attempt.model.provider.name}:{attempt.outcome}" for attempt in ctx.attempts) or "-",
            ctx.usage.input_tokens if ctx.usage else "-",
            ctx.usage.output_tokens if ctx.usage else "-",
            (time.perf_counter() - ctx.started_at) * 1000,
        )
