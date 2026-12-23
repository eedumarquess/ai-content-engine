from typing import Any


def is_pipeline_preset_definition(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if not isinstance(value.get("version"), str) or not isinstance(value.get("steps"), list):
        return False
    return all(_is_step_definition(step) for step in value["steps"])


def _is_step_definition(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return (
        all(isinstance(value.get(key), str) for key in ("name", "agent", "queue"))
        and _is_integer(value.get("timeout_ms"))
        and value["timeout_ms"] > 0
        and _is_integer(value.get("max_retries"))
        and value["max_retries"] >= 0
    )


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
