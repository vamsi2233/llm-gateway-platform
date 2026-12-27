"""What we save about one request. The gateway creates it, and the trace writer stores it."""

import json
from dataclasses import asdict, dataclass, field

TRACE_STREAM = "traces"  # the name of the Redis Stream


@dataclass
class TraceAttempt:
    model_id: int
    outcome: str
    latency_ms: int


@dataclass
class Trace:
    """The names are the same as the columns of the 'traces' table."""

    request_id: str
    created_at: str  # ISO format, with time zone
    team_id: int
    api_key_id: int
    route_id: int | None
    requested_model: str
    conversation_id: str | None
    model_id: int | None
    prompt_version_id: int | None
    status_code: int
    error_code: str | None
    streamed: bool
    chaos: bool
    private_data: bool
    json_repaired: bool
    cache: str
    input_tokens: int
    output_tokens: int
    tokens_estimated: bool
    cost_inr: str  # text, so that no digits are lost on the way
    check_inr: str
    saved_inr: str
    latency_ms: int
    first_text_ms: int | None
    overhead_ms: int
    request: dict | None  # private data is already replaced
    response: dict | None
    ab_test_id: int | None = None
    ab_group: str | None = None  # 'A' or 'B'
    attempts: list[TraceAttempt] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "Trace":
        data = json.loads(text)
        return cls(**{**data, "attempts": [TraceAttempt(**attempt) for attempt in data["attempts"]]})
