"""Starts eval runs and compares their results. The eval runner does the work in between."""

import asyncpg


async def start_run(pool: asyncpg.Pool, dataset: str, prompt: str, versions: list[int]) -> int | None:
    """Queue a run of these prompt versions on every model. Returns its ID, or None if a name or version is wrong."""
    return await pool.fetchval(
        """
        INSERT INTO eval_runs (dataset_id, prompt_version_ids, model_ids)
        SELECT datasets.id, chosen.ids, (SELECT array_agg(id) FROM models WHERE enabled)
        FROM datasets, (
            SELECT array_agg(prompt_versions.id) AS ids
            FROM prompt_versions JOIN prompts ON prompts.id = prompt_id
            WHERE prompts.name = $2 AND version = ANY($3)
        ) AS chosen
        WHERE datasets.name = $1 AND cardinality(chosen.ids) = $4
        RETURNING id
        """,
        dataset,
        prompt,
        versions,
        len(set(versions)),
    )


async def find_status(pool: asyncpg.Pool, run_id: int) -> str | None:
    return await pool.fetchval("SELECT status FROM eval_runs WHERE id = $1", run_id)


async def compare(pool: asyncpg.Pool, run_id: int) -> list[dict]:
    """One row for each pair of prompt version and model.

    Time and cost come from the traces, so they are the same numbers that the dashboard and the budgets use.
    A failed call says nothing about the prompt, so it is counted apart and does not lower the accuracy.
    """
    rows = await pool.fetch(
        """
        SELECT prompts.name AS prompt, version, provider_name AS provider, models.name AS model,
               count(*) FILTER (WHERE error IS NULL) AS answers,
               count(*) FILTER (WHERE correct) AS correct,
               count(*) FILTER (WHERE error IS NOT NULL) AS failed,
               (avg(correct::int) FILTER (WHERE error IS NULL))::float AS accuracy,
               percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE error IS NULL) AS p50_ms,
               percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE error IS NULL) AS p95_ms,
               COALESCE(sum(cost_inr), 0)::float AS cost_inr
        FROM eval_results
        JOIN prompt_versions ON prompt_versions.id = eval_results.prompt_version_id
        JOIN prompts ON prompts.id = prompt_versions.prompt_id
        JOIN models ON models.id = eval_results.model_id
        LEFT JOIN traces ON traces.request_id = eval_results.request_id
        WHERE run_id = $1
        GROUP BY prompts.name, version, provider_name, models.name
        ORDER BY version, provider_name, models.name
        """,
        run_id,
    )
    return [dict(row) for row in rows]
