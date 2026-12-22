"""Everything we know about one request while it moves through the gateway."""

import time
import uuid
from dataclasses import dataclass, field

from gateway.providers.base import Usage
from gateway.providers.catalog import Model
from gateway.routing.fallback import Attempt
from gateway.settings.team_settings import Route, Team


@dataclass
class RequestContext:
    team: Team
    body: dict  # what the client sent, in the OpenAI format
    failing_provider: str | None = None  # from the chaos header
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started_at: float = field(default_factory=time.perf_counter)

    # Filled in on the way.
    route: Route | None = None
    attempts: list[Attempt] = field(default_factory=list)  # every try at a model, in order
    usage: Usage | None = None
    outcome: str = "client_left"  # stays like this if nobody waits for the end of the answer

    @property
    def model(self) -> Model | None:
        """The model that answered, or the last one we tried."""
        return self.attempts[-1].model if self.attempts else None

    @property
    def used_fallback(self) -> bool:
        """True if the answer came from another model than our first choice."""
        return bool(self.attempts) and self.attempts[0].model.id != self.attempts[-1].model.id

    @property
    def wants_usage(self) -> bool:
        """In a stream, clients get token counts only if they ask for them."""
        return bool((self.body.get("stream_options") or {}).get("include_usage"))
