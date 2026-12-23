"""The page for prompts and evals: save a version, compare versions, and put one in production."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field, StringConstraints

from control_api.api.login import PAGES, is_logged_in, require_login
from control_api.evals.datasets import list_datasets
from control_api.evals.runs import compare, is_busy, list_runs, start_run
from control_api.prompts.versions import list_prompts, promote, save_version

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Version = Annotated[int, Field(ge=1, le=100_000)]

pages = APIRouter()
router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_login)])


class NewVersion(BaseModel):
    name: Name
    template: str = Field(min_length=1, max_length=20_000)


class Promotion(BaseModel):
    name: Name
    version: Version


class NewRun(BaseModel):
    dataset: Name
    prompt: Name
    versions: list[Version] = Field(min_length=1, max_length=4)


@pages.get("/prompts")
async def evals_page(request: Request) -> Response:
    return FileResponse(PAGES / "prompts.html") if is_logged_in(request) else RedirectResponse("/login", 303)


@router.get("/prompts")
async def prompts(request: Request) -> dict:
    pool = request.app.state.pool
    return {"prompts": await list_prompts(pool), "datasets": await list_datasets(pool), "runs": await list_runs(pool)}


@router.post("/prompts")
async def new_version(request: Request, wanted: NewVersion) -> dict:
    return {"version": await save_version(request.app.state.pool, wanted.name, wanted.template)}


@router.post("/prompts/promote")
async def promote_version(request: Request, wanted: Promotion) -> dict:
    if not await promote(request.app.state.pool, request.app.state.redis, wanted.name, wanted.version):
        raise HTTPException(404, "there is no such version")
    return {"ok": True}


@router.post("/evals")
async def new_run(request: Request, wanted: NewRun) -> dict:
    if await is_busy(request.app.state.pool):
        raise HTTPException(409, "another run is not finished yet")
    run_id = await start_run(request.app.state.pool, wanted.dataset, wanted.prompt, wanted.versions)
    if run_id is None:
        raise HTTPException(404, "these test cases do not fit this prompt, or the version does not exist")
    return {"run_id": run_id}


@router.get("/evals/{run_id}")
async def comparison(request: Request, run_id: Annotated[int, Field(ge=1, le=2**31)]) -> dict:
    return {"rows": await compare(request.app.state.pool, run_id)}
