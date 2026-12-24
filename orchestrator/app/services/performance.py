import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from app.contracts import to_field_path
from app.errors import ApiErrorsException, api_error

logger = logging.getLogger(__name__)

# Mesma regra do z.string().uuid() que a versão em Node usava.
UUID_REGEX = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _integral_float(value: object) -> object:
    return int(value) if isinstance(value, float) and value.is_integer() else value


Count = Annotated[int, BeforeValidator(_integral_float), Field(ge=0)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PerformanceMetrics(_Strict):
    likes: Count
    comments: Count
    shares: Count
    impressions: Count
    engagement_rate: float = Field(ge=0, le=1, allow_inf_nan=False)


class PerformanceEventRequest(_Strict):
    generation_id: Annotated[str, StringConstraints(pattern=UUID_REGEX)] | None = None
    platform: NonEmpty
    post_id: NonEmpty | None = None
    metrics: PerformanceMetrics


def parse_performance_event(payload: object) -> dict[str, Any]:
    if payload is None:  # requisição sem corpo
        raise ApiErrorsException(400, [api_error("validation_error", "Field is required.")])

    try:
        request = PerformanceEventRequest.model_validate(payload)
    except ValidationError as error:
        raise ApiErrorsException(400, _to_api_errors(error)) from error

    result = request.model_dump()
    # engagement_rate volta como veio, sem virar 0.0 quando é inteiro.
    result["metrics"]["engagement_rate"] = payload["metrics"]["engagement_rate"]  # type: ignore[index]
    return result


def build_performance_memory_projection(
    request: dict[str, Any], generation: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Documento de RAG que os workers buscam como histórico de desempenho."""
    metrics = request["metrics"]
    keys = ("likes", "comments", "shares", "impressions", "engagement_rate")
    summary = " ".join(
        [f"Performance event on {request['platform']}."]
        + [f"{key}={metrics[key]}." for key in keys]
    )
    return {
        "platform": request["platform"],
        "tags": ["performance", request["platform"]],
        "content": "\n".join([summary, *_describe_post(generation)]),
        "metadata": {
            "source": "performance-events-api",
            "generation_id": generation["id"] if generation else None,
            "post_id": request["post_id"],
            "metrics": metrics,
        },
    }


def _describe_post(generation: dict[str, Any] | None) -> list[str]:
    # Sem o que foi publicado, os números não ensinam nada ao modelo.
    if not generation:
        return []

    post = (generation["result_json"] or {}).get("post") or {}
    fields = (
        ("Topic", generation["topic"]),
        ("Format", generation["format"]),
        ("Hook", post.get("hook")),
        ("CTA", post.get("cta")),
    )
    return [f"{label}: {value}" for label, value in fields if value]


class PerformanceEventsService:
    def __init__(
        self,
        *,
        repository: Any,
        events: Any,
        embed: Callable[[str], Awaitable[list[float]]],
    ) -> None:
        self._repository = repository
        self._events = events
        self._embed = embed

    async def create_event(self, user: dict[str, str], payload: object) -> dict[str, str]:
        request = parse_performance_event(payload)
        generation = None
        if request["generation_id"] is not None:
            generation = await self._repository.find_generation_for_user(
                request["generation_id"], user["id"]
            )
            if not generation:
                raise ApiErrorsException(
                    404,
                    [
                        api_error(
                            "generation_not_found",
                            "Generation was not found.",
                            "generation_id",
                        )
                    ],
                )

        document = build_performance_memory_projection(request, generation)
        try:
            embedding = await self._embed(document["content"])
        except Exception as error:
            logger.exception("Failed to embed the performance event.")
            raise ApiErrorsException(
                503,
                [api_error("internal_error", "Failed to index the performance event.")],
            ) from error

        event_id = await self._events.insert(
            user_id=user["id"],
            generation_id=request["generation_id"],
            platform=request["platform"],
            post_id=request["post_id"],
            metrics=request["metrics"],
            document=document,
            embedding=embedding,
        )
        return {"event_id": event_id, "status": "stored"}


def _to_api_errors(error: ValidationError) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    seen_extra: set[tuple] = set()
    for item in error.errors():
        location = list(item["loc"])
        kind = item["type"]
        if kind == "extra_forbidden":
            # Um erro por objeto, apontando só o nome da primeira chave desconhecida.
            parent = tuple(location[:-1])
            if parent in seen_extra:
                continue
            seen_extra.add(parent)
            location = location[-1:]
        errors.append(
            api_error("validation_error", _message(item), to_field_path(location))
        )
    return errors


def _message(item: Any) -> str:
    kind = item["type"]
    if kind == "missing":
        return "Field is required."
    if kind == "extra_forbidden":
        return "Field is not allowed."
    if kind == "string_pattern_mismatch":
        return "Field must match format 'uuid'."
    if kind in ("string_too_short", "greater_than_equal"):
        return "Field must be greater than or equal to the minimum allowed value."
    if kind == "less_than_equal":
        return "Field must be less than or equal to the maximum allowed value."

    expected = {
        "string_type": "string",
        "int_type": "integer",
        "int_from_float": "integer",
        "float_type": "number",
        "model_type": "object",
        "dict_type": "object",
    }.get(kind)
    if expected:
        received = _js_type(item["input"])
        if expected == "integer" and received == "number":
            return "Expected integer, received float"
        if expected == "integer":
            expected = "number"
        return f"Expected {expected}, received {received}"
    return item["msg"] or "Contract validation failed."


def _js_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"
