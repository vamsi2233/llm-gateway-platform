"""The page for shadow traffic: try a candidate model with real calls, and see how it compares."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from control_api.api.login import PAGES, is_logged_in, require_login
from control_api.shadow.report import compare_models, list_pairs
from control_api.shadow.settings import list_choices, list_settings, start, stop

pages = APIRouter()
router = APIRouter(prefix="/api/admin/shadow", dependencies=[Depends(require_login)])


class Candidate(BaseModel):
    team: str
    model: str
    percent: Annotated[int, Field(ge=1, le=100)]


class Team(BaseModel):
    team: str


@pages.get("/shadow")
async def shadow_page(request: Request) -> Response:
    return FileResponse(PAGES / "shadow.html") if is_logged_in(request) else RedirectResponse("/login", 303)


@router.get("")
async def shadow(request: Request) -> dict:
    pool = request.app.state.pool
    return {
        "choices": await list_choices(pool),
        "settings": await list_settings(pool),
        "report": await compare_models(pool),
        "pairs": await list_pairs(pool),
    }


@router.post("/start")
async def start_shadow(request: Request, wanted: Candidate) -> dict:
    if not await start(request.app.state.pool, wanted.team, wanted.model, wanted.percent):
        raise HTTPException(404, "there is no such team or model")
    return {"ok": True}


@router.post("/stop")
async def stop_shadow(request: Request, wanted: Team) -> dict:
    await stop(request.app.state.pool, wanted.team)
    return {"ok": True}
