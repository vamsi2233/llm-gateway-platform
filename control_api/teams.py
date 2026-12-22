"""Creates teams. The control API and its test hook will use this too."""

from decimal import Decimal

import asyncpg

from shared.keys import hash_key, new_key


async def create_team(
    pool: asyncpg.Pool,
    name: str,
    rpm: int = 60,
    policy: str = "cheapest",
    monthly_inr: Decimal | None = None,
    monthly_tokens: int | None = None,
    blocked_topics: list[str] | None = None,
) -> str:
    """Create a team with one key and a default route. Returns the key, which is shown only once."""
    key = new_key()
    async with pool.acquire() as connection, connection.transaction():
        team_id = await connection.fetchval("INSERT INTO teams (name) VALUES ($1) RETURNING id", name)
        await connection.execute(
            "INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm) VALUES ($1, $2, $3, $4)",
            team_id,
            hash_key(key),
            key[:8],
            rpm,
        )
        await connection.execute(
            "INSERT INTO routes (team_id, name, policy, is_default) VALUES ($1, 'default', $2, TRUE)", team_id, policy
        )
        await connection.execute(
            "INSERT INTO budgets (team_id, monthly_tokens, monthly_inr) VALUES ($1, $2, $3)",
            team_id,
            monthly_tokens,
            monthly_inr,
        )
        await connection.execute(
            "INSERT INTO guardrail_policies (team_id, blocked_topics) VALUES ($1, $2)", team_id, blocked_topics or []
        )
    return key
