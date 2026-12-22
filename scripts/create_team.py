"""Create a team and print its API key: python -m scripts.create_team <name> [cheapest|fastest|best]"""

import asyncio
import sys

from control_api.teams import create_team
from shared.config import load_config
from shared.db import connect


async def main(name: str, policy: str = "cheapest") -> None:
    pool = await connect(load_config().database_url)
    print(await create_team(pool, name, policy=policy))
    await pool.close()


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["cheapest"], ["fastest"], ["best"]):
        sys.exit("usage: python -m scripts.create_team <name> [cheapest|fastest|best]")
    asyncio.run(main(*sys.argv[1:]))
