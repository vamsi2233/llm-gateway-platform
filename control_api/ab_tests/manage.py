"""Starts and ends A/B tests."""

import asyncpg

from control_api.shadow.settings import RUNNER_TEAM


async def start(pool: asyncpg.Pool, team: str, model_a: str, model_b: str, percent_b: int) -> bool:
    """Start a test, and end the one that runs now. Returns False if the team or a model does not exist."""
    async with pool.acquire() as connection, connection.transaction():
        row = await connection.fetchrow(
            """
            SELECT teams.id AS team_id, a.id AS model_a, b.id AS model_b FROM teams, models AS a, models AS b
            WHERE teams.name = $1 AND teams.name <> $4
              AND a.name = $2 AND a.enabled AND b.name = $3 AND b.enabled AND a.id <> b.id
            LIMIT 1
            """,
            team,
            model_a,
            model_b,
            RUNNER_TEAM,
        )
        if row is None:
            return False
        await connection.execute(
            "UPDATE ab_tests SET ended_at = now() WHERE team_id = $1 AND ended_at IS NULL", row["team_id"]
        )
        await connection.execute(
            "INSERT INTO ab_tests (team_id, model_a, model_b, percent_b) VALUES ($1, $2, $3, $4)", *row, percent_b
        )
        return True


async def stop(pool: asyncpg.Pool, test_id: int) -> None:
    """The team's own policy chooses the model again. The numbers stay."""
    await pool.execute("UPDATE ab_tests SET ended_at = now() WHERE id = $1 AND ended_at IS NULL", test_id)
