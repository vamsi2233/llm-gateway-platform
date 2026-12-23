"""The dashboard page and its data."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse

from control_api.api.login import PAGES, is_logged_in, require_login
from control_api.stats.summary import summarize
from control_api.traces.browse import find_trace, list_latest

Range = Literal["1h", "24h", "7d", "30d"]

pages = APIRouter()
router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_login)])


@pages.get("/")
async def dashboard_page(request: Request) -> Response:
    return FileResponse(PAGES / "dashboard.html") if is_logged_in(request) else RedirectResponse("/login", 303)


@router.get("/stats")
async def stats(request: Request, range: Range = "24h") -> dict:
    return await summarize(request.app.state.pool, range)


@router.get("/traces")
async def traces(request: Request, range: Range = "24h") -> dict:
    return {"traces": await list_latest(request.app.state.pool, range)}


@router.get("/traces/{request_id}")
async def trace(request: Request, request_id: UUID) -> dict:
    found = await find_trace(request.app.state.pool, request_id)
    if found is None:
        raise HTTPException(404, "there is no such trace")
    return found
