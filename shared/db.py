"""Connection to Postgres."""

import asyncpg


async def connect(database_url: str) -> asyncpg.Pool:
    """Open a pool: a small set of connections that requests share."""
    return await asyncpg.create_pool(database_url, min_size=1, max_size=10)
