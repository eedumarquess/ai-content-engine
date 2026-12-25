import logging
from datetime import UTC, datetime
from typing import Any

from app import contracts
from app.errors import ApiErrorsException, api_error
from app.presets import is_pipeline_preset_definition
from app.steps import is_api_error_response, normalize_reply_metadata

logger = logging.getLogger(__name__)

GENERATION_STATUSES = ("queued", "running", "completed", "failed")
STEP_STATUSES = ("queued", "running", "completed", "failed", "dlq")
PAGE_SIZE = 30


class GenerateService:
    def __init__(self, *, presets: Any, repository: Any, dispatcher: Any) -> None:
        self._presets = presets
        self._repository = repository
        self._dispatcher = dispatcher

    async def create_generation(
        self, user: dict[str, str], payload: object
    ) -> dict[str, Any]:
        request = contracts.parse_generate_content_request(payload)
        preset = await self._presets.find_active_preset_for_user(
            request["pipeline_preset_id"], user["id"]
        )
        if not preset:
            raise ApiErrorsException(
                404,
                [
                    api_error(
                        "pipeline_preset_not_found",
                        "Pipeline preset was not found.",
                        "pipeline_preset_id",
                    )
                ],
            )

        try:
            generation_id = await self._repository.create_generation(
                user_id=user["id"], request=request, preset=preset
            )
            self._dispatcher.dispatch(generation_id)
            return contracts.ensure_generate_content_ack(
                {
                    "generation_id": generation_id,
                    "status": "queued",
                    "status_url": f"/generations/{generation_id}",
                }
            )
        except ApiErrorsException:
            raise
        except Exception as error:
            logger.exception("Failed to create generation.")
            raise ApiErrorsException(
                500, [api_error("internal_error", "Failed to create generation.")]
            ) from error


class GenerationsQueryService:
    def __init__(self, repository: Any) -> None:
        self._repository = repository

    async def get_generation(
        self, user: dict[str, str], raw_generation_id: object
    ) -> dict[str, Any]:
        try:
            return _build_response(await self._find(user, raw_generation_id))
        except ApiErrorsException:
            raise
        except Exception as error:
            logger.exception("Failed to fetch generation.")
            raise _internal_error("Failed to fetch generation.") from error

    async def list_generations(self, user: dict[str, str], offset: int) -> dict[str, Any]:
        # Uma linha a mais que a página diz se existe outra.
        rows = await self._repository.list_generations_for_user(
            user["id"], limit=PAGE_SIZE + 1, offset=offset
        )
        return {
            "generations": [
                {
                    "generation_id": row["id"],
                    "topic": row["topic"],
                    "platform": row["platform"],
                    "format": row["format"],
                    "status": row["status"],
                    "created_at": _to_iso(row["created_at"], "created_at"),
                }
                for row in rows[:PAGE_SIZE]
            ],
            "has_more": len(rows) > PAGE_SIZE,
        }

    async def get_details(
        self, user: dict[str, str], raw_generation_id: object
    ) -> dict[str, Any]:
        """O que a tela mostra além do contrato v1 de GET /generations/{id}."""
        generation = await self._find(user, raw_generation_id)
        calls, performance = await self._repository.find_activity(generation["id"])
        steps = {row["step_name"]: row for row in generation["steps"]}
        draft = (steps.get("content") or {}).get("output_json") or {}
        return {
            "topic": generation["topic"],
            "platform": generation["platform"],
            "format": generation["format"],
            "draft": draft.get("post"),
            "steps": [
                {
                    "name": name,
                    "started_at": _to_nullable_iso(steps[name]["started_at"], "started_at"),
                    "finished_at": _to_nullable_iso(steps[name]["finished_at"], "finished_at"),
                }
                for name in ("content", "review")
                if name in steps
            ],
            "calls": [_call(row) for row in calls],
            "performance": [
                {
                    "metrics": row["metrics"],
                    "created_at": _to_iso(row["created_at"], "created_at"),
                }
                for row in performance
            ],
        }

    async def delete_generation(
        self, user: dict[str, str], raw_generation_id: object
    ) -> None:
        generation_id = contracts.assert_uuid(raw_generation_id, "id")
        status = await self._repository.delete_finished_generation(generation_id, user["id"])
        if status is None:
            raise _not_found()
        if status not in ("completed", "failed"):
            raise ApiErrorsException(
                409,
                [api_error("generation_in_progress", "Generation is still running.", "id")],
            )

    async def _find(self, user: dict[str, str], raw_generation_id: object) -> dict[str, Any]:
        generation_id = contracts.assert_uuid(raw_generation_id, "id")
        generation = await self._repository.find_generation_for_user(generation_id, user["id"])
        if not generation:
            raise _not_found()
        return generation


def _not_found() -> ApiErrorsException:
    return ApiErrorsException(
        404, [api_error("generation_not_found", "Generation was not found.", "id")]
    )


def _call(row: dict[str, Any]) -> dict[str, Any]:
    error = row["error_json"] or {}
    return {
        "step_name": row["step_name"],
        "model": row["model"],
        "prompt_version": row["prompt_version"],
        "prompt": row["prompt_text"],
        "documents": [
            {key: item.get(key) for key in ("doc_type", "content_preview")}
            for item in row["retrieved_docs_preview"]
        ],
        "tokens_in": row["tokens_in"],
        "tokens_out": row["tokens_out"],
        "latency_ms": row["latency_ms"],
        "error": error.get("message"),
        "raw_output": error.get("raw_output"),
        "created_at": _to_iso(row["created_at"], "created_at"),
    }


def _build_response(generation: dict[str, Any]) -> dict[str, Any]:
    if generation["pipeline_preset_id"] is None:
        raise _internal_error(
            "Generation is missing a pipeline_preset_id.", "metadata.pipeline_preset_id"
        )
    if generation["schema_version"] != "v1":
        raise _internal_error("Unsupported schema version.", "metadata.schema_version")

    status = generation["status"]
    if status not in GENERATION_STATUSES:
        raise _internal_error("Stored generation status is invalid.", "status")

    pipeline = _pipeline_names(generation["pipeline"])
    result = (
        contracts.ensure_generation_document(generation["result_json"])
        if status == "completed"
        else None
    )
    errors = _failure_errors(generation["error_json"]) if status == "failed" else []
    steps = _step_summaries(pipeline, generation["steps"])

    return contracts.ensure_get_generation_response(
        {
            "generation_id": generation["id"],
            "status": status,
            "result": result,
            "errors": errors,
            "metadata": {
                "pipeline_preset_id": generation["pipeline_preset_id"],
                "schema_version": "v1",
                "created_at": _to_iso(generation["created_at"], "metadata.created_at"),
                "started_at": _to_nullable_iso(generation["started_at"], "metadata.started_at"),
                "completed_at": _to_nullable_iso(
                    generation["completed_at"], "metadata.completed_at"
                ),
                "steps": steps,
                "metrics": _execution_metrics(steps),
            },
        }
    )


def _pipeline_names(value: object) -> list[str]:
    if not is_pipeline_preset_definition(value):
        raise _internal_error("Stored pipeline definition is invalid.", "metadata.steps")

    names = [step["name"] for step in value["steps"]]  # type: ignore[index]
    if any(name not in ("content", "review") for name in names):
        raise _internal_error(
            "Stored pipeline definition contains an unsupported step.", "metadata.steps"
        )
    return names


def _step_summaries(
    pipeline: list[str], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_name = {row["step_name"]: row for row in rows}
    summaries = []
    for name in pipeline:
        row = by_name.get(name)
        valid = (
            row is not None
            and row["status"] in STEP_STATUSES
            and isinstance(row["attempt_count"], int)
            and row["attempt_count"] >= 0
        )
        metadata = row["reply_metadata"] if valid else None
        reply = normalize_reply_metadata(metadata if isinstance(metadata, dict) else {})
        reply.pop("provider")
        reply["cost_usd"] = _json_number(reply["cost_usd"])
        summaries.append(
            {
                "name": name,
                "status": row["status"] if valid else "queued",
                "attempt_count": row["attempt_count"] if valid else 0,
                **reply,
            }
        )
    return summaries


def _execution_metrics(steps: list[dict[str, Any]]) -> dict[str, Any]:
    def total(key: str) -> Any:
        return sum(step[key] for step in steps)

    return {
        "total_tokens_in": total("tokens_in"),
        "total_tokens_out": total("tokens_out"),
        "total_latency_ms": total("latency_ms"),
        "total_cost_usd": _json_number(round(total("cost_usd"), 6)),
        "total_repair_attempts": total("repair_attempts"),
        "completed_steps": sum(step["status"] == "completed" for step in steps),
        "failed_steps": sum(step["status"] in ("failed", "dlq") for step in steps),
    }


def _json_number(value: float) -> int | float:
    """Zero sai como 0, não 0.0, como no JSON.stringify."""
    return int(value) if float(value).is_integer() else value


def _failure_errors(value: object) -> list[dict[str, Any]]:
    if is_api_error_response(value) and value["errors"]:  # type: ignore[index]
        return value["errors"]  # type: ignore[index]
    return [
        api_error(
            "internal_error", "Generation failed without a valid structured error payload."
        )
    ]


def _to_iso(value: datetime | str, field: str) -> str:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise _internal_error("Stored timestamp is invalid.", field) from error
    return parsed.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _to_nullable_iso(value: datetime | str | None, field: str) -> str | None:
    return None if value is None else _to_iso(value, field)


def _internal_error(message: str, field: str | None = None) -> ApiErrorsException:
    return ApiErrorsException(500, [api_error("internal_error", message, field)])
