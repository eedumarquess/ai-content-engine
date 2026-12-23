import pytest

from app import contracts
from app.errors import ApiErrorsException
from fakes import PRESET_ID

VALID = {
    "topic": "RAG em producao",
    "platform": "linkedin",
    "format": "thread",
    "pipeline_preset_id": PRESET_ID,
}


def rejected(payload) -> list[dict]:
    with pytest.raises(ApiErrorsException) as raised:
        contracts.parse_generate_content_request(payload)
    assert raised.value.status_code == 400
    return raised.value.errors


def test_trims_strings_and_defaults_persona():
    parsed = contracts.parse_generate_content_request({**VALID, "topic": "  RAG  "})

    assert parsed["topic"] == "RAG"
    assert parsed["persona_id"] is None


def test_rejects_blank_topic_and_extra_fields():
    errors = rejected({**VALID, "topic": "   ", "extra": True})

    assert {"extra", "topic"} <= {item["field"] for item in errors}
    assert {item["code"] for item in errors} == {"validation_error"}


@pytest.mark.parametrize("value", ["not-a-uuid", PRESET_ID.replace("-", "")])
def test_rejects_invalid_preset_uuid(value):
    assert rejected({**VALID, "pipeline_preset_id": value}) == [
        {
            "code": "validation_error",
            "message": "Field must match format 'uuid'.",
            "field": "pipeline_preset_id",
            "trace_id": None,
        }
    ]


def test_accumulates_errors_like_the_node_version():
    errors = rejected({**VALID, "topic": " ", "persona_id": "x"})

    assert [(item["field"], item["message"]) for item in errors] == [
        ("persona_id", "Field must match format 'uuid'."),
        ("persona_id", "must be null"),
        ("persona_id", "must match a schema in anyOf"),
        ("topic", "must NOT have fewer than 1 characters"),
        ("topic", 'must match pattern "\\S"'),
    ]
