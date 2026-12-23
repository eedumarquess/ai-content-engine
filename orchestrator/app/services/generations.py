import logging
from datetime import UTC, datetime
from typing import Any

from app import contracts
from app.errors import ApiErrorsException, api_error
from app.presets import is_pipeline_preset_definition
from app.rabbit import is_api_error_response, normalize_reply_metadata

logger = logging.getLogger(__name__)

GENERATION_STATUSES = ("queued", "running", "completed", "failed")
STEP_STATUSES = ("queued", "running", "completed", "failed", "dlq")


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
        generation_id = contracts.assert_uuid(raw_generation_id, "id")
        try:
            generation = await self._repository.find_generation_for_user(
                generation_id, user["id"]
            )
            if not generation:
                raise ApiErrorsException(
                    404,
                    [api_error("generation_not_found", "Generation was not found.", "id")],
                )
            return _build_response(generation)
        except ApiErrorsException:
            raise
        except Exception as error:
            logger.exception("Failed to fetch generation.")
            raise _internal_error("Failed to fetch generation.") from error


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
