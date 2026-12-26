"""The latest traces, and everything about one of them."""

import json
from datetime import UTC, datetime
from uuid import UUID

import asyncpg

from control_api.stats.summary import RANGES

TRACE = """
    SELECT traces.request_id::text, traces.created_at, teams.name AS team, routes.name AS route, status_code, error_code,
           models.provider_name AS provider, models.name AS model, input_tokens, output_tokens, cost_inr::float,
           latency_ms, first_text_ms, overhead_ms, cache, streamed, private_data, json_repaired, chaos,
           EXISTS (SELECT FROM provider_attempts
                   WHERE provider_attempts.request_id = traces.request_id AND model_id <> traces.model_id) AS fallback
    FROM traces
    LEFT JOIN teams ON teams.id = traces.team_id
    LEFT JOIN routes ON routes.id = traces.route_id
    LEFT JOIN models ON models.id = traces.model_id
"""


async def list_latest(pool: asyncpg.Pool, range_name: str) -> list[dict]:
    since = datetime.now(UTC) - RANGES[range_name][0]
    rows = await pool.fetch(f"{TRACE} WHERE traces.created_at >= $1 ORDER BY traces.created_at DESC LIMIT 50", since)
    return [dict(row) for row in rows]


async def list_failed(pool: asyncpg.Pool, range_name: str) -> list[dict]:
    """The latest calls without an answer: refused by a limit or a guardrail (4xx), or failed (5xx)."""
    since = datetime.now(UTC) - RANGES[range_name][0]
    rows = await pool.fetch(
        f"{TRACE} WHERE traces.created_at >= $1 AND status_code >= 400 ORDER BY traces.created_at DESC LIMIT 20", since
    )
    return [dict(row) for row in rows]


async def find_trace(pool: asyncpg.Pool, request_id: UUID) -> dict | None:
    """One trace with every try and the text. Private data was replaced before the trace was saved."""
    row = await pool.fetchrow(f"{TRACE} WHERE traces.request_id = $1", request_id)
    if row is None:
        return None
    text = await pool.fetchrow("SELECT request, response FROM traces WHERE request_id = $1", request_id)
    attempts = await pool.fetch(
        """
        SELECT attempt, provider_name AS provider, name AS model, outcome, latency_ms
        FROM provider_attempts JOIN models ON models.id = model_id
        WHERE request_id = $1 ORDER BY attempt
        """,
        request_id,
    )
    return {
        **row,
        "attempts": [dict(attempt) for attempt in attempts],
        "request": json.loads(text["request"] or "null"),
        "response": json.loads(text["response"] or "null"),
    }
