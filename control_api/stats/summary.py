"""The numbers on the dashboard. Everything is calculated from the traces when someone looks."""

from datetime import UTC, datetime, timedelta

import asyncpg

# How far back to look, and how much time one point in the chart covers.
RANGES = {
    "1h": (timedelta(hours=1), timedelta(minutes=2)),
    "24h": (timedelta(hours=24), timedelta(hours=1)),
    "7d": (timedelta(days=7), timedelta(hours=6)),
    "30d": (timedelta(days=30), timedelta(days=1)),
}

# Latency counts only real answers. A refused request takes 5 ms and would make the gateway look faster than it is.
# An error is a call that we could not answer (5xx). A refusal (4xx) is a limit or a guardrail doing its job.
LATENCY = """
    percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status_code = 200) AS p50_ms,
    percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status_code = 200) AS p95_ms
"""
NUMBERS = f"""
    count(*) AS requests,
    {LATENCY},
    (avg((status_code >= 500)::int))::float AS error_rate,
    count(*) FILTER (WHERE status_code BETWEEN 400 AND 499) AS refused,
    COALESCE(sum(cost_inr), 0)::float AS cost_inr,
    COALESCE(sum(saved_inr), 0)::float AS saved_inr,
    (avg((cache = 'hit')::int) FILTER (WHERE cache <> 'skipped'))::float AS cache_hit_rate
"""


async def summarize(pool: asyncpg.Pool, range_name: str) -> dict:
    length, step = RANGES[range_name]
    since = datetime.now(UTC) - length
    total = await pool.fetchrow(
        f"""
        SELECT {NUMBERS},
               percentile_disc(0.95) WITHIN GROUP (ORDER BY overhead_ms) FILTER (WHERE status_code = 200)
                   AS p95_overhead_ms
        FROM traces WHERE created_at >= $1
        """,
        since,
    )
    teams = await pool.fetch(
        f"""
        SELECT COALESCE(teams.name, 'unknown key') AS team, {NUMBERS}
        FROM traces LEFT JOIN teams ON teams.id = traces.team_id
        WHERE traces.created_at >= $1
        GROUP BY teams.name ORDER BY cost_inr DESC, requests DESC LIMIT 50
        """,
        since,
    )
    points = await pool.fetch(
        f"""
        SELECT date_bin($2, created_at, TIMESTAMPTZ '2026-01-01 00:00+05:30') AS time, {LATENCY}  -- days start in India
        FROM traces WHERE created_at >= $1 AND status_code = 200
        GROUP BY time ORDER BY time
        """,
        since,
        step,
    )
    return {
        "since": since,
        "step_seconds": step.total_seconds(),
        "total": dict(total),
        "teams": [dict(row) for row in teams],
        "points": [dict(row) for row in points],
    }
