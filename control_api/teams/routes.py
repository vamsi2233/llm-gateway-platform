"""Extra routes of a team, each with its own policy. The default route is part of the team's settings."""

import asyncpg


async def save_route(pool: asyncpg.Pool, team_id: int, name: str, policy: str) -> bool:
    """Add a route, or change its policy if the team already has it. False if there is no such team."""
    return bool(
        await pool.fetchval(
            """
            INSERT INTO routes (team_id, name, policy) SELECT id, $2, $3 FROM teams WHERE id = $1
            ON CONFLICT (team_id, name) DO UPDATE SET policy = excluded.policy, removed_at = NULL
            RETURNING id
            """,
            team_id,
            name,
            policy,
        )
    )


async def remove_route(pool: asyncpg.Pool, team_id: int, route_id: int) -> bool:
    """Requests that still use its name then go to the default route. The row stays, because old traces point to it."""
    return bool(
        await pool.fetchval(
            """
            UPDATE routes SET removed_at = now()
            WHERE id = $2 AND team_id = $1 AND NOT is_default AND removed_at IS NULL RETURNING id
            """,
            team_id,
            route_id,
        )
    )
