"""Sobe um worker fora do Docker: python run_agent.py content|review."""

import asyncio
import importlib
import sys

AGENTS = ("content", "review")


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in AGENTS:
        sys.exit(f"uso: run_agent.py {'|'.join(AGENTS)}")

    if sys.platform == "win32":
        # O psycopg assincrono nao roda no ProactorEventLoop, o padrao do Windows.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    importlib.import_module(f"{sys.argv[1]}_agent.main").main()


if __name__ == "__main__":
    main()
