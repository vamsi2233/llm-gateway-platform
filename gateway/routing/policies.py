"""The three ways to put models in order. Each policy gives a model a score, and the lowest score goes first."""

from abc import ABC, abstractmethod

from gateway.providers.base import Usage
from gateway.providers.catalog import Model
from gateway.routing.stats import ModelStats

CHARACTERS_PER_TOKEN = 4  # a rough average for English


def estimate_input_tokens(body: dict) -> int:
    characters = sum(len(str(message.get("content") or "")) for message in body["messages"])
    return characters // CHARACTERS_PER_TOKEN + 1


class RoutingPolicy(ABC):
    @abstractmethod
    def score(self, model: Model, body: dict) -> float:
        """Lower is better."""


class CheapestPolicy(RoutingPolicy):
    """Lowest expected cost for this request, not just the lowest price per token."""

    def __init__(self, stats: ModelStats):
        self._stats = stats

    def score(self, model: Model, body: dict) -> float:
        return model.cost_micro_inr(self.expected_usage(model, body))

    def expected_usage(self, model: Model, body: dict) -> Usage:
        """A guess before the call. Budgets use it too, to hold an amount until the real one is known."""
        output_tokens = self._stats.usual_output_tokens(model.id)
        limit = body.get("max_completion_tokens") or body.get("max_tokens")
        if isinstance(limit, int):
            output_tokens = min(output_tokens, limit)
        return Usage(estimate_input_tokens(body), round(output_tokens))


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
