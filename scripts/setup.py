"""Prepares the database at every start: python -m scripts.setup

Safe to run again: providers, prices and keys follow the settings, and everything else is only created once.
"""

import asyncio
import os
from pathlib import Path

from scripts import seed_evals, seed_refund_agent
from scripts.sync_providers import sync_providers
from shared.config import load_config
from shared.db import connect
from shared.redis import connect_redis

CHANGES_FILE = Path("db/changes.sql")


async def main() -> None:
    config = load_config()
    pool, redis = await connect(config.database_url), connect_redis(config.redis_url)
    await pool.execute(CHANGES_FILE.read_text())
    await sync_providers(pool, os.environ["PROVIDERS_FILE"])
    await seed_refund_agent.seed(pool, redis, config.refund_agent_key)
    await seed_evals.seed(pool, redis, config.eval_runner_key)
    await redis.aclose()
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
