"""Executa os passos do pipeline chamando os handlers no próprio processo."""

import asyncio
from typing import Any

from pydantic import ValidationError

from shared.contracts import ApiError, ApiErrorResponse
from shared.execution import StepHandler, WorkerExecutionResult
from shared.schemas import StepRpcRequest, WorkerReplyMetadata


class StepTimeoutError(RuntimeError):
    pass


class LocalStepRunner:
    def __init__(self, handlers: dict[str, StepHandler]) -> None:
        self._handlers = handlers
        # Um passo por agente de cada vez, para não enfileirar chamadas no Ollama.
        self._locks = {name: asyncio.Lock() for name in handlers}

    async def run_step(
        self,
        agent: str,
        payload: dict[str, Any],
        *,
        correlation_id: str,
        timeout_ms: int,
    ) -> dict[str, Any]:
        handler = self._handlers.get(agent)
        if handler is None:
            raise RuntimeError(f"Unknown agent: {agent}.")

        # O prazo conta a partir do início do passo, não da espera pela vez.
        async with self._locks[agent]:
            try:
                result = await asyncio.wait_for(
                    _handle(handler, payload, correlation_id), timeout_ms / 1000
                )
            except TimeoutError as error:
                raise StepTimeoutError(f"Step timeout after {timeout_ms}ms.") from error
        return result.to_wire_payload()


async def _handle(
    handler: StepHandler, payload: dict[str, Any], correlation_id: str
) -> WorkerExecutionResult:
    """Todo erro vira uma resposta de falha, para o pipeline registrar e tentar de novo."""
    try:
        request = StepRpcRequest.model_validate(payload)
    except ValidationError:
        return _failure(
            "validation_error",
            "Invalid worker request payload.",
            WorkerReplyMetadata(agent_name=handler.agent_name, trace_id=correlation_id),
        )

    try:
        return await handler.handle(request)
    except Exception as error:
        return _failure(
            "internal_error",
            str(error) or "Worker execution failed.",
            WorkerReplyMetadata(
                agent_name=handler.agent_name,
                model=request.config.model,
                prompt_version=request.prompt_version,
                trace_id=correlation_id,
            ),
        )


def _failure(
    code: str, message: str, metadata: WorkerReplyMetadata
) -> WorkerExecutionResult:
    return WorkerExecutionResult.failure(
        error_json=ApiErrorResponse(
            errors=[
                ApiError(code=code, message=message, field=None, trace_id=metadata.trace_id)
            ]
        ),
        reply_metadata=metadata,
    )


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
