"""Shows the providers. To add or change one, edit config/providers.json."""

import asyncpg


async def list_provider_names(pool: asyncpg.Pool) -> list[str]:
    rows = await pool.fetch("SELECT name FROM providers WHERE enabled ORDER BY name")
    return [row["name"] for row in rows]
