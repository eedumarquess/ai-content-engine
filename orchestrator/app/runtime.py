import asyncio
import sys


def use_compatible_event_loop() -> None:
    if sys.platform == "win32":
        # O psycopg assíncrono não roda no ProactorEventLoop, o padrão do Windows.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
