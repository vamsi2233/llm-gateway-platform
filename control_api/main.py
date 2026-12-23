"""The control API: people manage the platform here. LLM calls never pass through it."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from control_api.api.conversations import router as conversations_router
from control_api.api.eval_hooks import router as eval_hooks_router
from shared.config import load_config
from shared.db import connect


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.config = load_config()
    app.state.pool = await connect(app.state.config.database_url)
    yield
    await app.state.pool.close()


app = FastAPI(title="Tomato AI Control API", lifespan=lifespan)
app.include_router(eval_hooks_router)
app.include_router(conversations_router)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
