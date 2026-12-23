"""Creates the parts of the gateway and connects them.

Start it with: uvicorn gateway.main:app
"""

import asyncio
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from gateway.api.chat import router as chat_router
from gateway.api.errors import add_error_handlers
from gateway.cache.semantic_cache import SemanticCache
from gateway.core.service import GatewayService
from gateway.embeddings.embedder import load_embedder
from gateway.guardrails.blocked_topics import BlockedTopicGuardrail
from gateway.guardrails.private_data import PrivateDataGuardrail
from gateway.limits.limiter import Limiter
from gateway.limits.redis_store import RedisLimitStore
from gateway.providers.catalog import follow_quality_scores, load_catalog
from gateway.routing.breaker import CircuitBreaker
from gateway.routing.breaker_store import RedisBreakerStore
from gateway.routing.fallback import FallbackCaller
from gateway.routing.router import Router
from gateway.routing.stats import ModelStats
from gateway.routing.yes_no import YesNoModel
from gateway.settings.memory_copy import follow_changes
from gateway.settings.prompts import PromptRegistry
from gateway.settings.team_settings import TeamSettings
from gateway.tracing.recorder import TraceRecorder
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

    teams = TeamSettings(pool)
    limiter = Limiter(RedisLimitStore(redis), pool, config.platform_daily_inr)
    stats = ModelStats()
    catalog = await load_catalog(pool, client, config)
    router = Router(catalog, stats)
    caller = FallbackCaller(CircuitBreaker(RedisBreakerStore(redis)), stats)
    recorder = TraceRecorder(redis)

    embedder = load_embedder(config.embedding_model_folder)
    yes_no = YesNoModel(catalog, caller)
    guardrails = [PrivateDataGuardrail(), BlockedTopicGuardrail(embedder, yes_no)]  # the order matters

    app.state.teams = teams
    prompts = PromptRegistry(pool)
    cache = SemanticCache(pool, embedder, yes_no)
    app.state.service = GatewayService(limiter, prompts, guardrails, cache, router, caller, recorder)
    background = [
        asyncio.create_task(recorder.run()),
        asyncio.create_task(follow_changes(config.redis_url, [teams.copy, prompts.copy])),
        asyncio.create_task(follow_quality_scores(pool, catalog)),
    ]
    yield
    # The server has already finished its open requests.
    await app.state.service.close()
    for task in background:
        task.cancel()
    await client.aclose()
    await redis.aclose()
    await pool.close()


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
app.include_router(chat_router)
add_error_handlers(app)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
