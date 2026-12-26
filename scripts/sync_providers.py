"""Copies the providers file into Postgres.

The file is the only place we edit. The tables are a copy, so that routes and traces can point at a model.
"""

import json
import os
from decimal import Decimal
from pathlib import Path

import asyncpg


async def sync_providers(pool: asyncpg.Pool, path: str) -> None:
    file = json.loads(Path(path).read_text(), parse_float=Decimal)
    usd_to_inr = Decimal(file["usd_to_inr"])

    async with pool.acquire() as connection, connection.transaction():
        # Switch everything off first. Whatever is still in the file is switched on again below.
        await connection.execute("UPDATE providers SET enabled = FALSE")
        await connection.execute("UPDATE models SET enabled = FALSE")

        for name, provider in file["providers"].items():
            if not provider.get("enabled", True):
                continue
            base_url = os.path.expandvars(provider["base_url"])  # fills in names such as $MODAL_BASE_URL
            if "$" in base_url:
                print(f"{name} is off: {provider['base_url']} needs an environment variable that is not set")
                continue
            await connection.execute(
                """
                INSERT INTO providers (name, base_url, api_key_env, backup_only) VALUES ($1, $2, $3, $4)
                ON CONFLICT (name) DO UPDATE
                SET base_url = excluded.base_url, api_key_env = excluded.api_key_env,
                    backup_only = excluded.backup_only, enabled = TRUE
                """,
                name,
                base_url,
                provider["api_key_env"],
                provider.get("backup_only", False),
            )
            for model_name, model in provider["models"].items():
                model_id = await connection.fetchval(
                    """
                    INSERT INTO models (provider_name, name, supports_tools, supports_json, extra_body)
                    VALUES ($1, $2, $3, $4, $5)
                    ON CONFLICT (provider_name, name) DO UPDATE
                    SET supports_tools = excluded.supports_tools, supports_json = excluded.supports_json,
                        extra_body = excluded.extra_body, enabled = TRUE
                    RETURNING id
                    """,
                    name,
                    model_name,
                    model["supports_tools"],
                    model["supports_json"],
                    json.dumps(model.get("extra_body", {})),
                )
                await save_price(
                    connection,
                    model_id,
                    round(model["input_usd_per_million"] * usd_to_inr, 4),
                    round(model["output_usd_per_million"] * usd_to_inr, 4),
                )


async def save_price(connection, model_id: int, input_inr: Decimal, output_inr: Decimal) -> None:
    """Add a new price only when it changed, so the old one keeps its dates."""
    latest = await connection.fetchrow(
        """
        SELECT input_inr_per_million, output_inr_per_million FROM model_prices
        WHERE model_id = $1 ORDER BY valid_from DESC LIMIT 1
        """,
        model_id,
    )
    if latest is None or tuple(latest) != (input_inr, output_inr):
        await connection.execute(
            """
            INSERT INTO model_prices (model_id, input_inr_per_million, output_inr_per_million)
            VALUES ($1, $2, $3)
            """,
            model_id,
            input_inr,
            output_inr,
        )
