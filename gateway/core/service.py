"""Runs the eight steps of a request in order.

Step 1 starts in api/auth.py, which finds the team. Steps 2, 3 and 5 follow in parts 4 and 5.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager

from gateway.core.context import Charge, RequestContext
from gateway.core.streaming import AnswerBuilder, is_finished
from gateway.core.trace import build_trace
from gateway.errors import GatewayError, from_provider_error
from gateway.limits.base import Amount
from gateway.limits.limiter import Limiter
from gateway.providers.base import ProviderAnswer, ProviderError, Usage
from gateway.routing.fallback import FallbackCaller, ModelCall
from gateway.routing.policies import CHARACTERS_PER_TOKEN, estimate_input_tokens
from gateway.routing.router import Router
from gateway.tracing.recorder import TraceRecorder

log = logging.getLogger("gateway")


class GatewayService:
    def __init__(self, limiter: Limiter, router: Router, caller: FallbackCaller, recorder: TraceRecorder):
        self._limiter = limiter
        self._router = router
        self._caller = caller
        self._recorder = recorder
        self._background: set[asyncio.Task] = set()

    async def answer(self, ctx: RequestContext) -> dict:
        """Return the whole answer at once."""
        async with self._recorded(ctx):
            await self._before_call(ctx)
            answer = await self._caller.complete(self._new_call(ctx))  # step 7
            self._add_charge(ctx, answer.usage, characters=len(str(answer.body["choices"])))
            ctx.answer = answer.body
            await self._settle(ctx)
            ctx.is_done = True
            return ctx.answer

    async def stream(self, ctx: RequestContext) -> AsyncIterator[dict]:
        """Yield the answer piece by piece."""
        async with self._recorded(ctx):
            await self._before_call(ctx)
            last_chunks = []
            async with aclosing(self._chunks_from_model(ctx)) as chunks:
                async for chunk in chunks:
                    # Keep the end of the answer back until its cost is counted. A client that sends its
                    # next request straight away must already see the new budget.
                    if last_chunks or is_finished(chunk):
                        last_chunks.append(chunk)
                    else:
                        started_waiting = time.perf_counter()
                        yield chunk
                        ctx.client_wait_ms += (time.perf_counter() - started_waiting) * 1000
            await self._settle(ctx)
            ctx.is_done = True
            for chunk in last_chunks:
                yield chunk

    async def close(self) -> None:
        """Before the gateway stops, finish what still runs in the background."""
        if self._background:
            await asyncio.wait(self._background, timeout=5)
        await self._recorder.flush(seconds=5)

    async def _before_call(self, ctx: RequestContext) -> None:
        """The steps before the call. Whole and streamed answers need the same ones."""
        await self._limiter.check_rate(ctx.team)  # step 1
        model, usage = self._router.estimate(ctx.team, ctx.body)
        estimate = Amount(usage.input_tokens + usage.output_tokens, model.cost_micro_inr(usage))
        await self._limiter.hold_budget(ctx.team, ctx.request_id, estimate)  # step 4
        ctx.is_holding = True

    def _new_call(self, ctx: RequestContext) -> ModelCall:
        ctx.route, models = self._router.order(ctx.team, ctx.body)  # step 6
        call = ModelCall(models, ctx.body, ctx.failing_provider)
        ctx.calls.append(call)
        return call

    async def _chunks_from_model(self, ctx: RequestContext) -> AsyncIterator[dict]:
        """Step 7 for a stream. Whatever happens, we remember what the model wrote and what it cost."""
        usage, whole = None, AnswerBuilder()
        try:
            async with aclosing(self._caller.stream(self._new_call(ctx))) as pieces:
                async for piece in pieces:
                    whole.add(piece.body)
                    usage = piece.usage or usage
                    if piece.has_text and ctx.first_text_ms is None:
                        ctx.first_text_ms = ctx.ms_so_far()
                    chunk = _chunk_for_client(piece, ctx)
                    if chunk is not None:
                        yield chunk
        finally:
            ctx.answer = whole.answer()
            if ctx.answer:  # no answer at all means that no provider started to write, so nothing is billed
                self._add_charge(ctx, usage, whole.characters)

    def _add_charge(self, ctx: RequestContext, usage: Usage | None, characters: int) -> None:
        """Use the provider's token counts. If there are none, estimate them from the length of the text."""
        estimate = Usage(estimate_input_tokens(ctx.body), characters // CHARACTERS_PER_TOKEN + 1)
        ctx.charges.append(Charge(ctx.model, usage or estimate, estimated=usage is None))

    async def _settle(self, ctx: RequestContext) -> None:
        """Step 8, first half: replace the estimated cost with the real one."""
        if ctx.is_holding:
            ctx.is_holding = False
            real = Amount(ctx.usage.input_tokens + ctx.usage.output_tokens, ctx.cost_micro_inr)
            await self._limiter.settle(ctx.team, ctx.request_id, real)

    @asynccontextmanager
    async def _recorded(self, ctx: RequestContext):
        """Everything inside leaves a trace, whether it works, fails, or the client leaves."""
        try:
            yield
        except ProviderError as error:
            ctx.error = from_provider_error(error)
            raise ctx.error from error
        except GatewayError as error:
            ctx.error = error
            raise
        except Exception:
            ctx.error = GatewayError(500, "internal_error", "something went wrong in the gateway", "server_error")
            raise
        finally:
            if ctx.error:
                ctx.error.request_id = ctx.request_id
            # A task of its own, because this one may be stopping right now: the client has left.
            task = asyncio.create_task(self._finish(ctx))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            await asyncio.shield(task)

    async def _finish(self, ctx: RequestContext) -> None:
        await self._settle(ctx)
        trace = build_trace(ctx)
        self._recorder.add(trace)  # step 8, second half; the hot path ends here
        log.info(
            "request=%s team=%s status=%s error=%s tries=%s tokens=%s+%s ms=%s overhead_ms=%s",
            trace.request_id,
            trace.team_id,
            trace.status_code,
            trace.error_code or "-",
            ",".join(f"{attempt.model.provider.name}:{attempt.outcome}" for attempt in ctx.attempts) or "-",
            trace.input_tokens,
            trace.output_tokens,
            trace.latency_ms,
            trace.overhead_ms,
        )


def _chunk_for_client(piece: ProviderAnswer, ctx: RequestContext) -> dict | None:
    """We always ask providers for token counts. Hide them if the client did not ask."""
    if piece.usage is None or ctx.wants_usage:
        return piece.body
    chunk = {key: value for key, value in piece.body.items() if key != "usage"}
    return chunk if chunk.get("choices") else None
