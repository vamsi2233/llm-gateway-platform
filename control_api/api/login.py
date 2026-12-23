"""Logging in and out, and the check that protects every admin page and API."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from control_api.auth.sessions import VALID_SECONDS

COOKIE = "session"
PAGES = Path(__file__).parent.parent / "pages"

router = APIRouter()


class Login(BaseModel):
    password: str


def is_logged_in(request: Request) -> bool:
    return request.app.state.sessions.is_valid(request.cookies.get(COOKIE, ""))


async def require_login(request: Request) -> None:
    if not is_logged_in(request):
        raise HTTPException(401, "please log in")


@router.get("/login")
async def login_page() -> FileResponse:
    return FileResponse(PAGES / "login.html")


@router.post("/api/login")
async def login(request: Request, response: Response, given: Login) -> dict:
    sessions = request.app.state.sessions
    if not sessions.is_password(given.password):
        raise HTTPException(401, "wrong password")
    response.set_cookie(
        COOKIE,
        sessions.create(),
        max_age=VALID_SECONDS,
        httponly=True,  # JavaScript cannot read it
        samesite="strict",  # other websites cannot use it
        secure=request.headers.get("X-Forwarded-Proto") == "https",  # Caddy tells us; local pages have no HTTPS
    )
    return {"ok": True}


@router.post("/api/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE)
    return {"ok": True}
