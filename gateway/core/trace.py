"""Turns a finished request into a trace."""

from gateway.core.context import CLIENT_LEFT, RequestContext
from shared.trace import Trace, TraceAttempt


def build_trace(ctx: RequestContext) -> Trace:
    error_code = ctx.error.code if ctx.error else None
    if ctx.status_code == CLIENT_LEFT:
        error_code = "client_left"
    return Trace(
        request_id=ctx.request_id,
        created_at=ctx.received_at.isoformat(),
        team_id=ctx.team.id,
        api_key_id=ctx.team.api_key_id,
        route_id=ctx.route.id if ctx.route else None,
        requested_model=ctx.requested_model,
        conversation_id=ctx.conversation_id,
        model_id=ctx.model.id if ctx.model else None,
        prompt_version_id=None,
        status_code=ctx.status_code,
        error_code=error_code,
        streamed=ctx.is_stream,
        chaos=ctx.failing_provider is not None,
        private_data=False,
        json_repaired=False,
        cache="skipped",
        input_tokens=ctx.usage.input_tokens,
        output_tokens=ctx.usage.output_tokens,
        tokens_estimated=any(charge.estimated for charge in ctx.charges),
        cost_inr=to_rupees(ctx.cost_micro_inr),
        check_inr="0",
        saved_inr="0",
        latency_ms=round(ctx.ms_so_far()),
        first_text_ms=round(ctx.first_text_ms) if ctx.first_text_ms is not None else None,
        overhead_ms=max(0, round(ctx.overhead_ms())),
        request=None,  # stays empty until part 4 can replace private data
        response=None,
        attempts=[
            TraceAttempt(attempt.model.id, attempt.outcome, round(attempt.latency_ms)) for attempt in ctx.attempts
        ],
    )


def to_rupees(micro_inr: int) -> str:
    """Exact text such as '0.001234', because floating-point numbers can lose digits."""
    return f"{micro_inr // 1_000_000}.{micro_inr % 1_000_000:06d}"
