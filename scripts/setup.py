"""Prepares the database at every start: python -m scripts.setup

Safe to run again: providers, prices and keys follow the settings, and everything else is only created once.
"""

import asyncio
import os

from scripts import seed_evals, seed_refund_agent
from scripts.sync_providers import sync_providers
from shared.config import load_config
from shared.db import connect
from shared.redis import connect_redis


async def main() -> None:
    config = load_config()
    pool, redis = await connect(config.database_url), connect_redis(config.redis_url)
    # New since the first deployment. A database that is older than the column gets it here.
    await pool.execute("ALTER TABLE providers ADD COLUMN IF NOT EXISTS backup_only BOOLEAN NOT NULL DEFAULT FALSE")
    await sync_providers(pool, os.environ["PROVIDERS_FILE"])
    await seed_refund_agent.seed(pool, redis, config.refund_agent_key)
    await seed_evals.seed(pool, redis, config.eval_runner_key)
    await redis.aclose()
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
