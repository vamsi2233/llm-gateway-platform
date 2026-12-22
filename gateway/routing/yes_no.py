"""Asks a small model a yes/no question. Used only when simple rules cannot decide."""

import asyncio
import logging
import time
from dataclasses import dataclass

from gateway.providers.base import ProviderError
from gateway.providers.catalog import ModelCatalog
from gateway.routing.fallback import FallbackCaller, ModelCall
from gateway.routing.router import alternate_providers

log = logging.getLogger("gateway")


@dataclass
class SideCalls:
    """Small extra model calls made for one request. The platform pays for them, not the team."""

    failing_provider: str | None = None  # from the chaos header
    tokens: int = 0
    micro_inr: int = 0
    waited_ms: float = 0


class YesNoModel:
    def __init__(self, catalog: ModelCatalog, caller: FallbackCaller, timeout_seconds: float = 2):
        cheapest_first = sorted(catalog.models, key=lambda model: model.input_price + model.output_price)
        self._models = alternate_providers(cheapest_first)
        self._caller = caller
        self._timeout_seconds = timeout_seconds

    async def ask(self, question: str, side_calls: SideCalls) -> bool | None:
        """Returns None if there is no clear answer in time. The caller must then decide without it."""
        body = {
            "messages": [
                {"role": "system", "content": "Reply with one word only: yes or no."},
                {"role": "user", "content": question},
            ],
            "temperature": 0,
            "max_tokens": 5,
        }
        call = ModelCall(self._models, body, side_calls.failing_provider)
        started = time.perf_counter()
        try:
            async with asyncio.timeout(self._timeout_seconds):
                answer = await self._caller.complete(call, measure=False)
        except (ProviderError, TimeoutError) as error:
            log.warning("no yes/no answer: %s", getattr(error, "reason", "timeout"))
            return None
        finally:
            side_calls.waited_ms += (time.perf_counter() - started) * 1000
        if answer.usage:
            side_calls.tokens += answer.usage.input_tokens + answer.usage.output_tokens
            side_calls.micro_inr += call.attempts[-1].model.cost_micro_inr(answer.usage)
        word = str(answer.body["choices"][0]["message"].get("content") or "").strip().lower()
        return True if word.startswith("yes") else False if word.startswith("no") else None
