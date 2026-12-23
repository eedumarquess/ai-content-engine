import asyncio

import pytest

from app.errors import ApiErrorsException
from app.services.performance import (
    PerformanceEventsService,
    build_performance_memory_projection,
    parse_performance_event,
)
from fakes import EVENT_ID, GENERATION_ID, USER, FakeEvents, FakeRepository, generation

METRICS = {
    "likes": 10,
    "comments": 2,
    "shares": 1,
    "impressions": 400,
    "engagement_rate": 0.0325,
}


def payload(**overrides):
    return {
        "generation_id": GENERATION_ID,
        "platform": " linkedin ",
        "post_id": " post-123 ",
        "metrics": METRICS,
        **overrides,
    }


def test_stores_normalized_event():
    events = FakeEvents()
    service = PerformanceEventsService(
        repository=FakeRepository(generation()), events=events
    )

    ack = asyncio.run(service.create_event(USER, payload()))

    assert ack == {"event_id": EVENT_ID, "status": "stored"}
    assert events.inserted == [
        {
            "user_id": USER["id"],
            "generation_id": GENERATION_ID,
            "platform": "linkedin",
            "post_id": "post-123",
            "metrics": METRICS,
        }
    ]


def test_rejects_invalid_payload_with_one_error_per_problem():
    with pytest.raises(ApiErrorsException) as raised:
        parse_performance_event(
            {
                "platform": "linkedin",
                "metrics": {**METRICS, "likes": -1, "engagement_rate": 1.5, "comments": "2"},
                "extra": True,
                "other": True,
            }
        )

    errors = {item["field"]: item["message"] for item in raised.value.errors}
    assert errors == {
        "metrics.likes": "Field must be greater than or equal to the minimum allowed value.",
        "metrics.comments": "Expected number, received string",
        "metrics.engagement_rate": "Field must be less than or equal to the maximum allowed value.",
        "extra": "Field is not allowed.",
    }


def test_rejects_generation_of_another_user():
    service = PerformanceEventsService(repository=FakeRepository(), events=FakeEvents())

    with pytest.raises(ApiErrorsException) as raised:
        asyncio.run(service.create_event(USER, payload()))

    assert raised.value.status_code == 404
    assert raised.value.errors[0]["field"] == "generation_id"


def test_builds_memory_projection():
    projection = build_performance_memory_projection(parse_performance_event(payload()))

    assert projection["tags"] == ["performance", "linkedin"]
    assert projection["metadata"]["source"] == "performance-events-api"
    assert "engagement_rate=0.0325" in projection["content"]


def test_unknown_metric_is_reported_without_the_path():
    with pytest.raises(ApiErrorsException) as raised:
        parse_performance_event(payload(metrics={**METRICS, "a": 1, "b": 2}))

    assert [item["field"] for item in raised.value.errors] == ["a"]
