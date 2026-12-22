"""Steps 1 and 4: requests per minute for each key, and budgets for each team."""

import logging
from datetime import datetime, timedelta, timezone

import asyncpg

from gateway.errors import GatewayError
from gateway.limits.base import Amount, Budget, HoldResult, LimitStore
from gateway.limits.memory_store import MemoryLimitStore
from gateway.redis_backup import WithBackup
from gateway.settings.team_settings import Team
from shared.db import DATABASE_IS_DOWN

log = logging.getLogger("gateway")

INDIA = timezone(timedelta(hours=5, minutes=30))
NOTHING = Amount(0, 0)


class Limiter:
    def __init__(self, shared: LimitStore, pool: asyncpg.Pool, platform_daily_inr: float | None = None):
        self._store = WithBackup(shared, MemoryLimitStore())
        self._pool = pool
        # One daily limit for all teams together, because the live site is public. None means no limit.
        self._platform_budget = None if platform_daily_inr is None else Budget(micro_inr=to_micro(platform_daily_inr))

    async def check_rate(self, team: Team) -> None:
        wait = await self._store.run(lambda store: store.take_request(str(team.api_key_id), team.rpm))
        if wait > 0:
            message = f"this key may make {team.rpm} requests per minute; try again in {wait:.0f} seconds"
            raise GatewayError(429, "rate_limit_exceeded", message, "rate_limit_error", retry_after=wait)

    async def hold_budget(self, team: Team, request_id: str, estimate: Amount) -> None:
        """Reserve the estimated cost, or refuse the call if a budget is used up."""
        month, next_month = _this_month()
        budget = Budget(team.monthly_tokens, None if team.monthly_inr is None else to_micro(team.monthly_inr))
        result = await self._hold(_team_scope(team), request_id, estimate, budget, month, team.id)
        if result is not HoldResult.OK:
            is_tokens = result is HoldResult.NO_TOKENS
            raise GatewayError(
                429,
                "token_budget_exceeded" if is_tokens else "cost_budget_exceeded",
                f"the team's monthly {'token' if is_tokens else '₹'} budget is used up; "
                f"it resets on {next_month:%d %B %Y}",
                "insufficient_quota",
                _seconds_until(next_month),
            )
        if self._platform_budget is None:
            return
        day, next_day = _today()
        result = await self._hold(_platform_scope(), request_id, estimate, self._platform_budget, day, None)
        if result is not HoldResult.OK:
            await self._settle(_team_scope(team), request_id, NOTHING, month, team.id)  # give the estimate back
            message = "the platform's daily budget is used up; it resets at midnight, India time"
            raise GatewayError(429, "platform_budget_exceeded", message, "insufficient_quota", _seconds_until(next_day))

    async def settle(self, team: Team, request_id: str, cost: Amount) -> None:
        """Replace the estimate with the real cost."""
        await self._settle(_team_scope(team), request_id, cost, _this_month()[0], team.id)
        await self.add_platform_cost(request_id, cost)

    async def add_platform_cost(self, request_id: str, cost: Amount) -> None:
        """Count something that the platform pays for."""
        if self._platform_budget is not None:
            await self._settle(_platform_scope(), request_id, cost, _today()[0], None)

    async def _hold(self, scope, request_id, estimate, budget, since, team_id) -> HoldResult:
        async def hold(store: LimitStore) -> HoldResult:
            result = await store.hold(scope, request_id, estimate, budget)
            if result is HoldResult.UNKNOWN:
                await store.start(scope, await self._used_since(since, team_id))
                result = await store.hold(scope, request_id, estimate, budget)
            return result

        return await self._store.run(hold)

    async def _settle(self, scope, request_id, real, since, team_id) -> None:
        async def settle(store: LimitStore) -> None:
            if not await store.settle(scope, request_id, real):
                await store.start(scope, await self._used_since(since, team_id))
                await store.settle(scope, request_id, real)

        await self._store.run(settle)

    async def _used_since(self, since: datetime, team_id: int | None) -> Amount:
        """Add up the traces. Needed for a new month, and when Redis has lost its data."""
        try:
            row = await self._pool.fetchrow(
                """
                SELECT coalesce(sum(input_tokens + output_tokens), 0)::BIGINT AS tokens,
                       coalesce(sum(cost_inr), 0) AS cost_inr, coalesce(sum(check_inr), 0) AS check_inr
                FROM traces WHERE created_at >= $1 AND ($2::BIGINT IS NULL OR team_id = $2)
                """,
                since,
                team_id,
            )
        except DATABASE_IS_DOWN:
            log.warning("could not load past usage, starting from zero")
            return NOTHING
        return Amount(row["tokens"], to_micro(row["cost_inr"] + (0 if team_id else row["check_inr"])))


def to_micro(inr) -> int:
    return round(inr * 1_000_000)


def _team_scope(team: Team) -> str:
    return f"team:{team.id}:{_this_month()[0]:%Y-%m}"


def _platform_scope() -> str:
    return f"platform:{_today()[0]:%Y-%m-%d}"


def _this_month() -> tuple[datetime, datetime]:
    """The start of this month and of the next one, in India time."""
    start = _today()[0].replace(day=1)
    return start, (start + timedelta(days=32)).replace(day=1)


def _today() -> tuple[datetime, datetime]:
    start = datetime.now(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _seconds_until(moment: datetime) -> float:
    return (moment - datetime.now(INDIA)).total_seconds()
