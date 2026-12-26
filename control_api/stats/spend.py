"""What each team spent in a period that people talk about, such as yesterday. Days start in India."""

from datetime import datetime, timedelta, timezone
from typing import Literal

import asyncpg

INDIA = timezone(timedelta(hours=5, minutes=30))
Period = Literal["today", "yesterday", "last_7_days", "this_month"]


def find_period(period: Period, now: datetime) -> tuple[datetime, datetime]:
    """The start and the end of the period."""
    today = now.astimezone(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "yesterday":
        return today - timedelta(days=1), today
    starts = {"today": today, "last_7_days": today - timedelta(days=6), "this_month": today.replace(day=1)}
    return starts[period], now


async def spend_by_team(pool: asyncpg.Pool, period: Period) -> dict:
    """The teams that made calls, the one that spent the most first."""
    since, until = find_period(period, datetime.now(INDIA))
    rows = await pool.fetch(
        """
        SELECT COALESCE(teams.name, 'unknown key') AS team, count(*) AS requests,
               COALESCE(sum(cost_inr), 0)::float AS cost_inr,
               COALESCE(sum(saved_inr), 0)::float AS saved_by_cache_inr,
               COALESCE(sum(input_tokens + output_tokens), 0)::bigint AS tokens
        FROM traces LEFT JOIN teams ON teams.id = traces.team_id
        WHERE traces.created_at >= $1 AND traces.created_at < $2
        GROUP BY teams.name ORDER BY cost_inr DESC, requests DESC LIMIT 50
        """,
        since,
        until,
    )
    return {"from": since.isoformat(), "until": until.isoformat(), "teams": [dict(row) for row in rows]}
