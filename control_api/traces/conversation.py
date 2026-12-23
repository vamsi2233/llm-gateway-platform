"""The LLM calls that belong to one conversation."""

import asyncpg


async def list_calls(pool: asyncpg.Pool, conversation_id: str) -> list[dict]:
    """Only numbers and names, never the text."""
    rows = await pool.fetch(
        """
        SELECT request_id::text, traces.created_at, status_code, error_code, routes.name AS route,
               models.provider_name AS provider, models.name AS model, input_tokens, output_tokens,
               cost_inr::float, latency_ms, cache,
               EXISTS (SELECT FROM provider_attempts
                       WHERE provider_attempts.request_id = traces.request_id AND model_id <> traces.model_id) AS fallback
        FROM traces
        LEFT JOIN models ON models.id = traces.model_id
        LEFT JOIN routes ON routes.id = traces.route_id
        WHERE conversation_id = $1
        ORDER BY traces.created_at
        LIMIT 200
        """,
        conversation_id,
    )
    return [dict(row) for row in rows]
