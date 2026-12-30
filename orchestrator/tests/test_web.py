"""O que a tela usa além do contrato v1: página, histórico, detalhes e exclusão."""

import pytest
from fastapi.testclient import TestClient

from app.services.generations import PAGE_SIZE
from fakes import GENERATION_ID, FakeRepository, document, generation, step_row
from test_api import BODY, basic, build

CALL = {
    "step_name": "content",
    "model": "qwen2.5:7b",
    "prompt_version": "v1",
    "prompt_text": "Escreva um post",
    "retrieved_docs_preview": [
        {"id": "x", "doc_type": "persona", "score": 0.9, "content_preview": "Seja claro"}
    ],
    "tokens_in": 10,
    "tokens_out": 5,
    "latency_ms": 1200,
    "error_json": {"code": "repair_exhausted", "message": "Repair", "raw_output": "{"},
    "created_at": "2026-03-05T20:00:30.000Z",
}
MEASURE = {
    "metrics": {"likes": 4, "impressions": 100, "engagement_rate": 0.04},
    "created_at": "2026-03-06T20:00:00.000Z",
}


def client_for(repository: FakeRepository) -> TestClient:
    return TestClient(build(repository)[0])


def test_page_asks_for_login_and_loads_its_files():
    with client_for(FakeRepository()) as client:
        anonymous = client.get("/")
        page = client.get("/", headers=basic())
        script = client.get("/web/app.js")

    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"].startswith("Basic ")
    assert page.headers["content-type"].startswith("text/html")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert script.headers["cache-control"] == "no-cache"


def test_lists_generations_page_by_page():
    repository = FakeRepository(generation(status="completed"))
    repository.listed = [
        {**generation(status="completed"), "topic": f"Tema {number}"}
        for number in range(PAGE_SIZE + 1)
    ]
    with client_for(repository) as client:
        first = client.get("/generations", headers=basic()).json()
        second = client.get(f"/generations?offset={PAGE_SIZE}", headers=basic()).json()
        invalid = client.get("/generations?offset=-1", headers=basic())
        anonymous = client.get("/generations")

    assert len(first["generations"]) == PAGE_SIZE
    assert first["has_more"] is True
    assert first["generations"][0] == {
        "generation_id": GENERATION_ID,
        "topic": "Tema 0",
        "platform": "linkedin",
        "format": "thread",
        "status": "completed",
        "created_at": "2026-03-05T20:00:00.000Z",
    }
    assert [item["topic"] for item in second["generations"]] == [f"Tema {PAGE_SIZE}"]
    assert second["has_more"] is False
    assert invalid.status_code == 400
    assert invalid.json()["errors"][0]["field"] == "offset"
    assert anonymous.status_code == 401


def test_details_show_draft_calls_and_performance():
    repository = FakeRepository(
        generation(
            status="completed",
            result_json=document("Revisado"),
            steps=[
                step_row(
                    "content",
                    status="completed",
                    output_json=document("Rascunho"),
                    started_at="2026-03-05T20:00:05.000Z",
                    finished_at="2026-03-05T20:00:17.000Z",
                ),
                step_row("review"),
            ],
        )
    )
    repository.activity = ([CALL], [MEASURE])
    with client_for(repository) as client:
        body = client.get(f"/generations/{GENERATION_ID}/details", headers=basic()).json()

    assert body["draft"]["hook"] == "Rascunho"
    assert body["steps"][0] == {
        "name": "content",
        "started_at": "2026-03-05T20:00:05.000Z",
        "finished_at": "2026-03-05T20:00:17.000Z",
    }
    assert body["steps"][1]["started_at"] is None
    assert body["calls"][0]["prompt"] == "Escreva um post"
    assert body["calls"][0]["documents"] == [
        {"doc_type": "persona", "content_preview": "Seja claro"}
    ]
    assert body["calls"][0]["error"] == "Repair"
    assert body["performance"] == [MEASURE]


def test_details_of_a_queued_generation_have_no_draft():
    with client_for(FakeRepository(generation())) as client:
        body = client.get(f"/generations/{GENERATION_ID}/details", headers=basic()).json()

    assert body["topic"] == "RAG em producao"
    assert body["draft"] is None
    assert body["calls"] == body["performance"] == []


@pytest.mark.parametrize(
    ("status", "expected"),
    [("completed", 204), ("failed", 204), ("queued", 409), ("running", 409)],
)
def test_deletes_only_finished_generations(status, expected):
    repository = FakeRepository(generation(status=status))
    with client_for(repository) as client:
        response = client.delete(f"/generations/{GENERATION_ID}", headers=basic())

    assert response.status_code == expected
    assert (repository.generation is None) == (expected == 204)


def test_details_and_delete_of_an_unknown_generation():
    with client_for(FakeRepository()) as client:
        details = client.get(f"/generations/{GENERATION_ID}/details", headers=basic())
        deleted = client.delete(f"/generations/{GENERATION_ID}", headers=basic())

    for response in (details, deleted):
        assert response.status_code == 404
        assert response.json()["errors"][0]["code"] == "generation_not_found"


def test_rejects_writes_from_another_site():
    repository = FakeRepository(generation(status="completed"))
    with client_for(repository) as client:
        other = {**basic(), "Origin": "https://outro.example"}
        assert client.post("/generate-content", json=BODY, headers=other).status_code == 403
        assert client.delete(f"/generations/{GENERATION_ID}", headers=other).status_code == 403

        same = {**basic(), "Origin": "http://testserver"}
        assert client.post("/generate-content", json=BODY, headers=same).status_code == 202
