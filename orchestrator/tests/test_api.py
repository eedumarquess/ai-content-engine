"""Rotas, autenticação, consulta e o fluxo completo com repositório em memória."""

import asyncio
import base64
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

from app.api import Services, create_app
from app.auth import AuthService
from app.database.password import hash_password
from app.pipeline import PipelineExecutor
from app.services.generations import GenerateService, GenerationsQueryService
from app.services.performance import PerformanceEventsService
from fakes import (
    GENERATION_ID,
    PRESET_ID,
    USER,
    FakeDispatcher,
    FakeDlq,
    FakeEvents,
    FakePresets,
    FakeRepository,
    FakeRpc,
    document,
    fake_embed,
    generation,
    step_row,
)

PASSWORD = "change-me"


class Users:
    """Pool mínimo com um único usuário."""

    def __init__(self) -> None:
        self.row = {**USER, "password_hash": hash_password(PASSWORD)}

    @asynccontextmanager
    async def connection(self):
        row = self.row

        class Connection:
            async def execute(self, _sql, params):
                class Cursor:
                    async def fetchone(self):
                        return row if params == (row["email"],) else None

                return Cursor()

        yield Connection()


class Health:
    status = "ok"

    def liveness(self):
        return {"status": "ok", "service": "orchestrator"}

    async def readiness(self):
        return {"status": self.status}


def build(repository: FakeRepository):
    dispatcher, events, health = FakeDispatcher(), FakeEvents(), Health()
    services = Services(
        auth=AuthService(pool=Users(), realm="AI Content Engine"),
        generate=GenerateService(
            presets=FakePresets(), repository=repository, dispatcher=dispatcher
        ),
        query=GenerationsQueryService(repository),
        performance=PerformanceEventsService(
            repository=repository, events=events, embed=fake_embed
        ),
        health=health,
    )
    return create_app(services=services), dispatcher, events, health


def basic(email: str = USER["email"], password: str = PASSWORD) -> dict[str, str]:
    token = base64.b64encode(f"{email}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


BODY = {
    "topic": "RAG em producao",
    "platform": "linkedin",
    "format": "thread",
    "pipeline_preset_id": PRESET_ID,
}


def test_rejects_bad_credentials_with_challenge():
    app, *_ = build(FakeRepository())
    with TestClient(app) as client:
        for headers in ({}, {"Authorization": "Basic invalid"}, basic(password="x")):
            response = client.get(f"/generations/{GENERATION_ID}", headers=headers)
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == 'Basic realm="AI Content Engine"'
            assert response.json()["errors"][0]["code"] == "authentication_failed"


def test_full_flow_from_request_to_performance_event():
    repository = FakeRepository()
    app, dispatcher, events, _ = build(repository)

    with TestClient(app) as client:
        ack = client.post("/generate-content", json=BODY, headers=basic())
        assert ack.status_code == 202
        assert ack.json() == {
            "generation_id": GENERATION_ID,
            "status": "queued",
            "status_url": f"/generations/{GENERATION_ID}",
        }
        assert dispatcher.dispatched == [GENERATION_ID]

        def reply(payload):
            review = payload["step_name"] == "review"
            return {
                "ok": True,
                "output_json": document("Hook revisado" if review else "Hook inicial"),
                "reply_metadata": {
                    "trace_id": f"{payload['step_name']}-trace",
                    "tokens_in": 80 if review else 120,
                    "latency_ms": 700 if review else 900,
                    "repair_attempts": 1 if review else 0,
                    "cost_usd": 0,
                },
            }

        asyncio.run(
            PipelineExecutor(
                model="qwen2.5:7b",
                repository=repository,
                rpc_client=FakeRpc(reply),
                dlq=FakeDlq(),
            ).execute(GENERATION_ID)
        )

        body = client.get(f"/generations/{GENERATION_ID}", headers=basic()).json()
        assert body["status"] == "completed"
        assert body["errors"] == []
        assert body["result"]["post"]["hook"] == "Hook revisado"
        assert body["metadata"]["steps"][0]["trace_id"] == "content-trace"
        assert body["metadata"]["steps"][1]["repair_attempts"] == 1
        assert body["metadata"]["metrics"]["total_tokens_in"] == 200
        assert body["metadata"]["metrics"]["total_latency_ms"] == 1600
        assert body["metadata"]["metrics"]["completed_steps"] == 2

        stored = client.post(
            "/performance-events",
            headers=basic(),
            json={
                "generation_id": GENERATION_ID,
                "platform": "linkedin",
                "metrics": {
                    "likes": 15,
                    "comments": 3,
                    "shares": 2,
                    "impressions": 540,
                    "engagement_rate": 0.037,
                },
            },
        )
        assert stored.status_code == 201
        assert events.inserted[0]["generation_id"] == GENERATION_ID


def test_running_generation_keeps_the_timestamp_format():
    repository = FakeRepository(
        generation(
            status="running",
            started_at="2026-03-05T20:00:05.123456+00:00",
            steps=[step_row("content", status="running", attempt_count=1), step_row("review")],
        )
    )
    app, *_ = build(repository)
    with TestClient(app) as client:
        response = client.get(f"/generations/{GENERATION_ID}", headers=basic())

    body = response.json()
    assert body["result"] is None
    assert body["metadata"]["started_at"] == "2026-03-05T20:00:05.123Z"
    assert body["metadata"]["completed_at"] is None
    assert '"total_cost_usd":0,' in response.text


def test_failed_generation_with_malformed_errors_reports_internal_error():
    steps = [
        step_row("content", status="failed", attempt_count=3),
        step_row("review", status="dlq"),
    ]
    repository = FakeRepository(
        generation(
            status="failed",
            error_json={"errors": [{"code": "step_failed", "message": "x"}]},
            steps=steps,
        )
    )
    app, *_ = build(repository)
    with TestClient(app) as client:
        body = client.get(f"/generations/{GENERATION_ID}", headers=basic()).json()

    assert body["errors"][0]["message"] == (
        "Generation failed without a valid structured error payload."
    )
    assert body["metadata"]["metrics"]["failed_steps"] == 2


def test_every_response_declares_utf8():
    app, *_ = build(FakeRepository(generation()))
    with TestClient(app) as client:
        responses = [
            client.get(f"/generations/{GENERATION_ID}", headers=basic()),
            client.get(f"/generations/{GENERATION_ID}"),
            client.get("/nada"),
            client.get("/health/live"),
            client.get("/health/ready"),
        ]

    for response in responses:
        assert response.headers["content-type"] == "application/json; charset=utf-8"


def test_error_shapes():
    app, _, _, health = build(FakeRepository())
    with TestClient(app) as client:
        missing = client.get(f"/generations/{GENERATION_ID}", headers=basic())
        assert missing.status_code == 404
        assert missing.json()["errors"][0]["code"] == "generation_not_found"

        assert client.get("/generations/abc", headers=basic()).status_code == 400

        empty = client.post("/generate-content", headers=basic())
        assert empty.status_code == 400
        assert empty.json()["errors"][0]["message"] == "must be object"

        fieldless = client.post("/generate-content", headers=basic(), json={})
        assert [item["field"] for item in fieldless.json()["errors"]] == [
            "topic",
            "platform",
            "format",
            "pipeline_preset_id",
        ]

        no_event = client.post("/performance-events", headers=basic())
        assert no_event.json()["errors"][0] == {
            "code": "validation_error",
            "message": "Field is required.",
            "field": None,
            "trace_id": None,
        }

        broken = client.post(
            "/generate-content",
            headers={**basic(), "Content-Type": "application/json"},
            content=b"{",
        )
        assert broken.status_code == 400
        assert broken.json()["error"] == "Bad Request"

        assert client.get("/nada").json() == {
            "message": "Cannot GET /nada",
            "error": "Not Found",
            "statusCode": 404,
        }

        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200
        health.status = "error"
        assert client.get("/health/ready").status_code == 503
