"""Lists the teams, and changes their settings and keys. The admin page uses this."""

from dataclasses import dataclass
from decimal import Decimal

import asyncpg

from control_api.teams.create import CacheSettings
from shared.keys import hash_key, new_key

# The keys of these teams come from the server's settings. Without its key, the program stops working.
OUR_PROGRAMS = ("refund-agent", "eval-runner")


@dataclass
class TeamChanges:
    rpm: int  # for each key of the team
    policy: str
    monthly_inr: Decimal | None  # None means no limit
    monthly_tokens: int | None
    blocked_topics: list[str]
    cache: CacheSettings


async def list_teams(pool: asyncpg.Pool) -> list[dict]:
    """Every team with its settings, its working keys, and what it used this month (India time)."""
    teams = await pool.fetch(
        """
        SELECT teams.id, teams.name, teams.created_at, routes.policy,
               budgets.monthly_inr::float, budgets.monthly_tokens, guardrail_policies.blocked_topics,
               cache_enabled, cache_threshold::float, cache_ttl_seconds, cache_check,
               used.inr AS used_inr, used.tokens AS used_tokens
        FROM teams
        JOIN routes ON routes.team_id = teams.id AND is_default
        JOIN budgets ON budgets.team_id = teams.id
        JOIN guardrail_policies ON guardrail_policies.team_id = teams.id
        CROSS JOIN LATERAL (
            SELECT COALESCE(sum(cost_inr), 0)::float AS inr,
                   COALESCE(sum(input_tokens + output_tokens), 0)::bigint AS tokens
            FROM traces
            WHERE team_id = teams.id AND created_at >= date_trunc('month', now(), 'Asia/Kolkata')
        ) AS used
        ORDER BY teams.id DESC
        """
    )
    keys = await pool.fetch(
        "SELECT id, team_id, key_prefix, rpm, created_at FROM api_keys WHERE revoked_at IS NULL ORDER BY id"
    )
    routes = await pool.fetch(
        "SELECT id, team_id, name, policy FROM routes WHERE NOT is_default AND removed_at IS NULL ORDER BY name"
    )
    return [
        {
            **team,
            "is_ours": team["name"] in OUR_PROGRAMS,
            "keys": [dict(key) for key in keys if key["team_id"] == team["id"]],
            "routes": [dict(route) for route in routes if route["team_id"] == team["id"]],
        }
        for team in teams
    ]


async def change_team(pool: asyncpg.Pool, team_id: int, wanted: TeamChanges) -> bool:
    """Save all settings of a team, or none of them. Returns False if there is no such team."""
    async with pool.acquire() as connection, connection.transaction():
        found = await connection.fetchval(
            """
            UPDATE teams SET cache_enabled = $2, cache_threshold = $3, cache_ttl_seconds = $4, cache_check = $5
            WHERE id = $1 RETURNING id
            """,
            team_id,
            wanted.cache.enabled,
            wanted.cache.threshold,
            wanted.cache.ttl_seconds,
            wanted.cache.check,
        )
        if found is None:
            return False
        await connection.execute("UPDATE api_keys SET rpm = $2 WHERE team_id = $1", team_id, wanted.rpm)
        await connection.execute(
            "UPDATE routes SET policy = $2 WHERE team_id = $1 AND is_default", team_id, wanted.policy
        )
        await connection.execute(
            "UPDATE budgets SET monthly_inr = $2, monthly_tokens = $3 WHERE team_id = $1",
            team_id,
            wanted.monthly_inr,
            wanted.monthly_tokens,
        )
        await connection.execute(
            "UPDATE guardrail_policies SET blocked_topics = $2 WHERE team_id = $1", team_id, wanted.blocked_topics
        )
    return True


async def is_ours(pool: asyncpg.Pool, team_id: int) -> bool:
    return await pool.fetchval("SELECT name FROM teams WHERE id = $1", team_id) in OUR_PROGRAMS


async def add_key(pool: asyncpg.Pool, team_id: int) -> str | None:
    """Make one more key with the same limit as the team's newest key. Returns the key, which is shown only once."""
    key = new_key()
    added = await pool.fetchval(
        """
        INSERT INTO api_keys (team_id, key_hash, key_prefix, rpm)
        SELECT team_id, $2, $3, rpm FROM api_keys WHERE team_id = $1 ORDER BY id DESC LIMIT 1
        RETURNING id
        """,
        team_id,
        hash_key(key),
        key[:8],
    )
    return key if added else None


async def revoke_key(pool: asyncpg.Pool, team_id: int, key_id: int) -> bool:
    """Switch a key off for good. Its row stays, because old traces point to it."""
    return bool(
        await pool.fetchval(
            "UPDATE api_keys SET revoked_at = now() WHERE id = $2 AND team_id = $1 AND revoked_at IS NULL RETURNING id",
            team_id,
            key_id,
        )
    )
