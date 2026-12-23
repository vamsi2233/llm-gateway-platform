"""Creates a team with everything it needs. The test hook and the create_team script both use this."""

from dataclasses import dataclass
from decimal import Decimal

import asyncpg

from shared.keys import hash_key, new_key


@dataclass
class CacheSettings:
    enabled: bool = True
    threshold: Decimal = Decimal("0.95")  # how similar two questions must be, from 0 to 1
    ttl_seconds: int = 86400
    check: bool = False  # a small model must also agree to a similar match


async def create_team(
    pool: asyncpg.Pool,
    name: str,
    rpm: int = 60,
    policy: str = "cheapest",
    monthly_inr: Decimal | None = None,
    monthly_tokens: int | None = None,
    blocked_topics: list[str] | None = None,
    cache: CacheSettings | None = None,
    key: str | None = None,
) -> str:
    """Create a team with one key and a default route. Returns the key, which is shown only once.

    Normally the key is new. Our own programs bring theirs (see ensure_team).
    """
    key = key or new_key()
    cache = cache or CacheSettings()
    async with pool.acquire() as connection, connection.transaction():
        team_id = await connection.fetchval(
            """
            INSERT INTO teams (name, cache_enabled, cache_threshold, cache_ttl_seconds, cache_check)
            VALUES ($1, $2, $3, $4, $5) RETURNING id
            """,
            name,
            cache.enabled,
            cache.threshold,
            cache.ttl_seconds,
            cache.check,
        )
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


async def ensure_team(
    pool: asyncpg.Pool, name: str, key: str, rpm: int, monthly_inr: Decimal, policy: str = "cheapest"
) -> None:
    """For our own programs, such as the refund agent. Their key comes from the settings, not from us.

    The key in the settings may have changed since the last start, and then the old one must stop working.
    """
    team_id = await pool.fetchval("SELECT id FROM teams WHERE name = $1", name)
    if team_id is None:
        await create_team(
            pool, name, rpm=rpm, policy=policy, monthly_inr=monthly_inr, cache=CacheSettings(enabled=False), key=key
        )
    else:
        await pool.execute(
            "UPDATE api_keys SET key_hash = $2, key_prefix = $3 WHERE team_id = $1", team_id, hash_key(key), key[:8]
        )
        await pool.execute("UPDATE routes SET policy = $2 WHERE team_id = $1 AND is_default", team_id, policy)
