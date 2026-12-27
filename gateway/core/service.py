"""Runs the eight steps of a request in order.

Step 1 starts in api/auth.py, which finds the team.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Coroutine
from contextlib import aclosing, asynccontextmanager

from gateway.cache.semantic_cache import SemanticCache, can_be_saved, read_question
from gateway.core.context import Charge, RequestContext
from gateway.core.streaming import AnswerBuilder, is_finished, to_chunks
from gateway.core.trace import build_trace
from gateway.errors import GatewayError, from_provider_error
from gateway.guardrails.base import Guardrail
from gateway.guardrails.json_answer import JsonFormat, repair_request
from gateway.guardrails.private_data import clean
from gateway.limits.base import Amount
from gateway.limits.limiter import Limiter
from gateway.providers.base import ProviderAnswer, ProviderError, Usage
from gateway.routing.fallback import FallbackCaller, ModelCall
from gateway.routing.policies import CHARACTERS_PER_TOKEN, estimate_input_tokens
from gateway.routing.router import Router
from gateway.settings.prompts import PromptRegistry
from gateway.tracing.recorder import TraceRecorder

log = logging.getLogger("gateway")


class GatewayService:
    def __init__(
        self,
        limiter: Limiter,
        prompts: PromptRegistry,
        guardrails: list[Guardrail],
        cache: SemanticCache,
        router: Router,
        caller: FallbackCaller,
        recorder: TraceRecorder,
    ):
        self._limiter = limiter
        self._prompts = prompts
        self._guardrails = guardrails
        self._cache = cache
        self._router = router
        self._caller = caller
        self._recorder = recorder
        self._background: set[asyncio.Task] = set()

    async def answer(self, ctx: RequestContext) -> dict:
        """Return the whole answer at once."""
        async with self._recorded(ctx):
            await self._before_call(ctx)
            ctx.answer = _cached_answer(ctx) or await self._whole_answer(ctx)  # steps 6 and 7
            await self._settle(ctx)
            ctx.is_done = True
            return ctx.answer

    async def stream(self, ctx: RequestContext) -> AsyncIterator[dict]:
        """Yield the answer piece by piece."""
        async with self._recorded(ctx):
            await self._before_call(ctx)
            last_chunks = []
            async with aclosing(self._chunks(ctx)) as chunks:  # steps 6 and 7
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
        ctx.body, ctx.prompt_version_id = await self._prompts.fill(ctx.body)  # step 2

        for guardrail in self._guardrails:  # step 3
            changed = await guardrail.apply(ctx.team, ctx.body, ctx.side_calls)
            if not ctx.is_clean:  # the first guardrail is always the one that replaces private data
                ctx.is_clean, ctx.has_private_data = True, changed != ctx.body
            ctx.body = changed
        ctx.json_format = JsonFormat.from_request(ctx.body)

        if ctx.team.ab_test and not self._router.names_a_model(ctx.body):
            ctx.ab_group = ctx.team.ab_test.choose_group(ctx.conversation_id or ctx.request_id)
        model, usage = self._router.estimate(ctx.route, ctx.body, ctx.ab_model_id)
        estimate = Amount(usage.input_tokens + usage.output_tokens, model.cost_micro_inr(usage))
        await self._limiter.hold_budget(ctx.team, ctx.request_id, estimate)  # step 4
        ctx.is_holding = True

        # Step 5. A chaos test must reach the providers, and private data must not be shared.
        if ctx.may_use_cache and ctx.team.cache_enabled and not ctx.failing_provider and not ctx.has_private_data:
            ctx.question = read_question(ctx.body, self._router.target(ctx.route, ctx.body, ctx.ab_model_id))
        if ctx.question:
            ctx.cache_hit = await self._cache.find(ctx.team, ctx.question, ctx.side_calls)

    async def _whole_answer(self, ctx: RequestContext) -> dict:
        """Get an answer. If it breaks the JSON format, show the model its mistake and ask once more."""
        body = {key: value for key, value in ctx.body.items() if key not in ("stream", "stream_options")}
        answer = await self._call_model(ctx, body)
        problem = ctx.json_format.find_problem(answer) if ctx.json_format else None
        if problem is None:
            return answer

        ctx.json_repaired = True
        answer = await self._call_model(ctx, repair_request(body, answer, problem))
        problem = ctx.json_format.find_problem(answer)
        if problem:
            message = f"the model's answer does not match the JSON schema, also after one repair: {problem}"
            raise GatewayError(422, "invalid_json_answer", message, "server_error")
        total = ctx.usage  # both calls together
        answer["usage"] = {
            "prompt_tokens": total.input_tokens,
            "completion_tokens": total.output_tokens,
            "total_tokens": total.input_tokens + total.output_tokens,
        }
        return answer

    async def _call_model(self, ctx: RequestContext, body: dict) -> dict:
        answer = await self._caller.complete(self._new_call(ctx, body))
        self._add_charge(ctx, answer.usage, characters=len(str(answer.body["choices"])))
        return answer.body

    def _new_call(self, ctx: RequestContext, body: dict) -> ModelCall:
        models = self._router.order(ctx.route, body, ctx.ab_model_id)  # step 6
        call = ModelCall(models, body, ctx.failing_provider)
        ctx.calls.append(call)
        return call

    async def _chunks(self, ctx: RequestContext) -> AsyncIterator[dict]:
        """A cached answer is already complete. JSON must be, because we check it before the client sees it."""
        if ctx.cache_hit or ctx.json_format:
            ctx.answer = _cached_answer(ctx) or await self._whole_answer(ctx)
            for chunk in to_chunks(ctx.answer, with_usage=ctx.wants_usage):
                yield chunk
            return
        async with aclosing(self._chunks_from_model(ctx)) as chunks:
            async for chunk in chunks:
                yield chunk

    async def _chunks_from_model(self, ctx: RequestContext) -> AsyncIterator[dict]:
        """Pass the pieces on. Whatever happens, remember what the model wrote and what it cost."""
        usage, whole = None, AnswerBuilder()
        try:
            async with aclosing(self._caller.stream(self._new_call(ctx, ctx.body))) as pieces:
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
            await asyncio.shield(self._in_background(self._finish(ctx)))

    def _in_background(self, work: Coroutine) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._background.add(task)  # Python forgets a task that nobody refers to
        task.add_done_callback(self._background.discard)
        return task

    def _save_in_cache(self, ctx: RequestContext, cost_inr: str) -> None:
        if ctx.cache_hit and ctx.cache_hit.similar_entry_id:
            self._in_background(self._cache.save_wording(ctx.question, ctx.cache_hit))
        if ctx.cache != "miss" or ctx.status_code != 200 or not can_be_saved(ctx.answer):
            return
        if clean(ctx.answer) == ctx.answer:  # a model can write a phone number too
            self._in_background(self._cache.save(ctx.team, ctx.question, ctx.answer, cost_inr))

    async def _finish(self, ctx: RequestContext) -> None:
        await self._settle(ctx)
        checks = ctx.side_calls
        if checks.tokens:
            await self._limiter.add_platform_cost(ctx.request_id, Amount(checks.tokens, checks.micro_inr))
        trace = build_trace(ctx)
        self._recorder.add(trace)  # step 8, second half; the hot path ends here
        self._save_in_cache(ctx, trace.cost_inr)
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


def _cached_answer(ctx: RequestContext) -> dict | None:
    """The saved answer, as a new one. It used no tokens, because no model was called."""
    if ctx.cache_hit is None:
        return None
    return {
        **ctx.cache_hit.answer,
        "id": f"chatcmpl-{ctx.request_id}",
        "created": int(time.time()),
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def _chunk_for_client(piece: ProviderAnswer, ctx: RequestContext) -> dict | None:
    """We always ask providers for token counts. Hide them if the client did not ask."""
    if piece.usage is None or ctx.wants_usage:
        return piece.body
    chunk = {key: value for key, value in piece.body.items() if key != "usage"}
    return chunk if chunk.get("choices") else None
