"""Compare two versions of a prompt on every model, and wait for the result:

python -m scripts.evals
python -m scripts.evals --prompt refund-decision --dataset refund-decisions --versions 1 2
"""

import argparse
import asyncio

import asyncpg

from control_api.evals.runs import compare, find_status, start_run
from scripts.seed_evals import DATASET, PROMPT
from shared.config import load_config
from shared.db import connect


async def print_comparison(pool: asyncpg.Pool, run_id: int) -> None:
    print(
        f"{'prompt':<20}{'model':<42}{'accuracy':>9}{'correct':>9}{'failed':>8}{'p50 ms':>8}{'p95 ms':>8}{'cost':>11}"
    )
    for row in await compare(pool, run_id):
        accuracy = "-" if row["accuracy"] is None else f"{row['accuracy']:.0%}"
        print(
            f"{row['prompt'] + ' v' + str(row['version']):<20}{row['model']:<42}{accuracy:>9}"
            f"{str(row['correct']) + '/' + str(row['answers']):>9}{row['failed']:>8}"
            f"{row['p50_ms'] or '-':>8}{row['p95_ms'] or '-':>8}{'₹' + format(row['cost_inr'], '.4f'):>11}"
        )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=DATASET)
    parser.add_argument("--prompt", default=PROMPT)
    parser.add_argument("--versions", type=int, nargs="+", default=[1, 2])
    args = parser.parse_args()

    pool = await connect(load_config().database_url)
    run_id = await start_run(pool, args.dataset, args.prompt, args.versions)
    if run_id is None:
        raise SystemExit("these test cases do not fit this prompt, or a name or version is wrong")
    print(f"run {run_id} started, please wait a few minutes")
    while (status := await find_status(pool, run_id)) in ("queued", "running"):
        await asyncio.sleep(2)
    await asyncio.sleep(3)  # the last traces are still on their way
    print(f"run {run_id} is {status}\n")
    await print_comparison(pool, run_id)
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
