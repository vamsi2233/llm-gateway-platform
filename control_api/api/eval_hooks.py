"""The two test hooks from the brief. They need no login, so they exist only while EVAL_HOOKS is 'true'."""

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from control_api.providers import list_provider_names
from control_api.teams.create import CacheSettings, create_team

Topic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

# A test that sets no limit should not run into one, for example with 50 streams at the same time.
RPM_IF_NOT_SET = 600
# Anyone can create a team here, so even a team without a budget can spend only a little.
BUDGET_INR_IF_NOT_SET = Decimal(25)


class NewTeam(BaseModel):
    """Every field is optional. A value that makes no sense, such as a negative budget, gets a 422."""

    rpm: int | None = Field(None, gt=0, le=1_000_000)
    budget_inr: Decimal | None = Field(None, ge=0, le=10_000_000, allow_inf_nan=False)  # for each month
    blocked_topics: list[Topic] | None = Field(None, max_length=20)


async def require_eval_hooks(request: Request) -> None:
    if not request.app.state.config.eval_hooks:
        raise HTTPException(404, "Not Found")


async def read_new_team(request: Request) -> NewTeam:
    """Read the body as JSON whatever its content type is, because a plain 'curl -d' says it is a form."""
    try:
        return NewTeam.model_validate_json(await request.body() or "{}")
    except ValidationError as error:
        raise HTTPException(422, error.errors(include_url=False, include_context=False, include_input=False)) from None


router = APIRouter(prefix="/api/eval", dependencies=[Depends(require_eval_hooks)])


@router.post("/team")
async def new_team(request: Request, wanted: Annotated[NewTeam, Depends(read_new_team)]) -> dict:
    api_key = await create_team(
        request.app.state.pool,
        name=f"eval-{uuid.uuid4()}",
        rpm=wanted.rpm or RPM_IF_NOT_SET,
        monthly_inr=BUDGET_INR_IF_NOT_SET if wanted.budget_inr is None else wanted.budget_inr,
        blocked_topics=wanted.blocked_topics,
        # A cached answer costs nothing, so with the cache on, repeating one question would never use up a budget.
        cache=CacheSettings(enabled=wanted.budget_inr is None),
    )
    return {"api_key": api_key}


@router.get("/providers")
async def providers(request: Request) -> dict:
    """The names that 'X-Tomato-Chaos: fail-provider=<name>' accepts."""
    return {"providers": await list_provider_names(request.app.state.pool)}
