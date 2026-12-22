"""Connection to Postgres."""

import asyncpg

# These errors mean that Postgres cannot be reached, not that a query is wrong.
DATABASE_IS_DOWN = (
    OSError,
    TimeoutError,
    asyncpg.InterfaceError,
    asyncpg.PostgresConnectionError,
    asyncpg.OperatorInterventionError,
    asyncpg.TooManyConnectionsError,
)


async def connect(database_url: str) -> asyncpg.Pool:
    """Open a pool: a small set of connections that requests share."""
    return await asyncpg.create_pool(database_url, min_size=1, max_size=10, command_timeout=10)
