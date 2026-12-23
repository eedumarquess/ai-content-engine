from __future__ import annotations

import unittest
from contextlib import asynccontextmanager
from uuid import uuid4

from psycopg.types.json import Jsonb

from shared.schemas import LlmTraceRecord
from shared.tracing import TraceWriter


class FakeCursor:
    def __init__(self) -> None:
        self.payload: dict | None = None

    async def execute(self, _sql: str, payload: dict) -> None:
        self.payload = payload

    async def fetchone(self) -> dict:
        return {
            "generation_id": self.payload["generation_id"],
            "total_tokens_in": 0,
            "total_tokens_out": 0,
            "total_cost_usd": 0,
        }


class FakeConnection:
    def __init__(self) -> None:
        self.cursor_instance = FakeCursor()

    @asynccontextmanager
    async def transaction(self):
        yield

    @asynccontextmanager
    async def cursor(self, **_kwargs):
        yield self.cursor_instance

    async def close(self) -> None:
        pass


class TraceWriterTests(unittest.IsolatedAsyncioTestCase):
    async def test_wraps_jsonb_columns_for_psycopg(self) -> None:
        connection = FakeConnection()

        async def connect():
            return connection

        writer = TraceWriter(database_url="unused", connection_factory=connect)
        await writer.write(
            LlmTraceRecord(
                generation_id=uuid4(),
                step_name="content",
                agent_name="content",
                provider="ollama",
                model="qwen2.5:7b",
                prompt_version="v1",
                prompt_text="prompt",
                output_json={"ok": True},
            )
        )

        payload = connection.cursor_instance.payload
        self.assertIsInstance(payload["retrieved_docs_preview"], Jsonb)
        self.assertIsInstance(payload["output_json"], Jsonb)
        self.assertIsNone(payload["error_json"])


if __name__ == "__main__":
    unittest.main()
