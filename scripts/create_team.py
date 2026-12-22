"""Create a team and print its API key. For example:

python -m scripts.create_team demo --rpm 5 --budget-inr 0.01 --block politics
"""

import argparse
import asyncio
from decimal import Decimal

from control_api.teams import create_team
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
    args = parser.parse_args()

    pool = await connect(load_config().database_url)
    print(await create_team(pool, args.name, args.rpm, args.policy, args.budget_inr, args.budget_tokens, args.block))
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
