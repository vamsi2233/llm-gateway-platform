"""The control API: people manage the platform here. LLM calls never pass through it."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from control_api.api import ab_tests, dashboard, evals, login, shadow, teams
from control_api.api.conversations import router as conversations_router
from control_api.api.eval_hooks import router as eval_hooks_router
from control_api.auth.sessions import Sessions
from control_api.mcp.access import NeedsPassword
from control_api.mcp.server import create_mcp_server, to_web_app
from shared.config import load_config
from shared.db import connect
from shared.redis import connect_redis


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.config = load_config()
    app.state.pool = await connect(app.state.config.database_url)
    app.state.redis = connect_redis(app.state.config.redis_url)
    app.state.sessions = Sessions(app.state.config.admin_password)
    async with mcp_server.session_manager.run():
        yield
    await app.state.redis.aclose()
    await app.state.pool.close()


app = FastAPI(title="Tomato AI Control API", lifespan=lifespan)
app.include_router(eval_hooks_router)
app.include_router(conversations_router)
app.include_router(login.router)
for feature in (dashboard, evals, teams, shadow, ab_tests):
    app.include_router(feature.pages)
    app.include_router(feature.router)  # needs a login
app.mount("/static", StaticFiles(directory=login.PAGES / "static"))

mcp_server = create_mcp_server(app)
app.add_route("/mcp", NeedsPassword(to_web_app(mcp_server)))


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
