"""Create a team and print its API key. For example:

python -m scripts.create_team demo --rpm 5 --budget-inr 0.01 --block politics
"""

import argparse
import asyncio
from decimal import Decimal

from control_api.teams.create import CacheSettings, create_team
from shared.config import load_config
from shared.db import connect


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--policy", choices=["cheapest", "fastest", "best"], default="cheapest")
    parser.add_argument("--rpm", type=int, default=60, help="requests per minute")
    parser.add_argument("--budget-inr", type=Decimal, help="₹ for each month")
    parser.add_argument("--budget-tokens", type=int, help="tokens for each month")
    parser.add_argument("--block", action="append", metavar="TOPIC", help="a topic to refuse; can be repeated")
    parser.add_argument("--no-cache", action="store_true", help="never reuse an answer")
    parser.add_argument("--cache-threshold", type=Decimal, default=Decimal("0.95"), help="from 0 to 1")
    parser.add_argument("--cache-seconds", type=int, default=86400, help="how long an answer can be reused")
    parser.add_argument("--cache-check", action="store_true", help="a small model must agree to a similar match")
    args = parser.parse_args()

    pool = await connect(load_config().database_url)
    cache = CacheSettings(not args.no_cache, args.cache_threshold, args.cache_seconds, args.cache_check)
    print(
        await create_team(
            pool, args.name, args.rpm, args.policy, args.budget_inr, args.budget_tokens, args.block, cache
        )
    )
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
