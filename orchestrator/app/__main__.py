import asyncio
import logging

import uvicorn

from app.api import create_app
from app.config import load_settings
from app.runtime import use_compatible_event_loop


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = load_settings()
    use_compatible_event_loop()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="0.0.0.0",
            port=settings.orchestrator_port,
            log_config=None,
        )
    )
    # server.serve() dentro do asyncio.run respeita a política de event loop acima.
    asyncio.run(server.serve())
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
