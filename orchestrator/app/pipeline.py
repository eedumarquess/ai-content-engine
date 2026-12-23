import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection

from app import contracts
from app.errors import api_error, error_response
from app.presets import is_pipeline_preset_definition
from app.rabbit import RpcTimeoutError, is_step_rpc_reply, normalize_reply_metadata

logger = logging.getLogger(__name__)

# Cada geração em andamento segura uma conexão; o resto do pool fica para a API.
MAX_CONCURRENT_GENERATIONS = 8


@dataclass(slots=True)
class StepFailure:
    error_json: dict[str, Any]
    output_json: dict[str, Any] | None
    reply_metadata: dict[str, Any]


class PipelineExecutor:
    def __init__(self, *, model: str, repository: Any, rpc_client: Any, dlq: Any) -> None:
        self._model = model
        self._repository = repository
        self._rpc_client = rpc_client
        self._dlq = dlq

    async def execute(self, generation_id: str) -> None:
        async with self._repository.connect() as connection:
            if not await self._repository.try_acquire_generation_lock(
                connection, generation_id
            ):
                return
            try:
                await self._run(connection, generation_id)
            finally:
                await self._repository.release_generation_lock(connection, generation_id)

    async def _run(self, connection: AsyncConnection, generation_id: str) -> None:
        generation = await self._repository.find_generation_by_id(connection, generation_id)
        if not generation or generation["completed_at"] is not None:
            return

        if not is_pipeline_preset_definition(generation["pipeline"]):
            await self._fail(
                connection, generation["id"],
                "Stored pipeline definition is invalid.", "pipeline",
            )
            return

        await self._repository.mark_generation_running(connection, generation["id"])

        for definition in generation["pipeline"]["steps"]:
            record = _find_step(generation, definition["name"])
            if record is None:
                await self._fail(
                    connection, generation["id"],
                    f"Step {definition['name']} is missing from generation_steps.", "steps",
                )
                return

            if record["status"] == "completed":
                continue

            if not await self._execute_step(connection, generation, definition, record):
                return

            refreshed = await self._repository.find_generation_by_id(
                connection, generation["id"]
            )
            if not refreshed:
                return
            generation["steps"] = refreshed["steps"]

        last = _last_completed_step(generation)
        if last is None or not isinstance(last["output_json"], dict):
            await self._fail(
                connection, generation["id"],
                "Generation completed without a final step output.",
            )
            return

        document = contracts.ensure_generation_document(last["output_json"])
        await self._repository.complete_generation(connection, generation["id"], document)

    async def _execute_step(
        self,
        connection: AsyncConnection,
        generation: dict[str, Any],
        definition: dict[str, Any],
        record: dict[str, Any],
    ) -> bool:
        name = definition["name"]
        queue = definition["queue"]
        timeout_ms = definition["timeout_ms"]
        previous: StepFailure | None = None
        if record["status"] == "dlq":
            previous = StepFailure(
                error_json=_to_error_response(record["error_json"]),
                output_json=_dict_or(record["output_json"], None),
                reply_metadata=_dict_or(record["reply_metadata"], {}),
            )

        # max_retries é o total de tentativas, não o número de repetições.
        max_attempts = max(definition["max_retries"], 1)
        for attempt in range(max(record["attempt_count"] + 1, 1), max_attempts + 1):
            input_json = self._build_step_input(generation, name)
            await self._repository.mark_step_running(
                connection,
                generation_id=generation["id"],
                step_name=name,
                attempt_count=attempt,
                input_json=input_json,
            )
            correlation_id = f"{generation['id']}:{name}:attempt_{attempt}"
            tracking = {
                "correlation_id": correlation_id,
                "queue": queue,
                "timeout_ms": timeout_ms,
                "attempt_count": attempt,
            }

            try:
                reply = await self._rpc_client.send_rpc(
                    queue,
                    self._build_rpc_request(generation, name, input_json),
                    correlation_id=correlation_id,
                    timeout_ms=timeout_ms,
                )
                if not is_step_rpc_reply(reply):
                    raise RuntimeError("Worker reply does not match the RPC contract.")

                metadata = {**normalize_reply_metadata(reply["reply_metadata"]), **tracking}
                if reply["ok"]:
                    output_json = contracts.ensure_generation_document(reply["output_json"])
                    await self._repository.mark_step_completed(
                        connection,
                        generation_id=generation["id"],
                        step_name=name,
                        output_json=output_json,
                        reply_metadata=metadata,
                    )
                    return True

                previous = StepFailure(reply["error_json"], reply["output_json"], metadata)
            except Exception as error:
                code = "step_timeout" if isinstance(error, RpcTimeoutError) else "step_failed"
                previous = StepFailure(
                    error_response(api_error(code, str(error) or "Step execution failed.")),
                    None,
                    tracking,
                )

            await self._repository.mark_step_failed(
                connection,
                generation_id=generation["id"],
                step_name=name,
                output_json=previous.output_json,
                error_json=previous.error_json,
                reply_metadata=previous.reply_metadata,
            )

        if previous is None:
            previous = StepFailure(
                error_response(api_error("step_failed", "Unknown step failure.")),
                None,
                {
                    "correlation_id": (
                        f"{generation['id']}:{name}:attempt_{record['attempt_count']}"
                    ),
                    "queue": queue,
                    "timeout_ms": timeout_ms,
                    "attempt_count": record["attempt_count"],
                },
            )

        await self._repository.mark_step_dlq(
            connection,
            generation_id=generation["id"],
            step_name=name,
            output_json=previous.output_json,
            error_json=previous.error_json,
            reply_metadata=previous.reply_metadata,
        )
        attempts = previous.reply_metadata.get("attempt_count")
        await self._dlq.publish_terminal_failure(
            {
                "generation_id": generation["id"],
                "user_id": generation["user_id"],
                "pipeline_preset_id": generation["pipeline_preset_id"] or "",
                "step_name": name,
                "queue": queue,
                "attempt_count": attempts if isinstance(attempts, int) else 0,
                "correlation_id": str(previous.reply_metadata.get("correlation_id") or ""),
                "input_json": self._build_step_input(generation, name),
                "output_json": previous.output_json,
                "error_json": previous.error_json,
                "reply_metadata": previous.reply_metadata,
                "failed_at": datetime.now(UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z"),
            }
        )
        await self._repository.fail_generation(
            connection, generation["id"], previous.error_json
        )
        return False

    def _build_rpc_request(
        self, generation: dict[str, Any], step_name: str, input_json: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "generation_id": generation["id"],
            "user_id": generation["user_id"],
            "step_name": step_name,
            "input_json": input_json,
            "prompt_version": "v1",
            "config": {"provider": "ollama", "model": self._model},
        }

    def _build_step_input(
        self, generation: dict[str, Any], step_name: str
    ) -> dict[str, Any]:
        document = None
        if step_name == "review":
            content = _find_step(generation, "content", status="completed")
            if content is None or not isinstance(content["output_json"], dict):
                raise RuntimeError(
                    "Step content is missing a completed output "
                    f"for generation {generation['id']}."
                )
            document = contracts.ensure_generation_document(content["output_json"])

        return {
            "request": {
                "topic": generation["topic"],
                "platform": generation["platform"],
                "format": generation["format"],
                "persona_id": _persona_id(generation),
            },
            "generation": {
                "generation_id": generation["id"],
                "pipeline_preset_id": generation["pipeline_preset_id"] or "",
                "user_id": generation["user_id"],
                "pipeline": [step["name"] for step in generation["pipeline"]["steps"]],
                "schema_version": "v1",
            },
            "document": document,
        }

    async def _fail(
        self,
        connection: AsyncConnection,
        generation_id: str,
        message: str,
        field: str | None = None,
    ) -> None:
        await self._repository.fail_generation(
            connection,
            generation_id,
            error_response(api_error("internal_error", message, field)),
        )


class GenerationDispatcher:
    def __init__(self, executor: Any, limit: int = MAX_CONCURRENT_GENERATIONS) -> None:
        self._executor = executor
        self._slots = asyncio.Semaphore(limit)
        # O asyncio só guarda referência fraca às tasks.
        self._tasks: set[asyncio.Task[None]] = set()

    def dispatch(self, generation_id: str) -> None:
        task = asyncio.create_task(self._execute(generation_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _execute(self, generation_id: str) -> None:
        async with self._slots:
            try:
                await self._executor.execute(generation_id)
            except Exception:
                logger.exception("Failed to execute generation %s.", generation_id)

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def recover_pending_generations(repository: Any, dispatcher: Any) -> None:
    generation_ids = await repository.find_pending_generation_ids()
    if not generation_ids:
        return

    logger.info("Re-dispatching %d pending generation(s) on startup.", len(generation_ids))
    for generation_id in generation_ids:
        dispatcher.dispatch(generation_id)


def _find_step(
    generation: dict[str, Any], name: str, status: str | None = None
) -> dict[str, Any] | None:
    for step in generation["steps"]:
        if step["step_name"] == name and (status is None or step["status"] == status):
            return step
    return None


def _last_completed_step(generation: dict[str, Any]) -> dict[str, Any] | None:
    for definition in reversed(generation["pipeline"]["steps"]):
        step = _find_step(generation, definition["name"], status="completed")
        if step:
            return step
    return None


def _persona_id(generation: dict[str, Any]) -> str | None:
    for step in generation["steps"]:
        input_json = step["input_json"]
        if not isinstance(input_json, dict):
            continue
        request = input_json.get("request")
        if isinstance(request, dict) and "persona_id" in request:
            value = request["persona_id"]
            if value is None or isinstance(value, str):
                return value
    return None


def _dict_or(value: Any, default: Any) -> Any:
    return value if isinstance(value, dict) else default


def _to_error_response(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and isinstance(value.get("errors"), list):
        return value
    return error_response(api_error("internal_error", "Unknown step failure."))
