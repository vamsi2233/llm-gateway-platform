"""Create a team and print its API key: python -m scripts.create_team <name>"""

import asyncio
import sys

from control_api.teams import create_team
from shared.config import load_config
from shared.db import connect


async def main(name: str) -> None:
    pool = await connect(load_config().database_url)
    print(await create_team(pool, name))
    await pool.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m scripts.create_team <name>")
    asyncio.run(main(sys.argv[1]))
