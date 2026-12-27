"""Turns a finished request into a trace."""

from gateway.core.context import CLIENT_LEFT, RequestContext
from gateway.guardrails.private_data import clean
from shared.trace import Trace, TraceAttempt

MAX_TEXT = 20_000  # longer texts, such as images, are cut


def build_trace(ctx: RequestContext) -> Trace:
    error_code = ctx.error.code if ctx.error else None
    if ctx.status_code == CLIENT_LEFT:
        error_code = "client_left"
    return Trace(
        request_id=ctx.request_id,
        created_at=ctx.received_at.isoformat(),
        team_id=ctx.team.id,
        api_key_id=ctx.team.api_key_id,
        route_id=ctx.route.id,
        requested_model=ctx.requested_model,
        conversation_id=ctx.conversation_id,
        model_id=ctx.model.id if ctx.model else None,
        prompt_version_id=ctx.prompt_version_id,
        status_code=ctx.status_code,
        error_code=error_code,
        streamed=ctx.is_stream,
        chaos=ctx.failing_provider is not None,
        private_data=ctx.has_private_data,
        json_repaired=ctx.json_repaired,
        cache=ctx.cache,
        input_tokens=ctx.usage.input_tokens,
        output_tokens=ctx.usage.output_tokens,
        tokens_estimated=any(charge.estimated for charge in ctx.charges),
        cost_inr=to_rupees(ctx.cost_micro_inr),
        check_inr=to_rupees(ctx.side_calls.micro_inr),
        saved_inr=to_rupees(ctx.cache_hit.saved_micro_inr if ctx.cache_hit else 0),
        latency_ms=round(ctx.ms_so_far()),
        first_text_ms=round(ctx.first_text_ms) if ctx.first_text_ms is not None else None,
        overhead_ms=max(0, round(ctx.overhead_ms())),
        request=_for_storage(ctx.body) if ctx.is_clean else None,
        response=_for_storage(clean(ctx.answer)),  # a model can write a phone number too
        ab_test_id=ctx.team.ab_test.id if ctx.ab_group else None,
        ab_group=ctx.ab_group,
        attempts=[
            TraceAttempt(attempt.model.id, attempt.outcome, round(attempt.latency_ms)) for attempt in ctx.attempts
        ],
    )


def _for_storage(value):
    """Cut very long texts, and remove the one character that Postgres cannot store."""
    if isinstance(value, str):
        return value.replace("\x00", "")[:MAX_TEXT]
    if isinstance(value, list):
        return [_for_storage(item) for item in value]
    if isinstance(value, dict):
        return {key: _for_storage(item) for key, item in value.items()}
    return value


def to_rupees(micro_inr: int) -> str:
    """Exact text such as '0.001234', because floating-point numbers can lose digits."""
    return f"{micro_inr // 1_000_000}.{micro_inr % 1_000_000:06d}"
