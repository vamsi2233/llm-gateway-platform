"""Creates the parts of the gateway and connects them.

Start it with: uvicorn gateway.main:app
"""

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from gateway.api.chat import router as chat_router
from gateway.api.errors import add_error_handlers
from gateway.core.service import GatewayService
from gateway.providers.catalog import load_catalog
from gateway.routing.breaker import CircuitBreaker
from gateway.routing.breaker_store import RedisBreakerStore
from gateway.routing.fallback import FallbackCaller
from gateway.routing.router import Router
from gateway.routing.stats import ModelStats
from gateway.settings.team_settings import TeamSettings
from shared.config import load_config
from shared.db import connect
from shared.redis import connect_redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_config()
    pool = await connect(config.database_url)
    redis = connect_redis(config.redis_url)
    # Our own timeouts are in the provider class. One open stream needs one connection.
    client = httpx.AsyncClient(timeout=None, limits=httpx.Limits(max_connections=1000))

    app.state.teams = TeamSettings(pool)
    stats = ModelStats()
    router = Router(await load_catalog(pool, client, config), stats)
    caller = FallbackCaller(CircuitBreaker(RedisBreakerStore(redis)), stats)
    app.state.service = GatewayService(router, caller)
    yield
    await client.aclose()
    await redis.aclose()
    await pool.close()


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
app.include_router(chat_router)
add_error_handlers(app)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
