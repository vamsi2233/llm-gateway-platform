"""Test cases for prompts."""

import json

import asyncpg


async def save_dataset(pool: asyncpg.Pool, name: str, cases: list[tuple[dict, str]]) -> None:
    """Each case has the values for the prompt's variables, and the one right decision."""
    async with pool.acquire() as connection, connection.transaction():
        dataset_id = await connection.fetchval("INSERT INTO datasets (name) VALUES ($1) RETURNING id", name)
        await connection.executemany(
            "INSERT INTO test_cases (dataset_id, variables, expected) VALUES ($1, $2, $3)",
            [(dataset_id, json.dumps(variables), expected) for variables, expected in cases],
        )


async def list_datasets(pool: asyncpg.Pool) -> list[dict]:
    rows = await pool.fetch(
        """
        SELECT name, count(test_cases.id) AS cases
        FROM datasets LEFT JOIN test_cases ON dataset_id = datasets.id
        GROUP BY datasets.id ORDER BY name
        """
    )
    return [dict(row) for row in rows]
