"""The one kind of error that reaches a client. Every part of the gateway may raise it."""

from gateway.providers.base import ProviderError


class GatewayError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        kind: str = "invalid_request_error",
        retry_after: float | None = None,  # seconds, for a 429
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.kind = kind
        self.retry_after = retry_after
        self.request_id: str | None = None  # filled in when the error belongs to a trace


def from_provider_error(error: ProviderError) -> GatewayError:
    if not error.can_fallback:
        return GatewayError(error.status_code or 400, "invalid_request", error.message)
    return GatewayError(503, "provider_unavailable", error.message, "server_error")
