"""Uso: python -m app.database.cli migrate|seed|verify|bootstrap"""

import asyncio
import sys

from app.config import load_settings
from app.database.migrate import run_migrations
from app.database.seed import run_seed
from app.database.verify import run_verification
from app.runtime import use_compatible_event_loop

COMMANDS = {
    "migrate": ("migrate",),
    "seed": ("seed",),
    "verify": ("verify",),
    "bootstrap": ("migrate", "seed", "verify"),
}


async def run(command: str) -> None:
    settings = load_settings()
    for step in COMMANDS[command]:
        if step == "migrate":
            await run_migrations(settings.database_url, settings.embedding_dim)
        elif step == "seed":
            await run_seed(settings)
        else:
            await run_verification(settings)
    print(f"Database {command} completed successfully.")


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(f"uso: python -m app.database.cli {'|'.join(COMMANDS)}")
    use_compatible_event_loop()
    asyncio.run(run(sys.argv[1]))


if __name__ == "__main__":
    main()
