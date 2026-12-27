"""Finds the team that an API key belongs to, with all its settings."""

from dataclasses import dataclass
from decimal import Decimal

import asyncpg

from gateway.routing.ab_test import AbTest
from gateway.settings.memory_copy import MemoryCopy


@dataclass(frozen=True)
class Route:
    """A name that clients can use instead of a model name. Its policy decides which model goes first."""

    id: int
    name: str
    policy: str  # 'cheapest', 'fastest' or 'best'
    is_default: bool
    model_ids: frozenset[int]  # the models this route may use; empty means all of them

    def allows(self, model_id: int) -> bool:
        return not self.model_ids or model_id in self.model_ids


@dataclass(frozen=True)
class Team:
    id: int
    name: str
    api_key_id: int
    rpm: int  # requests per minute for this key
    routes: tuple[Route, ...]
    monthly_tokens: int | None = None  # None means no limit
    monthly_inr: Decimal | None = None
    blocked_topics: tuple[str, ...] = ()
    cache_enabled: bool = True
    cache_threshold: Decimal = Decimal("0.95")
    cache_ttl_seconds: int = 86400
    cache_check: bool = False  # a small model must also agree to a similar match
    ab_test: AbTest | None = None  # the one that runs now

    def find_route(self, name: str) -> Route:
        """The route with this name. For any other name, the team's default route."""
        by_name = {route.name: route for route in self.routes}
        return by_name.get(name) or next(route for route in self.routes if route.is_default)


class TeamSettings:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool
        self.copy = MemoryCopy()

    async def find_by_key_hash(self, key_hash: str) -> Team | None:
        return await self.copy.get(key_hash, lambda: self._load(key_hash))

    async def _load(self, key_hash: str) -> Team | None:
        team = await self._pool.fetchrow(
            """
            SELECT teams.id, teams.name, api_keys.id AS api_key_id, api_keys.rpm,
                   budgets.monthly_tokens, budgets.monthly_inr, guardrail_policies.blocked_topics,
                   teams.cache_enabled, teams.cache_threshold, teams.cache_ttl_seconds, teams.cache_check
            FROM api_keys
            JOIN teams ON teams.id = api_keys.team_id
            LEFT JOIN budgets ON budgets.team_id = teams.id
            LEFT JOIN guardrail_policies ON guardrail_policies.team_id = teams.id
            WHERE api_keys.key_hash = $1 AND api_keys.revoked_at IS NULL
            """,
            key_hash,
        )
        if team is None:
            return None
        routes = await self._pool.fetch(
            """
            SELECT id, name, policy, is_default,
                   ARRAY(SELECT model_id FROM route_models WHERE route_id = routes.id) AS model_ids
            FROM routes WHERE team_id = $1 AND removed_at IS NULL
            """,
            team["id"],
        )
        ab_test = await self._pool.fetchrow(
            "SELECT id, model_a, model_b, percent_b FROM ab_tests WHERE team_id = $1 AND ended_at IS NULL", team["id"]
        )
        return Team(
            **{**team, "blocked_topics": tuple(team["blocked_topics"] or ())},
            routes=tuple(Route(**{**row, "model_ids": frozenset(row["model_ids"])}) for row in routes),
            ab_test=AbTest(**ab_test) if ab_test else None,
        )
