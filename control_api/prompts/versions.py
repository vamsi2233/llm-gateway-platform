"""Saves prompt versions and decides which one is in production."""

import asyncpg
from redis.asyncio import Redis

from shared.prompts import find_variables
from shared.redis import announce_settings_change


async def save_version(pool: asyncpg.Pool, name: str, template: str) -> int:
    """Save a new version and return its number. Existing versions never change."""
    async with pool.acquire() as connection, connection.transaction():
        # The update changes nothing, but it locks the prompt, so that two people cannot get the same number.
        prompt_id = await connection.fetchval(
            "INSERT INTO prompts (name) VALUES ($1) ON CONFLICT (name) DO UPDATE SET name = $1 RETURNING id", name
        )
        return await connection.fetchval(
            """
            INSERT INTO prompt_versions (prompt_id, version, template, variables)
            SELECT $1, COALESCE(max(version), 0) + 1, $2, $3 FROM prompt_versions WHERE prompt_id = $1
            RETURNING version
            """,
            prompt_id,
            template,
            find_variables(template),
        )


async def promote(pool: asyncpg.Pool, redis: Redis, name: str, version: int) -> bool:
    """Put a version in production. To roll back, promote an older one. Returns False if it does not exist."""
    changed = await pool.fetchval(
        """
        INSERT INTO prompt_labels (prompt_id, label, version_id)
        SELECT prompts.id, 'production', prompt_versions.id
        FROM prompts JOIN prompt_versions ON prompt_versions.prompt_id = prompts.id
        WHERE name = $1 AND version = $2
        ON CONFLICT (prompt_id, label) DO UPDATE SET version_id = EXCLUDED.version_id, updated_at = now()
        RETURNING version_id
        """,
        name,
        version,
    )
    if changed is None:
        return False
    await announce_settings_change(redis)
    return True


async def list_prompts(pool: asyncpg.Pool) -> list[dict]:
    """Every version of every prompt, the newest first."""
    rows = await pool.fetch(
        """
        SELECT name, version, template, created_at, prompt_labels.version_id IS NOT NULL AS in_production
        FROM prompts
        JOIN prompt_versions ON prompt_versions.prompt_id = prompts.id
        LEFT JOIN prompt_labels ON prompt_labels.version_id = prompt_versions.id AND label = 'production'
        ORDER BY name, version DESC
        """
    )
    return [dict(row) for row in rows]
