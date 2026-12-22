"""Creates the parts of the gateway and connects them.

Start it with: uvicorn gateway.main:app
"""

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from gateway.api.chat import router
from gateway.api.errors import add_error_handlers
from gateway.core.service import GatewayService
from gateway.providers.catalog import load_catalog
from gateway.settings.team_settings import TeamSettings
from shared.config import load_config
from shared.db import connect

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_config()
    pool = await connect(config.database_url)
    # Our own timeouts are in the provider class. One open stream needs one connection.
    client = httpx.AsyncClient(timeout=None, limits=httpx.Limits(max_connections=1000))

    app.state.teams = TeamSettings(pool)
    app.state.service = GatewayService(await load_catalog(pool, client, config))
    yield
    await client.aclose()
    await pool.close()


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
app.include_router(router)
add_error_handlers(app)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
