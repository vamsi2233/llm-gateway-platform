"""Compares the real calls with their copies. Time and cost come from the traces, like everywhere else."""

import json

import asyncpg

from shared.answers import to_text

BOTH_CALLS = """
    FROM shadow_results
    JOIN traces AS real ON real.request_id = shadow_results.request_id
    JOIN teams ON teams.id = real.team_id
    JOIN models AS current ON current.id = real.model_id
    JOIN models AS candidate ON candidate.id = shadow_results.model_id
    LEFT JOIN traces AS copy ON copy.request_id = shadow_request_id
"""


async def compare_models(pool: asyncpg.Pool) -> list[dict]:
    """One row for each team, current model and candidate.

    Time and cost count only the calls that both models answered, so that both sides are about the same questions.
    """
    rows = await pool.fetch(
        f"""
        SELECT teams.name AS team, current.name AS current, candidate.name AS candidate,
               count(*) AS copies,
               count(error) AS failed,
               count(same_meaning) AS judged,
               (avg(same_meaning::int))::float AS same_rate,
               percentile_disc(0.5) WITHIN GROUP (ORDER BY real.latency_ms) FILTER (WHERE error IS NULL)
                   AS current_p50_ms,
               percentile_disc(0.5) WITHIN GROUP (ORDER BY copy.latency_ms) FILTER (WHERE error IS NULL)
                   AS candidate_p50_ms,
               percentile_disc(0.95) WITHIN GROUP (ORDER BY real.latency_ms) FILTER (WHERE error IS NULL)
                   AS current_p95_ms,
               percentile_disc(0.95) WITHIN GROUP (ORDER BY copy.latency_ms) FILTER (WHERE error IS NULL)
                   AS candidate_p95_ms,
               COALESCE(sum(real.cost_inr) FILTER (WHERE error IS NULL), 0)::float AS current_cost_inr,
               COALESCE(sum(copy.cost_inr) FILTER (WHERE error IS NULL), 0)::float AS candidate_cost_inr
        {BOTH_CALLS}
        GROUP BY teams.name, current.name, candidate.name
        ORDER BY max(shadow_results.created_at) DESC LIMIT 50
        """
    )
    return [dict(row) for row in rows]


async def list_pairs(pool: asyncpg.Pool) -> list[dict]:
    """The latest answers next to each other, so that a person can check the judge."""
    rows = await pool.fetch(
        f"""
        SELECT shadow_results.created_at, teams.name AS team, current.name AS current, candidate.name AS candidate,
               same_meaning, error, real.request, real.response AS real_response, copy.response AS copy_response
        {BOTH_CALLS}
        ORDER BY shadow_results.created_at DESC LIMIT 20
        """
    )
    return [
        {
            **{name: row[name] for name in ("created_at", "team", "current", "candidate", "same_meaning", "error")},
            "question": _last_message(json.loads(row["request"] or "null")),
            "current_answer": to_text(json.loads(row["real_response"] or "null")),
            "candidate_answer": to_text(json.loads(row["copy_response"] or "null")),
        }
        for row in rows
    ]


def _last_message(request: dict | None) -> str:
    content = ((request or {}).get("messages") or [{}])[-1].get("content") or ""
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
