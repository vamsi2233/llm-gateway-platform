"""Connection to Redis, and the message that tells every gateway copy to reload its settings."""

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

SETTINGS_CHANGED = "settings-changed"  # the name of the channel


def connect_redis(url: str, timeout_seconds: float | None = 0.25) -> Redis:
    """The connection opens on first use, so the gateway can start while Redis is down.

    Short timeouts and no retries: when Redis has a problem, we want to know at once and use our backup.
    A program that waits for messages passes None, because waiting is its job.
    """
    return Redis.from_url(
        url,
        decode_responses=True,
        max_connections=1000,  # many requests can need Redis at the same moment
        socket_connect_timeout=0.25,
        socket_timeout=timeout_seconds,
        retry=Retry(NoBackoff(), 0),
    )


async def announce_settings_change(redis: Redis) -> None:
    """Call this after saving any setting. The message has no content: gateways reload everything they need."""
    await redis.publish(SETTINGS_CHANGED, "")
