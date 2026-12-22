"""Runs the steps of a request in order.

Part 1 has steps 6, 7 and 8 in their simplest form. Step 1, the key, is in api/auth.py.
"""

import logging
import time
from collections.abc import AsyncIterator

from gateway.core.context import RequestContext
from gateway.providers.base import ProviderAnswer, ProviderError
from gateway.providers.catalog import ModelCatalog

log = logging.getLogger("gateway")


class GatewayService:
    def __init__(self, catalog: ModelCatalog):
        self._catalog = catalog

    async def answer(self, ctx: RequestContext) -> dict:
        """Return the whole answer at once."""
        try:
            provider, body = self._prepare(ctx)
            answer = await provider.complete(body)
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
            provider, body = self._prepare(ctx)
            async for piece in provider.stream(body):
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

    def _prepare(self, ctx: RequestContext):
        """The steps before the call. Both kinds of answer need the same ones."""
        ctx.outcome = "no_model"
        ctx.model = self._catalog.pick(ctx.requested_model, ctx.needs_tools)  # step 6
        ctx.outcome = "client_left"
        return ctx.model.provider, {**ctx.body, "model": ctx.model.name}

    def _chunk_for_client(self, piece: ProviderAnswer, ctx: RequestContext) -> dict | None:
        """We always ask providers for token counts. Hide them if the client did not ask."""
        if piece.usage is None or ctx.wants_usage:
            return piece.body
        chunk = {key: value for key, value in piece.body.items() if key != "usage"}
        return chunk if chunk.get("choices") else None

    def _record(self, ctx: RequestContext) -> None:
        """Step 8. For now a log line, never with the messages themselves."""
        log.info(
            "request=%s team=%s model=%s outcome=%s input_tokens=%s output_tokens=%s ms=%.0f",
            ctx.request_id,
            ctx.team.id,
            ctx.model.name if ctx.model else "-",
            ctx.outcome,
            ctx.usage.input_tokens if ctx.usage else "-",
            ctx.usage.output_tokens if ctx.usage else "-",
            (time.perf_counter() - ctx.started_at) * 1000,
        )
