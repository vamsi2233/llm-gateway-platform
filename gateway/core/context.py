"""Everything we know about one request while it moves through the gateway."""

import time
import uuid
from dataclasses import dataclass, field

from gateway.providers.base import Usage
from gateway.providers.catalog import Model
from gateway.settings.team_settings import Team


@dataclass
class RequestContext:
    team: Team
    body: dict  # what the client sent, in the OpenAI format
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started_at: float = field(default_factory=time.perf_counter)

    # Filled in on the way.
    model: Model | None = None
    usage: Usage | None = None
    outcome: str = "client_left"  # stays like this if nobody waits for the end of the answer

    @property
    def requested_model(self) -> str:
        return self.body.get("model") or "auto"

    @property
    def needs_tools(self) -> bool:
        return bool(self.body.get("tools"))

    @property
    def wants_usage(self) -> bool:
        """In a stream, clients get token counts only if they ask for them."""
        return bool((self.body.get("stream_options") or {}).get("include_usage"))
