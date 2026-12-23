import asyncio
import json
import logging
from typing import Any

import aio_pika

from shared.contracts import ApiErrorResponse

logger = logging.getLogger(__name__)


class RpcTimeoutError(RuntimeError):
    pass


def is_step_rpc_reply(value: object) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("ok"), bool):
        return False
    if not isinstance(value.get("reply_metadata"), dict):
        return False
    if value["ok"]:
        return isinstance(value.get("output_json"), dict)
    if "output_json" not in value or not (
        value["output_json"] is None or isinstance(value["output_json"], dict)
    ):
        return False
    return is_api_error_response(value.get("error_json"))


def is_api_error_response(value: object) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("errors"), list):
        return False
    if not all(
        isinstance(item, dict) and "field" in item and "trace_id" in item
        for item in value["errors"]
    ):
        return False
    try:
        ApiErrorResponse.model_validate(value)
    except ValueError:
        return False
    return True


def normalize_reply_metadata(value: dict[str, Any]) -> dict[str, Any]:
    def text(key: str) -> str | None:
        item = value.get(key)
        return item if isinstance(item, str) else None

    def number(key: str) -> float:
        item = value.get(key)
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return 0
        return item if 0 <= item < float("inf") else 0

    def integer(key: str) -> int:
        item = number(key)
        return int(item) if float(item).is_integer() else 0

    return {
        "agent_name": text("agent_name"),
        "provider": text("provider"),
        "model": text("model"),
        "prompt_version": text("prompt_version"),
        "tokens_in": integer("tokens_in"),
        "tokens_out": integer("tokens_out"),
        "latency_ms": integer("latency_ms"),
        "cost_usd": number("cost_usd"),
        "repair_attempts": integer("repair_attempts"),
        "trace_id": text("trace_id"),
    }


class RabbitRpcClient:
    def __init__(self, amqp_url: str) -> None:
        self._amqp_url = amqp_url
        self._connection: aio_pika.abc.AbstractRobustConnection | None = None
        self._channel: aio_pika.abc.AbstractChannel | None = None
        self._reply_queue: aio_pika.abc.AbstractQueue | None = None
        self._pending: dict[str, asyncio.Future[Any]] = {}

    async def start(self) -> None:
        self._connection = await aio_pika.connect_robust(self._amqp_url)
        self._channel = await self._connection.channel()
        self._reply_queue = await self._channel.declare_queue(
            exclusive=True, auto_delete=True
        )
        await self._reply_queue.consume(self._handle_reply, no_ack=True)

    async def close(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(RuntimeError("Rabbit RPC client is shutting down."))
        self._pending.clear()
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    async def send_rpc(
        self,
        queue: str,
        payload: dict[str, Any],
        *,
        correlation_id: str,
        timeout_ms: int,
    ) -> Any:
        if self._channel is None or self._reply_queue is None:
            raise RuntimeError("Rabbit RPC client is not initialized.")

        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[correlation_id] = future
        try:
            await self._channel.default_exchange.publish(
                aio_pika.Message(
                    body=json.dumps(payload).encode("utf-8"),
                    content_type="application/json",
                    correlation_id=correlation_id,
                    reply_to=self._reply_queue.name,
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=queue,
            )
            return await asyncio.wait_for(future, timeout_ms / 1000)
        except TimeoutError as error:
            raise RpcTimeoutError(f"RPC timeout after {timeout_ms}ms.") from error
        finally:
            self._pending.pop(correlation_id, None)

    async def _handle_reply(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        correlation_id = message.correlation_id
        if not correlation_id:
            logger.warning("Discarding RabbitMQ RPC reply without correlation id.")
            return

        future = self._pending.pop(correlation_id, None)
        if future is None or future.done():
            logger.warning(
                "Discarding late or unknown RabbitMQ RPC reply for %s.", correlation_id
            )
            return

        try:
            future.set_result(json.loads(message.body.decode("utf-8")))
        except ValueError as error:
            future.set_exception(error)


class RabbitDlqPublisher:
    def __init__(self, amqp_url: str, queue_name: str) -> None:
        self._amqp_url = amqp_url
        self._queue_name = queue_name
        self._connection: aio_pika.abc.AbstractRobustConnection | None = None
        self._channel: aio_pika.abc.AbstractChannel | None = None

    async def start(self) -> None:
        self._connection = await aio_pika.connect_robust(self._amqp_url)
        self._channel = await self._connection.channel()
        await self._channel.declare_queue(self._queue_name, durable=True)

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    async def publish_terminal_failure(self, payload: dict[str, Any]) -> None:
        if self._channel is None:
            raise RuntimeError("Rabbit DLQ publisher is not initialized.")
        await self._channel.default_exchange.publish(
            aio_pika.Message(
                body=json.dumps(payload).encode("utf-8"),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ),
            routing_key=self._queue_name,
        )
