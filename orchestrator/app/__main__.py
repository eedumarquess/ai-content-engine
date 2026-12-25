import asyncio
import logging

import uvicorn

from app.api import create_app
from app.config import load_settings
from app.runtime import use_compatible_event_loop


def is_worth_logging(record: logging.LogRecord) -> bool:
    """A tela consulta a API a cada poucos segundos; só as leituras com erro interessam."""
    if not isinstance(record.args, tuple) or len(record.args) != 5:
        return True
    _, method, _, _, status = record.args
    return method != "GET" or int(status) >= 400  # type: ignore[arg-type]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("uvicorn.access").addFilter(is_worth_logging)
    # Uma linha por consulta ao Ollama, inclusive as do health.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = load_settings()
    use_compatible_event_loop()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host=settings.orchestrator_host,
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
