"""Waits for eval runs in the database and does them one by one. In between, it copies shadow traffic.

Start it with: python -m eval_runner.main
"""

import asyncio
import logging

import asyncpg
import httpx

from eval_runner.evaluator import Evaluator
from eval_runner.shadow import ShadowRunner
from shared.config import load_config
from shared.db import DATABASE_IS_DOWN, connect

log = logging.getLogger("eval_runner")

LOOK_EVERY_SECONDS = 2
AFTER_A_COPY_SECONDS = 10  # at most 6 copies per minute, so that real calls keep most of the free limits


async def take_next_run(pool: asyncpg.Pool) -> int | None:
    """There is only one runner. So a run that is already 'running' was cut off by a restart, and it continues."""
    return await pool.fetchval(
        """
        UPDATE eval_runs SET status = 'running'
        WHERE id = (SELECT id FROM eval_runs WHERE status IN ('queued', 'running') ORDER BY id LIMIT 1)
        RETURNING id
        """
    )


async def do_next_run(pool: asyncpg.Pool, evaluator: Evaluator) -> bool:
    """Returns False if there was nothing to do."""
    run_id = await take_next_run(pool)
    if run_id is None:
        return False
    log.info("run %s started", run_id)
    try:
        await evaluator.run(run_id)
        status = "done"
    except* DATABASE_IS_DOWN:
        raise
    except* Exception:
        log.exception("run %s failed", run_id)
        status = "failed"
    await pool.execute("UPDATE eval_runs SET status = $2, finished_at = now() WHERE id = $1", run_id, status)
    log.info("run %s is %s", run_id, status)
    return True


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = load_config()
    pool = await connect(config.database_url)
    async with httpx.AsyncClient(timeout=90) as client:
        evaluator = Evaluator(pool, client, config.gateway_url, config.eval_runner_key)
        shadow = ShadowRunner(pool, client, config.gateway_url, config.eval_runner_key)
        log.info("eval runner started")
        while True:
            try:
                if not await do_next_run(pool, evaluator):
                    copied = await shadow.copy_next()
                    await asyncio.sleep(AFTER_A_COPY_SECONDS if copied else LOOK_EVERY_SECONDS)
            except* DATABASE_IS_DOWN:
                log.warning("the database is down, trying again")
                await asyncio.sleep(LOOK_EVERY_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
