import asyncio

from shared.schemas import StepRpcRequest

from app.pipeline import GenerationDispatcher, PipelineExecutor, recover_pending_generations
from app.rabbit import RpcTimeoutError
from fakes import (
    GENERATION_ID,
    FakeDispatcher,
    FakeDlq,
    FakeRepository,
    FakeRpc,
    document,
    generation,
    preset_definition,
    step_row,
)


def success(payload):
    return {
        "ok": True,
        "output_json": document(f"{payload['step_name']} Hook"),
        "reply_metadata": {"agent_name": payload["step_name"]},
    }


def timeout(_payload):
    raise RpcTimeoutError("RPC timeout after 300000ms.")


def run(repository, reply):
    rpc, dlq = FakeRpc(reply), FakeDlq()
    executor = PipelineExecutor(
        model="qwen2.5:7b", repository=repository, rpc_client=rpc, dlq=dlq
    )
    asyncio.run(executor.execute(GENERATION_ID))
    return rpc, dlq


def test_executes_content_then_review_and_completes():
    repository = FakeRepository(generation())
    rpc, dlq = run(repository, success)

    assert repository.calls == [
        "generation:running",
        "content:running",
        "content:completed",
        "review:running",
        "review:completed",
        "generation:completed",
        "lock:released",
    ]
    assert repository.generation["result_json"]["post"]["hook"] == "review Hook"
    assert dlq.published == []
    # As mensagens precisam passar pelo contrato que os workers validam.
    content, review = (StepRpcRequest.model_validate(item) for item in rpc.requests)
    assert content.input_json.document is None
    assert review.input_json.document["post"]["hook"] == "content Hook"


def test_attempts_once_when_max_retries_is_zero():
    repository = FakeRepository(generation(pipeline=preset_definition(content_retries=0)))
    run(repository, timeout)

    assert repository.calls.count("content:running") == 1
    assert repository.generation["status"] == "failed"


def test_third_failure_goes_to_dlq():
    repository = FakeRepository(generation())
    _, dlq = run(repository, timeout)

    assert repository.calls.count("content:failed") == 3
    assert "content:dlq" in repository.calls
    assert "review:running" not in repository.calls
    assert repository.generation["error_json"]["errors"][0]["code"] == "step_timeout"
    assert dlq.published[0]["attempt_count"] == 3
    assert dlq.published[0]["correlation_id"].endswith(":content:attempt_3")


def test_worker_failure_reply_keeps_its_errors():
    error = {"code": "repair_exhausted", "message": "no", "field": None, "trace_id": None}
    repository = FakeRepository(generation())
    run(
        repository,
        lambda _: {
            "ok": False,
            "error_json": {"errors": [error]},
            "output_json": None,
            "reply_metadata": {},
        },
    )

    assert repository.generation["error_json"] == {"errors": [error]}


def test_invalid_reply_is_a_step_failure():
    repository = FakeRepository(generation())
    run(repository, lambda _: {"ok": "yes"})

    errors = repository.generation["error_json"]["errors"]
    assert errors[0]["message"] == "Worker reply does not match the RPC contract."


def test_resume_without_attempts_left_goes_straight_to_dlq():
    steps = [step_row("content", status="running", attempt_count=3), step_row("review")]
    repository = FakeRepository(generation(status="running", steps=steps))
    rpc, _ = run(repository, success)

    assert rpc.requests == []
    assert repository.generation["error_json"]["errors"][0]["message"] == "Unknown step failure."


def test_completed_step_is_not_repeated():
    steps = [
        step_row("content", status="completed", output_json=document("pronto")),
        step_row("review"),
    ]
    rpc, _ = run(FakeRepository(generation(status="running", steps=steps)), success)

    assert [item["step_name"] for item in rpc.requests] == ["review"]


def test_recovery_redispatches_pending_generations():
    class Pending:
        async def find_pending_generation_ids(self):
            return ["a", "b"]

    dispatcher = FakeDispatcher()
    asyncio.run(recover_pending_generations(Pending(), dispatcher))

    assert dispatcher.dispatched == ["a", "b"]


def test_dispatcher_limits_concurrent_generations():
    running, peak = 0, 0

    class Slow:
        async def execute(self, _generation_id):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

    async def scenario():
        dispatcher = GenerationDispatcher(Slow(), limit=2)
        for index in range(5):
            dispatcher.dispatch(str(index))
        await asyncio.sleep(0.1)
        await dispatcher.close()

    asyncio.run(scenario())

    assert peak == 2
