"""The page for teams: create one, change its limits and policies, and manage its keys."""

from decimal import Decimal
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field, StringConstraints

from control_api.api.login import PAGES, is_logged_in, require_login
from control_api.teams.create import CacheSettings, create_team
from control_api.teams.manage import TeamChanges, add_key, change_team, is_ours, list_teams, revoke_key
from shared.redis import announce_settings_change

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Topic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Id = Annotated[int, Path(ge=1, le=2**31)]

pages = APIRouter()
router = APIRouter(prefix="/api/admin/teams", dependencies=[Depends(require_login)])


class Settings(BaseModel):
    """Everything that can be changed later. A budget of null means no limit."""

    rpm: int = Field(60, gt=0, le=1_000_000)
    policy: Literal["cheapest", "fastest", "best"] = "cheapest"
    monthly_inr: Decimal | None = Field(None, ge=0, le=10_000_000, allow_inf_nan=False)
    monthly_tokens: int | None = Field(None, ge=0, le=10**12)
    blocked_topics: list[Topic] = Field([], max_length=20)
    cache_enabled: bool = True
    cache_threshold: Decimal = Field(Decimal("0.95"), ge=0, le=1, allow_inf_nan=False)
    cache_ttl_seconds: int = Field(86400, gt=0, le=30 * 86400)
    cache_check: bool = False

    def cache(self) -> CacheSettings:
        return CacheSettings(self.cache_enabled, self.cache_threshold, self.cache_ttl_seconds, self.cache_check)


class NewTeam(Settings):
    name: Name


async def not_our_program(request: Request, team_id: Id) -> None:
    if await is_ours(request.app.state.pool, team_id):
        raise HTTPException(409, "this team belongs to the platform, and its key comes from the server's settings")


@pages.get("/teams")
async def teams_page(request: Request) -> Response:
    return FileResponse(PAGES / "teams.html") if is_logged_in(request) else RedirectResponse("/login", 303)


@router.get("")
async def teams(request: Request) -> dict:
    return {"teams": await list_teams(request.app.state.pool)}


@router.post("")
async def new_team(request: Request, wanted: NewTeam) -> dict:
    try:
        api_key = await create_team(
            request.app.state.pool,
            wanted.name,
            rpm=wanted.rpm,
            policy=wanted.policy,
            monthly_inr=wanted.monthly_inr,
            monthly_tokens=wanted.monthly_tokens,
            blocked_topics=wanted.blocked_topics,
            cache=wanted.cache(),
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "there is already a team with this name") from None
    return {"api_key": api_key}


@router.post("/{team_id}")
async def change(request: Request, team_id: Id, wanted: Settings) -> dict:
    changes = TeamChanges(
        rpm=wanted.rpm,
        policy=wanted.policy,
        monthly_inr=wanted.monthly_inr,
        monthly_tokens=wanted.monthly_tokens,
        blocked_topics=wanted.blocked_topics,
        cache=wanted.cache(),
    )
    if not await change_team(request.app.state.pool, team_id, changes):
        raise HTTPException(404, "there is no such team")
    await announce_settings_change(request.app.state.redis)
    return {"ok": True}


@router.post("/{team_id}/keys", dependencies=[Depends(not_our_program)])
async def new_team_key(request: Request, team_id: Id) -> dict:
    api_key = await add_key(request.app.state.pool, team_id)
    if api_key is None:
        raise HTTPException(404, "there is no such team")
    return {"api_key": api_key}


@router.post("/{team_id}/keys/{key_id}/revoke", dependencies=[Depends(not_our_program)])
async def revoke(request: Request, team_id: Id, key_id: Id) -> dict:
    if not await revoke_key(request.app.state.pool, team_id, key_id):
        raise HTTPException(404, "there is no such key, or it is already off")
    await announce_settings_change(request.app.state.redis)
    return {"ok": True}
