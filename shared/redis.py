"""Connection to Redis."""

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff


def connect_redis(url: str) -> Redis:
    """The connection opens on first use, so the gateway can start while Redis is down.

    Short timeouts and no retries: when Redis has a problem, we want to know at once and use our backup.
    """
    return Redis.from_url(
        url,
        decode_responses=True,
        max_connections=1000,  # many requests can need Redis at the same moment
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
    )
