"""The three ways to put models in order. Each policy gives a model a score, and the lowest score goes first."""

from abc import ABC, abstractmethod

from gateway.providers.catalog import Model
from gateway.routing.stats import ModelStats

CHARACTERS_PER_TOKEN = 4  # a rough average, good enough to compare prices


class RoutingPolicy(ABC):
    @abstractmethod
    def score(self, model: Model, body: dict) -> float:
        """Lower is better."""


class CheapestPolicy(RoutingPolicy):
    """Lowest expected cost for this request, not just the lowest price per token."""

    def __init__(self, stats: ModelStats):
        self._stats = stats

    def score(self, model: Model, body: dict) -> float:
        characters = sum(len(str(message.get("content") or "")) for message in body["messages"])
        input_tokens = characters / CHARACTERS_PER_TOKEN
        output_tokens = self._stats.usual_output_tokens(model.id)
        limit = body.get("max_completion_tokens") or body.get("max_tokens")
        if isinstance(limit, int):
            output_tokens = min(output_tokens, limit)
        return input_tokens * model.input_price + output_tokens * model.output_price


class FastestPolicy(RoutingPolicy):
    """Shortest usual wait. A model without recent calls goes first, so that we measure it."""

    def __init__(self, stats: ModelStats):
        self._stats = stats

    def score(self, model: Model, body: dict) -> float:
        return self._stats.usual_wait_ms(model.id, streamed=bool(body.get("stream"))) or 0


class BestQualityPolicy(RoutingPolicy):
    """Highest score in our evals."""

    def score(self, model: Model, body: dict) -> float:
        return -model.quality_score
