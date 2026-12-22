"""Step 1: find out which team is calling."""

from fastapi import Request

from gateway.errors import GatewayError
from gateway.settings.team_settings import Team
from shared.keys import hash_key


async def require_team(request: Request) -> Team:
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and key.strip():
        team = await request.app.state.teams.find_by_key_hash(hash_key(key.strip()))
        if team is not None:
            return team
    raise GatewayError(401, "invalid_api_key", "missing or wrong API key", "authentication_error")
