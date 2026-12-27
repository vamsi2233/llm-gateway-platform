"""Everything we know about one request while it moves through the gateway."""

import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from gateway.cache.semantic_cache import CacheHit, Question
from gateway.errors import GatewayError
from gateway.guardrails.json_answer import JsonFormat
from gateway.providers.base import Usage
from gateway.providers.catalog import Model
from gateway.routing.fallback import ModelCall
from gateway.routing.yes_no import SideCalls
from gateway.settings.team_settings import Route, Team

CLIENT_LEFT = 499  # not an official status, but a common way to log that nobody waited for the answer


@dataclass
class Charge:
    """One answer that a provider bills us for."""

    model: Model
    usage: Usage
    estimated: bool = False  # True if the provider sent no token counts


@dataclass
class RequestContext:
    team: Team
    body: dict  # the request in the OpenAI format
    failing_provider: str | None = None  # from the chaos header
    may_use_cache: bool = True
    conversation_id: str | None = None  # connects the traces of one conversation
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    received_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started: float = field(default_factory=time.perf_counter)

    # Filled in on the way.
    ab_group: str | None = None  # 'A' or 'B', if this request is part of an A/B test
    prompt_version_id: int | None = None
    is_clean: bool = False  # private data is replaced, so the text may be saved
    has_private_data: bool = False
    json_format: JsonFormat | None = None  # what the answer must look like, if the client asked for JSON
    json_repaired: bool = False
    side_calls: SideCalls = field(default_factory=SideCalls)
    question: Question | None = None  # empty if the cache must not be used
    cache_hit: CacheHit | None = None
    calls: list[ModelCall] = field(default_factory=list)
    charges: list[Charge] = field(default_factory=list)
    answer: dict | None = None
    first_text_ms: float | None = None
    client_wait_ms: float = 0  # time spent waiting for the client to read a stream
    is_holding: bool = False  # an estimated cost is reserved, and still has to be replaced by the real one
    is_done: bool = False
    error: GatewayError | None = None

    def __post_init__(self):
        self.side_calls.failing_provider = self.failing_provider

    @property
    def requested_model(self) -> str:
        return self.body.get("model") or "auto"

    @property
    def route(self) -> Route:
        """The 'model' in a request can be a route name, a real model name, or anything else, such as 'auto'."""
        return self.team.find_route(self.requested_model)

    @property
    def ab_model_id(self) -> int | None:
        """The model that the A/B test chose. It goes first, and the others are its backup."""
        return self.team.ab_test.model_of(self.ab_group) if self.ab_group else None

    @property
    def is_stream(self) -> bool:
        return bool(self.body.get("stream"))

    @property
    def wants_usage(self) -> bool:
        """In a stream, clients get token counts only if they ask for them."""
        return bool((self.body.get("stream_options") or {}).get("include_usage"))

    @property
    def cache(self) -> str:
        return "hit" if self.cache_hit else "miss" if self.question else "skipped"

    @property
    def attempts(self) -> list:
        """Every try at a model, in order."""
        return [attempt for call in self.calls for attempt in call.attempts]

    @property
    def model(self) -> Model | None:
        """The model that answered, or the last one we tried."""
        return self.attempts[-1].model if self.attempts else None

    @property
    def used_fallback(self) -> bool:
        """True if the answer came from another model than our first choice."""
        return bool(self.attempts) and self.attempts[0].model.id != self.attempts[-1].model.id

    @property
    def usage(self) -> Usage:
        """All tokens we are billed for."""
        return Usage(
            sum(charge.usage.input_tokens for charge in self.charges),
            sum(charge.usage.output_tokens for charge in self.charges),
        )

    @property
    def cost_micro_inr(self) -> int:
        return sum(charge.model.cost_micro_inr(charge.usage) for charge in self.charges)

    @property
    def status_code(self) -> int:
        if self.error:
            return self.error.status
        return 200 if self.is_done else CLIENT_LEFT

    def ms_so_far(self) -> float:
        return (time.perf_counter() - self.started) * 1000

    def overhead_ms(self) -> float:
        """The gateway's own time: everything except waiting for providers and for the client."""
        waited_ms = sum(call.waited_ms for call in self.calls) + self.side_calls.waited_ms + self.client_wait_ms
        return self.ms_so_far() - waited_ms
