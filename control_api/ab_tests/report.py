"""Compares group A and group B of each test. Every number comes from the traces of real requests."""

import asyncpg


async def compare_groups(pool: asyncpg.Pool) -> list[dict]:
    """The latest tests, each with one row for A and one for B.

    Left out are cached answers and chaos tests, because they say nothing about the model, and requests that were
    refused before a model was called. If the group's own model failed, another one answered. That is counted as a
    fallback, and its time and cost are left out, because they belong to the other model.
    """
    rows = await pool.fetch(
        """
        SELECT ab_tests.id, teams.name AS team, percent_b, started_at, ended_at,
               side.ab_group, models.name AS model, numbers.*
        FROM (SELECT * FROM ab_tests ORDER BY id DESC LIMIT 20) AS ab_tests
        JOIN teams ON teams.id = ab_tests.team_id
        CROSS JOIN LATERAL (VALUES ('A', model_a), ('B', model_b)) AS side (ab_group, model_id)
        JOIN models ON models.id = side.model_id
        CROSS JOIN LATERAL (
            SELECT count(*) AS requests,
                   count(*) FILTER (WHERE status_code >= 500 OR status_code = 422) AS failed,
                   count(*) FILTER (WHERE status_code = 200 AND NOT own) AS fallbacks,
                   percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status_code = 200 AND own)
                       AS p50_ms,
                   percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status_code = 200 AND own)
                       AS p95_ms,
                   (avg(cost_inr) FILTER (WHERE status_code = 200 AND own))::float AS cost_inr
            FROM (
                SELECT status_code, latency_ms, cost_inr, traces.model_id = side.model_id AS own
                FROM traces
                WHERE ab_test_id = ab_tests.id AND traces.ab_group = side.ab_group
                  AND traces.model_id IS NOT NULL AND cache <> 'hit' AND NOT chaos
            ) AS calls
        ) AS numbers
        ORDER BY ab_tests.id DESC, side.ab_group
        """
    )
    return [dict(row) for row in rows]
