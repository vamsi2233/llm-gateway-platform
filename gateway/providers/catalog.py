"""The models we can use, and the provider that serves each one."""

import logging
import os
from dataclasses import dataclass

import asyncpg
import httpx

from gateway.providers.base import Provider
from gateway.providers.google import GoogleProvider
from gateway.providers.openai_compatible import OpenAICompatibleProvider
from shared.config import Config

log = logging.getLogger("gateway")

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


class NoModelAvailable(Exception):
    """No enabled model can handle this request."""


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
        SELECT DISTINCT ON (models.id) models.*, input_inr_per_million, output_inr_per_million
        FROM models JOIN model_prices ON model_prices.model_id = models.id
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
            )
            for row in rows
            if row["provider_name"] in providers
        ]
    )
