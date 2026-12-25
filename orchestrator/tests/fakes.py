import copy
from contextlib import asynccontextmanager

USER = {"id": "11111111-1111-4111-8111-111111111111", "email": "local-admin@example.com"}
GENERATION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PRESET_ID = "c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1"
EVENT_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def preset_definition(content_retries: int = 3) -> dict:
    return {
        "version": "v1",
        "steps": [
            {
                "name": name,
                "agent": name,
                "timeout_ms": 300_000,
                "max_retries": retries,
            }
            for name, retries in (("content", content_retries), ("review", 3))
        ],
    }


PRESET = {"id": PRESET_ID, "steps": preset_definition()}


def document(hook: str = "Hook", generation_id: str = GENERATION_ID) -> dict:
    return {
        "topic": "RAG em producao",
        "strategy": {"goal": None, "angle": None, "audience": None},
        "post": {"hook": hook, "body": "Body", "cta": "CTA"},
        "media": {"image_prompt": None, "carousel": [], "video_prompt": None},
        "metadata": {
            "platform": "linkedin",
            "format": "thread",
            "pipeline": ["content", "review"],
            "generation_id": generation_id,
            "schema_version": "v1",
            "persona_id": None,
            "performance_context_used": False,
        },
    }


def step_row(name: str, **overrides) -> dict:
    return {
        "id": name,
        "generation_id": GENERATION_ID,
        "step_name": name,
        "status": "queued",
        "attempt_count": 0,
        "input_json": {},
        "output_json": None,
        "error_json": None,
        "reply_metadata": {},
        "started_at": None,
        "finished_at": None,
        **overrides,
    }


def generation(**overrides) -> dict:
    return {
        "id": GENERATION_ID,
        "user_id": USER["id"],
        "pipeline_preset_id": PRESET_ID,
        "topic": "RAG em producao",
        "platform": "linkedin",
        "format": "thread",
        "pipeline": preset_definition(),
        "schema_version": "v1",
        "status": "queued",
        "result_json": None,
        "error_json": None,
        "created_at": "2026-03-05T20:00:00.000Z",
        "started_at": None,
        "completed_at": None,
        "steps": [step_row("content"), step_row("review")],
        **overrides,
    }


class FakeRepository:
    """Repositório de gerações em memória; `calls` registra as transições."""

    def __init__(self, initial: dict | None = None) -> None:
        self.generation = initial
        self.calls: list[str] = []
        self.listed: list[dict] = []
        self.activity: tuple[list[dict], list[dict]] = ([], [])

    @asynccontextmanager
    async def connect(self):
        yield object()

    async def create_generation(self, *, user_id, request, preset) -> str:
        self.generation = generation(
            user_id=user_id,
            topic=request["topic"],
            platform=request["platform"],
            format=request["format"],
            pipeline=preset["steps"],
        )
        return GENERATION_ID

    async def find_generation_for_user(self, generation_id, user_id):
        row = self.generation
        if row and row["id"] == generation_id and row["user_id"] == user_id:
            return copy.deepcopy(row)
        return None

    async def list_generations_for_user(self, _user_id, *, limit, offset):
        return self.listed[offset : offset + limit]

    async def find_activity(self, _generation_id):
        return self.activity

    async def delete_finished_generation(self, generation_id, user_id):
        row = await self.find_generation_for_user(generation_id, user_id)
        if row and row["status"] in ("completed", "failed"):
            self.generation = None
        return row["status"] if row else None

    async def find_generation_by_id(self, _connection, generation_id):
        row = self.generation
        return copy.deepcopy(row) if row and row["id"] == generation_id else None

    async def try_acquire_generation_lock(self, _connection, _generation_id) -> bool:
        return True

    async def release_generation_lock(self, _connection, _generation_id) -> None:
        self.calls.append("lock:released")

    async def mark_generation_running(self, _connection, _generation_id) -> None:
        self.generation["status"] = "running"
        self.calls.append("generation:running")

    def _step(self, name: str) -> dict:
        return next(row for row in self.generation["steps"] if row["step_name"] == name)

    async def mark_step_running(
        self, _connection, *, generation_id, step_name, attempt_count, input_json
    ) -> None:
        self._step(step_name).update(
            status="running", attempt_count=attempt_count, input_json=input_json
        )
        self.calls.append(f"{step_name}:running")

    async def _finish(self, status, step_name, **values) -> None:
        self._step(step_name).update(status=status, **values)
        self.calls.append(f"{step_name}:{status}")

    async def mark_step_completed(
        self, _connection, *, generation_id, step_name, output_json, reply_metadata
    ) -> None:
        await self._finish(
            "completed", step_name, output_json=output_json, reply_metadata=reply_metadata
        )

    async def mark_step_failed(self, _connection, *, generation_id, step_name, **values) -> None:
        await self._finish("failed", step_name, **values)

    async def mark_step_dlq(self, _connection, *, generation_id, step_name, **values) -> None:
        await self._finish("dlq", step_name, **values)

    async def complete_generation(self, _connection, _generation_id, result_json) -> None:
        self.generation.update(
            status="completed",
            result_json=result_json,
            completed_at="2026-03-05T20:00:45.000Z",
        )
        self.calls.append("generation:completed")

    async def fail_generation(self, _connection, _generation_id, error_json) -> None:
        self.generation.update(
            status="failed",
            error_json=error_json,
            completed_at="2026-03-05T20:00:45.000Z",
        )
        self.calls.append("generation:failed")


class FakeDispatcher:
    def __init__(self) -> None:
        self.dispatched: list[str] = []

    def dispatch(self, generation_id: str) -> None:
        self.dispatched.append(generation_id)


class FakePresets:
    async def find_active_preset_for_user(self, _preset_id, _user_id):
        return PRESET


class FakeEvents:
    def __init__(self) -> None:
        self.inserted: list[dict] = []

    async def insert(self, **values) -> str:
        self.inserted.append(values)
        return EVENT_ID


async def fake_embed(_text: str) -> list[float]:
    return [0.1, 0.2]


class FakeRunner:
    def __init__(self, reply) -> None:
        self.reply = reply
        self.requests: list[dict] = []

    async def run_step(self, _agent, payload, *, correlation_id, timeout_ms):
        self.requests.append(payload)
        return self.reply(payload)
