"""The page for A/B tests: split a team's users between two models, and compare how the models do."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from control_api.ab_tests.manage import start, stop
from control_api.ab_tests.report import compare_groups
from control_api.api.login import PAGES, is_logged_in, require_login
from control_api.shadow.settings import list_choices
from shared.redis import announce_settings_change

pages = APIRouter()
router = APIRouter(prefix="/api/admin/ab-tests", dependencies=[Depends(require_login)])


class NewTest(BaseModel):
    team: str
    model_a: str
    model_b: str
    percent_b: Annotated[int, Field(ge=1, le=99)]


class Test(BaseModel):
    id: Annotated[int, Field(ge=1, le=2**31)]


@pages.get("/ab")
async def ab_page(request: Request) -> Response:
    return FileResponse(PAGES / "ab.html") if is_logged_in(request) else RedirectResponse("/login", 303)


@router.get("")
async def ab_tests(request: Request) -> dict:
    pool = request.app.state.pool
    return {"choices": await list_choices(pool), "groups": await compare_groups(pool)}


@router.post("/start")
async def start_test(request: Request, wanted: NewTest) -> dict:
    if wanted.model_a == wanted.model_b:
        raise HTTPException(400, "choose two different models")
    if not await start(request.app.state.pool, wanted.team, wanted.model_a, wanted.model_b, wanted.percent_b):
        raise HTTPException(404, "there is no such team or model")
    await announce_settings_change(request.app.state.redis)
    return {"ok": True}


@router.post("/stop")
async def stop_test(request: Request, wanted: Test) -> dict:
    await stop(request.app.state.pool, wanted.id)
    await announce_settings_change(request.app.state.redis)
    return {"ok": True}
