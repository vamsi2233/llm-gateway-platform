"""Creates teams. The control API and its test hook will use this too."""

import asyncpg

from shared.keys import hash_key, new_key


async def create_team(pool: asyncpg.Pool, name: str, rpm: int = 60, policy: str = "cheapest") -> str:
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
            "INSERT INTO routes (team_id, name, policy, is_default) VALUES ($1, 'default', $2, TRUE)",
            team_id,
            policy,
        )
    return key
