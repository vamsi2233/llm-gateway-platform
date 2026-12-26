"""The models we can use, and the provider that serves each one."""

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field, replace

import asyncpg
import httpx

from gateway.providers.base import Provider, Usage
from gateway.providers.google import GoogleProvider
from gateway.providers.openai_compatible import OpenAICompatibleProvider
from shared.config import Config
from shared.db import DATABASE_IS_DOWN

log = logging.getLogger("gateway")

SCORES_EVERY_SECONDS = 60

# Providers that need special handling. Every other one is plain OpenAI-compatible.
SPECIAL_PROVIDERS = {"google": GoogleProvider}


@dataclass(frozen=True)
class Model:
    id: int
    name: str
    provider: Provider
    supports_tools: bool
    supports_json: bool
    input_price: float  # ₹ for one million tokens
    output_price: float
    quality_score: float  # from 0 to 1, set by our evals
    extra_body: dict = field(default_factory=dict)  # settings that only this model has, such as "do not think"
    backup_only: bool = False  # its provider is used only after all the others failed

    def cost_micro_inr(self, usage: Usage) -> int:
        """In millionths of a rupee. The prices are for a million tokens, so the two millions cancel out."""
        return round(usage.input_tokens * self.input_price + usage.output_tokens * self.output_price)


class ModelCatalog:
    def __init__(self, models: list[Model]):
        self.models = models


async def load_catalog(pool: asyncpg.Pool, client: httpx.AsyncClient, config: Config) -> ModelCatalog:
    providers: dict[str, Provider] = {}
    for row in await pool.fetch("SELECT name, base_url, api_key_env FROM providers WHERE enabled"):
        api_key = os.environ.get(row["api_key_env"])
        if not api_key:
            log.warning("provider %s is off: %s is not set", row["name"], row["api_key_env"])
            continue
        provider_class = SPECIAL_PROVIDERS.get(row["name"], OpenAICompatibleProvider)
        providers[row["name"]] = provider_class(row["name"], row["base_url"], api_key, client, config)

    rows = await pool.fetch(
        """
        SELECT DISTINCT ON (models.id) models.*, backup_only, input_inr_per_million, output_inr_per_million
        FROM models
        JOIN providers ON providers.name = models.provider_name
        JOIN model_prices ON model_prices.model_id = models.id
        WHERE models.enabled
        ORDER BY models.id, model_prices.valid_from DESC  -- the first row for each model has the latest price
        """
    )
    return ModelCatalog(
        [
            Model(
                id=row["id"],
                name=row["name"],
                provider=providers[row["provider_name"]],
                supports_tools=row["supports_tools"],
                supports_json=row["supports_json"],
                input_price=float(row["input_inr_per_million"]),
                output_price=float(row["output_inr_per_million"]),
                quality_score=float(row["quality_score"]),
                extra_body=json.loads(row["extra_body"]),
                backup_only=row["backup_only"],
            )
            for row in rows
            if row["provider_name"] in providers
        ]
    )


async def load_quality_scores(pool: asyncpg.Pool, catalog: ModelCatalog) -> None:
    scores = {
        row["id"]: float(row["quality_score"]) for row in await pool.fetch("SELECT id, quality_score FROM models")
    }
    catalog.models = [replace(model, quality_score=scores[model.id]) for model in catalog.models]


async def follow_quality_scores(pool: asyncpg.Pool, catalog: ModelCatalog) -> None:
    """Evals change the scores while we run. Everything else about a model changes only with a new deployment."""
    while True:
        await asyncio.sleep(SCORES_EVERY_SECONDS)
        try:
            await load_quality_scores(pool, catalog)
        except DATABASE_IS_DOWN:
            log.warning("the database is down, using old quality scores")
