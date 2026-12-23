import logging
from typing import Any

import aio_pika
import httpx
from psycopg import AsyncConnection

from app.config import Settings

logger = logging.getLogger(__name__)


class HealthService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def ensure_queues(self) -> None:
        connection = await aio_pika.connect(self._settings.amqp_url)
        async with connection:
            channel = await connection.channel()
            for queue_name in self._settings.queue_names:
                await channel.declare_queue(queue_name, durable=True)

    def liveness(self) -> dict[str, str]:
        return {"status": "ok", "service": "orchestrator"}

    async def readiness(self) -> dict[str, Any]:
        models = self._settings.required_models
        queues = self._settings.queue_names
        dependencies: dict[str, Any] = {
            "postgres": "error",
            "rabbitmq": "error",
            "ollama": "error",
            "models": dict.fromkeys(models, False),
            "queues": dict.fromkeys(queues, False),
        }
        payload: dict[str, Any] = {"status": "ok", "dependencies": dependencies}

        try:
            await self._check_postgres()
            dependencies["postgres"] = "ok"

            await self._check_queues()
            dependencies["rabbitmq"] = "ok"
            dependencies["queues"] = dict.fromkeys(queues, True)

            available = await self._fetch_model_names()
            dependencies["ollama"] = "ok"
            dependencies["models"] = {
                model: is_model_available(model, available) for model in models
            }
            if not all(dependencies["models"].values()):
                payload["status"] = "error"
                payload["error"] = "One or more Ollama models are missing."
        except Exception as error:
            payload["status"] = "error"
            payload["error"] = str(error) or "Unknown readiness failure."
            logger.error(payload["error"])

        return payload

    async def _check_postgres(self) -> None:
        connection = await AsyncConnection.connect(
            self._settings.database_url, connect_timeout=5
        )
        async with connection:
            await connection.execute("SELECT 1")

    async def _check_queues(self) -> None:
        connection = await aio_pika.connect(self._settings.amqp_url)
        async with connection:
            channel = await connection.channel()
            for queue_name in self._settings.queue_names:
                await channel.declare_queue(queue_name, passive=True)

    async def _fetch_model_names(self) -> set[str]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{self._settings.ollama_base_url}/api/tags")
        if not response.is_success:
            raise RuntimeError(f"Ollama API returned {response.status_code}.")
        return {
            name
            for item in response.json().get("models", [])
            if (name := item.get("name") or item.get("model"))
        }


def is_model_available(model: str, available: set[str]) -> bool:
    aliases = {model}
    if ":" not in model:
        aliases.add(f"{model}:latest")
    if model.endswith(":latest"):
        aliases.add(model.removesuffix(":latest"))
    return bool(aliases & available)
