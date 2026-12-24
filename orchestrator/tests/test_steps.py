import asyncio

import pytest

from shared.contracts import ApiError, ApiErrorResponse
from shared.execution import WorkerExecutionResult

from app.presets import is_pipeline_preset_definition
from app.steps import LocalStepRunner, StepTimeoutError
from fakes import GENERATION_ID, USER, document, preset_definition

PAYLOAD = {
    "generation_id": GENERATION_ID,
    "user_id": USER["id"],
    "step_name": "content",
    "input_json": {
        "request": {
            "topic": "RAG",
            "platform": "linkedin",
            "format": "post",
            "persona_id": None,
        },
        "generation": {
            "generation_id": GENERATION_ID,
            "pipeline_preset_id": "c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1",
            "user_id": USER["id"],
            "pipeline": ["content", "review"],
            "schema_version": "v1",
        },
        "document": None,
    },
    "prompt_version": "v1",
    "config": {"provider": "ollama", "model": "qwen2.5:7b"},
}


class Handler:
    agent_name = "content"

    def __init__(self, action) -> None:
        self.action = action

    async def handle(self, _request):
        return await self.action()


async def succeed() -> WorkerExecutionResult:
    return WorkerExecutionResult.success(output_json=document())


def run(action, payload=PAYLOAD, timeout_ms=1000):
    async def scenario():
        runner = LocalStepRunner({"content": Handler(action)})
        return await runner.run_step(
            "content", payload, correlation_id="c-1", timeout_ms=timeout_ms
        )

    return asyncio.run(scenario())


def test_returns_the_handler_result():
    reply = run(succeed)

    assert reply["ok"] is True
    assert reply["output_json"]["post"]["hook"] == "Hook"


def test_handler_exception_becomes_an_internal_error_reply():
    async def boom():
        raise RuntimeError("Ollama caiu")

    reply = run(boom)

    assert reply["ok"] is False
    assert reply["error_json"]["errors"] == [
        {"code": "internal_error", "message": "Ollama caiu", "field": None, "trace_id": "c-1"}
    ]
    assert reply["reply_metadata"]["agent_name"] == "content"
    assert reply["reply_metadata"]["model"] == "qwen2.5:7b"


def test_handler_failure_keeps_its_errors():
    error = ApiError(code="repair_exhausted", message="no", field=None, trace_id=None)

    async def fail():
        return WorkerExecutionResult.failure(error_json=ApiErrorResponse(errors=[error]))

    assert run(fail)["error_json"]["errors"][0]["code"] == "repair_exhausted"


def test_invalid_request_is_reported():
    reply = run(succeed, payload={"step_name": "content"})

    assert reply["error_json"]["errors"][0]["code"] == "validation_error"


def test_timeout_cancels_the_step():
    cancelled = []

    async def hang():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    with pytest.raises(StepTimeoutError, match="10ms"):
        run(hang, timeout_ms=10)

    assert cancelled == [True]


def test_runs_one_step_per_agent_and_waiting_does_not_count_as_timeout():
    running, peak = 0, 0

    async def slow():
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.05)
        running -= 1
        return await succeed()

    async def scenario():
        runner = LocalStepRunner({"content": Handler(slow)})
        return await asyncio.gather(
            *(
                runner.run_step("content", PAYLOAD, correlation_id=str(i), timeout_ms=120)
                for i in range(4)
            )
        )

    replies = asyncio.run(scenario())

    assert peak == 1
    assert all(reply["ok"] for reply in replies)


def test_presets_stored_with_a_queue_stay_valid():
    old = preset_definition()
    for step in old["steps"]:
        step["queue"] = f"{step['name']}.rpc"

    assert is_pipeline_preset_definition(old)
    assert is_pipeline_preset_definition(preset_definition())
