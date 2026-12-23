"""Save a prompt, or put a version in production. For example:

python -m scripts.prompt save greeting "Write a one-line greeting for {{name}}"
python -m scripts.prompt promote greeting 1
"""

import argparse
import asyncio

from control_api.prompts.versions import promote, save_version
from shared.config import load_config
from shared.db import connect
from shared.redis import connect_redis


async def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("save")
    save.add_argument("name")
    save.add_argument("template")
    production = commands.add_parser("promote")
    production.add_argument("name")
    production.add_argument("version", type=int)
    args = parser.parse_args()

    config = load_config()
    pool, redis = await connect(config.database_url), connect_redis(config.redis_url)
    if args.command == "save":
        print(f"saved version {await save_version(pool, args.name, args.template)}")
    elif await promote(pool, redis, args.name, args.version):
        print(f"version {args.version} of '{args.name}' is in production")
    else:
        print("there is no such version")
    await redis.aclose()
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
