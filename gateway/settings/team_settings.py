"""Finds the team that an API key belongs to."""

from dataclasses import dataclass

import asyncpg


@dataclass(frozen=True)
class Team:
    id: int
    name: str
    api_key_id: int


class TeamSettings:
    # Part 3 adds a copy in memory, so most requests need no database read.

    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def find_by_key_hash(self, key_hash: str) -> Team | None:
        row = await self._pool.fetchrow(
            """
            SELECT teams.id, teams.name, api_keys.id AS api_key_id
            FROM api_keys
            JOIN teams ON teams.id = api_keys.team_id
            WHERE api_keys.key_hash = $1 AND api_keys.revoked_at IS NULL
            """,
            key_hash,
        )
        return Team(**row) if row else None
