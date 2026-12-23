"""Validação de entrada e saída sobre os contratos de shared/."""

import re
from typing import Any

from pydantic import BaseModel, ValidationError

from shared.contracts import (
    GenerateContentAck,
    GenerationDocumentV1,
    GetGenerationResponse,
)

from app.errors import ApiErrorsException, api_error

UUID_PATTERN = re.compile(
    r"(?:urn:uuid:)?[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.IGNORECASE
)
REQUIRED_FIELDS = ("topic", "platform", "format", "pipeline_preset_id")
REQUEST_STRING_FIELDS = (*REQUIRED_FIELDS, "persona_id")
# Ordem das propriedades no JSON Schema que o Node usava.
PROPERTY_ORDER = ("format", "persona_id", "pipeline_preset_id", "platform", "topic")


def is_uuid(value: object) -> bool:
    return isinstance(value, str) and UUID_PATTERN.fullmatch(value) is not None


def assert_uuid(value: object, field: str) -> str:
    normalized = value.strip() if isinstance(value, str) else value
    if is_uuid(normalized):
        return normalized  # type: ignore[return-value]
    raise ApiErrorsException(
        400, [api_error("validation_error", "Field must match format 'uuid'.", field)]
    )


def parse_generate_content_request(payload: object) -> dict[str, Any]:
    """Mesmos erros, na mesma ordem, que o Ajv produzia na versão em Node."""
    if not isinstance(payload, (dict, list)):
        raise _invalid_request([("must be object", None)])

    # Uma lista passava pelo spread do JavaScript como objeto de índices.
    items = payload.items() if isinstance(payload, dict) else enumerate(payload)
    data = {str(key): value for key, value in items}
    for field in REQUEST_STRING_FIELDS:
        if isinstance(data.get(field), str):
            data[field] = data[field].strip()
    data.setdefault("persona_id", None)

    # O Node informava "undefined" como nome do campo ausente; mantido no porte.
    problems: list[tuple[str, str | None]] = [
        ("Field is required.", "undefined")
        for field in REQUIRED_FIELDS
        if field not in data
    ]
    problems += [
        ("Field is not allowed.", key)
        for key in data
        if key not in REQUEST_STRING_FIELDS
    ]
    for field in PROPERTY_ORDER:
        if field in data:
            problems += [(message, field) for message in _field_problems(field, data[field])]

    if problems:
        raise _invalid_request(problems)
    return data


def _field_problems(field: str, value: object) -> list[str]:
    if field == "persona_id" and value is None:
        return []

    if not isinstance(value, str):
        problems = ["must be string"]
    elif field in ("persona_id", "pipeline_preset_id"):
        problems = [] if is_uuid(value) else ["Field must match format 'uuid'."]
    elif not value:
        problems = ["must NOT have fewer than 1 characters", r'must match pattern "\S"']
    else:
        problems = []

    if field == "persona_id" and problems:
        problems += ["must be null", "must match a schema in anyOf"]
    return problems


def _invalid_request(problems: list[tuple[str, str | None]]) -> ApiErrorsException:
    return ApiErrorsException(
        400,
        [api_error("validation_error", message, field) for message, field in problems],
    )


def ensure_generate_content_ack(payload: dict[str, Any]) -> dict[str, Any]:
    _ensure(GenerateContentAck, payload)
    return payload


def ensure_generation_document(payload: object) -> dict[str, Any]:
    return _ensure(GenerationDocumentV1, payload).model_dump(mode="json")


def ensure_get_generation_response(payload: dict[str, Any]) -> dict[str, Any]:
    # Devolve o dicionário montado: o model_dump mudaria o formato de datas e custos.
    _ensure(GetGenerationResponse, payload)
    return payload


def _ensure(model: type[BaseModel], payload: object) -> BaseModel:
    try:
        return model.model_validate(payload)
    except ValidationError as error:
        raise ApiErrorsException(500, _to_api_errors(error, "internal_error")) from error


def _to_api_errors(error: ValidationError, code: str) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    seen: set[str | None] = set()
    for item in error.errors():
        location = [part for part in item["loc"]]
        message = item["msg"]
        kind = item["type"]
        if kind == "missing":
            message = "Field is required."
        elif kind == "extra_forbidden":
            message = "Field is not allowed."
        elif kind.startswith("uuid"):
            message = "Field must match format 'uuid'."
        elif kind == "string_too_short":
            message = "must NOT have fewer than 1 characters"
        elif kind == "string_pattern_mismatch":
            message = f'must match pattern "{item["ctx"]["pattern"]}"'
        elif kind == "string_type":
            message = "must be string"
        elif kind == "model_type":
            message = "must be object"

        field = to_field_path(location)
        if field in seen:
            continue
        seen.add(field)
        errors.append(api_error(code, message, field))
    return errors or [api_error(code, "Contract validation failed.")]


def to_field_path(location: list[str | int]) -> str | None:
    path = ""
    for part in location:
        if isinstance(part, int):
            path = f"{path}[{part}]"
        else:
            path = f"{path}.{part}" if path else part
    return path or None
