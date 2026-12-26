"""Only someone with the admin password may use the MCP server."""

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class NeedsPassword:
    """Stands in front of another web app. An AI tool can't fill in our login page, so it sends the password each time:
    'Authorization: Bearer <admin password>'."""

    def __init__(self, protected: ASGIApp):
        self._protected = protected

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        kind, _, password = request.headers.get("Authorization", "").partition(" ")
        if kind.lower() == "bearer" and request.app.state.sessions.is_password(password):
            await self._protected(scope, receive, send)
        else:
            refusal = JSONResponse(
                {"error": "send the admin password as 'Authorization: Bearer <password>'"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await refusal(scope, receive, send)
