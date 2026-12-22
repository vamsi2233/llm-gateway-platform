"""Step 7: call the models in order until one of them answers."""

import asyncio
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field

from gateway.providers.base import ProviderAnswer, ProviderError
from gateway.providers.catalog import Model
from gateway.routing.breaker import CircuitBreaker, State
from gateway.routing.stats import ModelStats

# Sends a request to one model: OpenAI-style body in, answer (or open stream) out.
Send = Callable[[Model, dict], Awaitable]


@dataclass
class Attempt:
    """One try at one model, or a model we skipped because its breaker is open. A trace shows all of them."""

    model: Model
    outcome: str = "client_left"  # stays like this if the client leaves before we know more
    started_at: float = field(default_factory=time.perf_counter)
    latency_ms: float = 0  # for a stream, the wait for the first piece

    def ms_so_far(self) -> float:
        return (time.perf_counter() - self.started_at) * 1000


@dataclass
class ModelCall:
    """What the caller needs to know about one request, and the tries it has made so far."""

    models: list[Model]  # in the order to try them
    body: dict
    failing_provider: str | None = None  # from the chaos header
    attempts: list[Attempt] = field(default_factory=list)
    waited_ms: float = 0  # time spent waiting for providers, which is not the gateway's own time


class FallbackCaller:
    def __init__(self, breaker: CircuitBreaker, stats: ModelStats, retry_wait_seconds: float = 0.2):
        self._breaker = breaker
        self._stats = stats
        self._retry_wait_seconds = retry_wait_seconds

    async def complete(self, call: ModelCall, measure: bool = True) -> ProviderAnswer:
        """Return a whole answer. Tiny calls should not be measured, because they say little about normal ones."""
        answer, attempt = await self._first_that_works(call, _get_answer)
        if not measure:
            return answer
        self._stats.add_wait(attempt.model.id, streamed=False, wait_ms=attempt.latency_ms)
        if answer.usage:
            self._stats.add_output_tokens(attempt.model.id, answer.usage.output_tokens)
        return answer

    async def stream(self, call: ModelCall) -> AsyncIterator[ProviderAnswer]:
        """Yield an answer piece by piece.

        Switching to another model is possible only until the first piece. After that the client has already
        seen part of the answer, and a second model would write a different one.
        """
        (piece, more_pieces), attempt = await self._first_that_works(call, _open_stream)
        usage, waiting_for_text = None, True

        async with aclosing(more_pieces):  # hangs up on the provider if the client leaves
            try:
                while piece is not None:
                    if waiting_for_text and piece.has_text:
                        self._stats.add_wait(attempt.model.id, streamed=True, wait_ms=attempt.ms_so_far())
                        waiting_for_text = False
                    usage = piece.usage or usage
                    yield piece
                    started_waiting = time.perf_counter()
                    piece = await anext(more_pieces, None)
                    call.waited_ms += (time.perf_counter() - started_waiting) * 1000
            except ProviderError as error:
                attempt.outcome = error.reason
                await self._breaker.failed(_breaker_name(attempt.model, call), State.CLOSED)
                raise
        if usage:
            self._stats.add_output_tokens(attempt.model.id, usage.output_tokens)

    async def _first_that_works(self, call: ModelCall, send: Send) -> tuple:
        """Try each model in order. Returns the first result, and the attempt that gave it."""
        last_error = None
        skipped = []
        for model in call.models:
            state = await self._breaker.check(_breaker_name(model, call))
            if state is State.OPEN:
                skipped.append(model)
                call.attempts.append(Attempt(model, outcome="breaker_open"))
                continue
            try:
                return await self._try_model(model, state, call, send)
            except ProviderError as error:
                if not error.can_fallback:
                    raise
                last_error = error

        # Nothing worked. Before giving up, try a model that we skipped because its breaker is open.
        skipped.sort(key=lambda model: model.provider.name == call.failing_provider)
        if skipped:
            return await self._try_model(skipped[0], State.TRIAL, call, send)
        raise last_error

    async def _try_model(self, model: Model, state: State, call: ModelCall, send: Send) -> tuple:
        """Call one model, and once more if it has a server error."""
        try:
            return await self._attempt(model, state, call, send)
        except ProviderError as error:
            if error.reason != "server_error" or state is State.TRIAL:
                raise
        # Wait a random time, so that many requests do not all come back at the same moment.
        pause = self._retry_wait_seconds * random.uniform(0.5, 1.5)
        await asyncio.sleep(pause)
        call.waited_ms += pause * 1000
        return await self._attempt(model, state, call, send)

    async def _attempt(self, model: Model, state: State, call: ModelCall, send: Send) -> tuple:
        """Call one model once, and tell the breaker how it went."""
        attempt = Attempt(model)
        call.attempts.append(attempt)
        breaker_name = _breaker_name(model, call)
        try:
            if model.provider.name == call.failing_provider:
                raise ProviderError("server_error", f"{model.provider.name} failed on purpose (chaos header)", 500)
            result = await send(model, {**model.extra_body, **call.body, "model": model.name})
        except ProviderError as error:
            attempt.outcome = error.reason
            if error.can_fallback:
                await self._breaker.failed(breaker_name, state)
            else:  # the request was wrong, but the provider is healthy
                await self._breaker.succeeded(breaker_name, state)
            raise
        finally:
            attempt.latency_ms = attempt.ms_so_far()
            call.waited_ms += attempt.latency_ms
        attempt.outcome = "ok"
        await self._breaker.succeeded(breaker_name, state)
        return result, attempt


async def _get_answer(model: Model, body: dict) -> ProviderAnswer:
    return await model.provider.complete(body)


async def _open_stream(model: Model, body: dict) -> tuple[ProviderAnswer, AsyncIterator[ProviderAnswer]]:
    """Start a stream and wait for its first piece, because only then do we know that the model works."""
    pieces = model.provider.stream(body)
    return await anext(pieces), pieces


def _breaker_name(model: Model, call: ModelCall) -> str:
    """Failures on purpose are counted apart, so that a test cannot block a healthy provider for everyone."""
    name = model.provider.name
    return f"chaos:{name}" if name == call.failing_provider else name
