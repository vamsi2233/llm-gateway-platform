"""Counters in Redis, shared by all gateway copies.

Each action is a small Lua script. Redis runs a script as one step, so two gateway copies
cannot both take the last request or the last rupee.
"""

from redis.asyncio import Redis

from gateway.limits.base import Amount, Budget, HoldResult, LimitStore

HOLD_SECONDS = 600  # a hold disappears after this, in case a gateway crashed before settling
KEEP_SECONDS = 40 * 24 * 3600  # counters stay a little longer than the longest month

# A sorted set with one entry for each request, ordered by time. Entries older than a minute are removed.
TAKE_REQUEST = """
local time = redis.call('TIME')
local now = time[1] * 1000 + math.floor(time[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 60000)
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[1]) then
    redis.call('ZADD', KEYS[1], now, time[1] .. '-' .. time[2])
    redis.call('PEXPIRE', KEYS[1], 60000)
    return 0
end
local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
return oldest[2] + 60000 - now
"""

# KEYS: used, holds.  ARGV: request id, tokens, money, token budget, money budget (-1 = none), hold seconds
HOLD = """
if redis.call('EXISTS', KEYS[1]) == 0 then return 'unknown' end
local now = tonumber(redis.call('TIME')[1])
local tokens = tonumber(redis.call('HGET', KEYS[1], 'tokens'))
local money = tonumber(redis.call('HGET', KEYS[1], 'money'))
local holds = redis.call('HGETALL', KEYS[2])
for i = 1, #holds, 2 do
    local ends, held_tokens, held_money = string.match(holds[i + 1], '(%d+):(%d+):(%d+)')
    if tonumber(ends) < now then
        redis.call('HDEL', KEYS[2], holds[i])
    else
        tokens = tokens + held_tokens
        money = money + held_money
    end
end
local token_budget, money_budget = tonumber(ARGV[4]), tonumber(ARGV[5])
if token_budget >= 0 and tokens >= token_budget then return 'tokens' end
if money_budget >= 0 and money >= money_budget then return 'money' end
redis.call('HSET', KEYS[2], ARGV[1], (now + ARGV[6]) .. ':' .. ARGV[2] .. ':' .. ARGV[3])
redis.call('EXPIRE', KEYS[2], ARGV[6])
return 'ok'
"""

# KEYS: used, holds.  ARGV: request id, tokens, money
SETTLE = """
redis.call('HDEL', KEYS[2], ARGV[1])
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
redis.call('HINCRBY', KEYS[1], 'tokens', ARGV[2])
redis.call('HINCRBY', KEYS[1], 'money', ARGV[3])
return 1
"""


class RedisLimitStore(LimitStore):
    def __init__(self, redis: Redis):
        self._redis = redis
        self._take_request = redis.register_script(TAKE_REQUEST)
        self._hold = redis.register_script(HOLD)
        self._settle = redis.register_script(SETTLE)

    async def take_request(self, key: str, limit: int) -> float:
        return await self._take_request(keys=[f"rpm:{key}"], args=[limit]) / 1000

    async def start(self, scope: str, used: Amount) -> None:
        async with self._redis.pipeline(transaction=True) as steps:
            steps.hsetnx(f"used:{scope}", "tokens", used.tokens)
            steps.hsetnx(f"used:{scope}", "money", used.micro_inr)
            steps.expire(f"used:{scope}", KEEP_SECONDS)
            await steps.execute()

    async def hold(self, scope: str, request_id: str, estimate: Amount, budget: Budget) -> HoldResult:
        limits = [-1 if limit is None else limit for limit in (budget.tokens, budget.micro_inr)]
        args = [request_id, estimate.tokens, estimate.micro_inr, *limits, HOLD_SECONDS]
        return HoldResult(await self._hold(keys=[f"used:{scope}", f"holds:{scope}"], args=args))

    async def settle(self, scope: str, request_id: str, real: Amount) -> bool:
        args = [request_id, real.tokens, real.micro_inr]
        return bool(await self._settle(keys=[f"used:{scope}", f"holds:{scope}"], args=args))
