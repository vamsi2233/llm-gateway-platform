"""Which team tries which candidate model, and with how many of its calls."""

import asyncpg

RUNNER_TEAM = "eval-runner"  # this team makes the copies. A copy of a copy would never end.


async def list_settings(pool: asyncpg.Pool) -> list[dict]:
    rows = await pool.fetch(
        """
        SELECT teams.name AS team, models.name AS model, percent, started_at
        FROM shadow_settings
        JOIN teams ON teams.id = team_id
        JOIN models ON models.id = model_id
        ORDER BY teams.name
        """
    )
    return [dict(row) for row in rows]


async def list_choices(pool: asyncpg.Pool) -> dict:
    """What the form offers. Teams made by the test hook are left out."""
    teams = await pool.fetch(
        "SELECT name FROM teams WHERE name <> $1 AND name NOT LIKE 'eval-%' ORDER BY name", RUNNER_TEAM
    )
    models = await pool.fetch(
        """
        SELECT models.name, backup_only FROM models JOIN providers ON providers.name = provider_name
        WHERE models.enabled ORDER BY backup_only, models.name
        """
    )
    return {"teams": [team["name"] for team in teams], "models": [dict(model) for model in models]}


async def start(pool: asyncpg.Pool, team: str, model: str, percent: int) -> bool:
    """Start, or change the model or the share. Returns False if the team or the model does not exist."""
    return bool(
        await pool.fetchval(
            """
            INSERT INTO shadow_settings (team_id, model_id, percent)
            SELECT teams.id, models.id, $3 FROM teams, models
            WHERE teams.name = $1 AND teams.name <> $4 AND models.name = $2 AND models.enabled
            LIMIT 1
            ON CONFLICT (team_id) DO UPDATE
                SET model_id = EXCLUDED.model_id, percent = EXCLUDED.percent, started_at = now()
            RETURNING team_id
            """,
            team,
            model,
            percent,
            RUNNER_TEAM,
        )
    )


async def stop(pool: asyncpg.Pool, team: str) -> None:
    """No more copies. The results stay."""
    await pool.execute(
        "DELETE FROM shadow_settings USING teams WHERE teams.id = shadow_settings.team_id AND teams.name = $1", team
    )
