import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from app.database.ollama import to_vector_literal
from app.presets import is_pipeline_preset_definition

GENERATION_COLUMNS = """
    id, user_id, pipeline_preset_id, topic, platform, format, pipeline,
    schema_version, status, result_json, error_json,
    created_at, started_at, completed_at
"""

STEP_COLUMNS = """
    id, generation_id, step_name, status, attempt_count, input_json,
    output_json, error_json, reply_metadata, started_at, finished_at
"""


class GenerationsRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[AsyncConnection]:
        async with self._pool.connection() as connection:
            yield connection

    async def create_generation(
        self, *, user_id: str, request: dict[str, Any], preset: dict[str, Any]
    ) -> str:
        definition = preset["steps"]
        async with self._pool.connection() as connection, connection.transaction():
            cursor = await connection.execute(
                """
                INSERT INTO generations (
                  user_id, pipeline_preset_id, topic, platform, format,
                  pipeline, schema_version, status
                )
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'v1', 'queued')
                RETURNING id
                """,
                (
                    user_id,
                    request["pipeline_preset_id"],
                    request["topic"],
                    request["platform"],
                    request["format"],
                    json.dumps(definition),
                ),
            )
            generation_id = (await cursor.fetchone())["id"]

            for step in definition["steps"]:
                input_json = {
                    "request": {
                        "topic": request["topic"],
                        "platform": request["platform"],
                        "format": request["format"],
                        "persona_id": request.get("persona_id"),
                    },
                    "generation": {
                        "generation_id": generation_id,
                        "pipeline_preset_id": request["pipeline_preset_id"],
                        "user_id": user_id,
                        "pipeline": [item["name"] for item in definition["steps"]],
                        "schema_version": "v1",
                    },
                    "document": None,
                }
                await connection.execute(
                    """
                    INSERT INTO generation_steps (
                      generation_id, step_name, status, attempt_count,
                      input_json, reply_metadata
                    )
                    VALUES (%s, %s, 'queued', 0, %s::jsonb, '{}'::jsonb)
                    ON CONFLICT (generation_id, step_name) DO NOTHING
                    """,
                    (generation_id, step["name"], json.dumps(input_json)),
                )
        return generation_id

    async def find_generation_for_user(
        self, generation_id: str, user_id: str
    ) -> dict[str, Any] | None:
        async with self._pool.connection() as connection:
            return await self._find(
                connection, "id = %s AND user_id = %s", (generation_id, user_id)
            )

    async def list_generations_for_user(
        self, user_id: str, *, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, topic, platform, format, status, created_at
                FROM generations
                WHERE user_id = %s
                ORDER BY created_at DESC, id
                LIMIT %s OFFSET %s
                """,
                (user_id, limit, offset),
            )
            return await cursor.fetchall()

    async def find_activity(
        self, generation_id: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Chamadas ao modelo e medições de desempenho de uma geração."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT step_name, model, prompt_version, prompt_text,
                       retrieved_docs_preview, tokens_in, tokens_out, latency_ms,
                       error_json, created_at
                FROM llm_traces WHERE generation_id = %s ORDER BY created_at
                """,
                (generation_id,),
            )
            calls = await cursor.fetchall()
            cursor = await connection.execute(
                """
                SELECT metrics, created_at FROM performance_events
                WHERE generation_id = %s ORDER BY created_at DESC
                """,
                (generation_id,),
            )
            return calls, await cursor.fetchall()

    async def delete_finished_generation(
        self, generation_id: str, user_id: str
    ) -> str | None:
        """Apaga a geração e o desempenho dela, que senão continuaria no RAG.

        Devolve o status encontrado; só apaga se ela já terminou.
        """
        async with self._pool.connection() as connection, connection.transaction():
            cursor = await connection.execute(
                "SELECT status FROM generations WHERE id = %s AND user_id = %s FOR UPDATE",
                (generation_id, user_id),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            if row["status"] in ("completed", "failed"):
                await connection.execute(
                    """
                    DELETE FROM rag_documents
                    WHERE user_id = %s AND doc_type = 'performance'
                      AND metadata->>'generation_id' = %s
                    """,
                    (user_id, generation_id),
                )
                await connection.execute(
                    "DELETE FROM performance_events WHERE generation_id = %s", (generation_id,)
                )
                await connection.execute(
                    "DELETE FROM generations WHERE id = %s", (generation_id,)
                )
            return row["status"]

    async def find_generation_by_id(
        self, connection: AsyncConnection, generation_id: str
    ) -> dict[str, Any] | None:
        # Recebe a conexão de quem chama: o pipeline já segura uma pelo lock.
        return await self._find(connection, "id = %s", (generation_id,))

    async def _find(
        self, connection: AsyncConnection, where: str, params: tuple
    ) -> dict[str, Any] | None:
        cursor = await connection.execute(
            f"SELECT {GENERATION_COLUMNS} FROM generations WHERE {where} LIMIT 1", params
        )
        generation = await cursor.fetchone()
        if not generation:
            return None

        cursor = await connection.execute(
            f"SELECT {STEP_COLUMNS} FROM generation_steps "
            "WHERE generation_id = %s ORDER BY step_name ASC",
            (generation["id"],),
        )
        return {**generation, "steps": await cursor.fetchall()}

    async def find_pending_generation_ids(self) -> list[str]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id FROM generations
                WHERE status IN ('queued', 'running') AND completed_at IS NULL
                ORDER BY created_at ASC
                """
            )
            return [row["id"] for row in await cursor.fetchall()]

    async def try_acquire_generation_lock(
        self, connection: AsyncConnection, generation_id: str
    ) -> bool:
        cursor = await connection.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS locked",
            (generation_id,),
        )
        return (await cursor.fetchone())["locked"]

    async def release_generation_lock(
        self, connection: AsyncConnection, generation_id: str
    ) -> None:
        await connection.execute(
            "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (generation_id,)
        )

    async def mark_generation_running(
        self, connection: AsyncConnection, generation_id: str
    ) -> None:
        await connection.execute(
            """
            UPDATE generations
            SET status = 'running', started_at = COALESCE(started_at, now())
            WHERE id = %s AND status IN ('queued', 'running')
            """,
            (generation_id,),
        )

    async def mark_step_running(
        self,
        connection: AsyncConnection,
        *,
        generation_id: str,
        step_name: str,
        attempt_count: int,
        input_json: dict[str, Any],
    ) -> None:
        await connection.execute(
            """
            UPDATE generation_steps
            SET status = 'running',
                attempt_count = %s,
                input_json = %s::jsonb,
                output_json = NULL,
                error_json = NULL,
                reply_metadata = '{}'::jsonb,
                started_at = now(),
                finished_at = NULL
            WHERE generation_id = %s AND step_name = %s
            """,
            (attempt_count, json.dumps(input_json), generation_id, step_name),
        )

    async def mark_step_completed(
        self,
        connection: AsyncConnection,
        *,
        generation_id: str,
        step_name: str,
        output_json: dict[str, Any],
        reply_metadata: dict[str, Any],
    ) -> None:
        await self._finish_step(
            connection, "completed", generation_id, step_name,
            output_json, None, reply_metadata,
        )

    async def mark_step_failed(
        self,
        connection: AsyncConnection,
        *,
        generation_id: str,
        step_name: str,
        output_json: dict[str, Any] | None,
        error_json: dict[str, Any],
        reply_metadata: dict[str, Any],
    ) -> None:
        await self._finish_step(
            connection, "failed", generation_id, step_name,
            output_json, error_json, reply_metadata,
        )

    async def mark_step_dlq(
        self,
        connection: AsyncConnection,
        *,
        generation_id: str,
        step_name: str,
        output_json: dict[str, Any] | None,
        error_json: dict[str, Any],
        reply_metadata: dict[str, Any],
    ) -> None:
        await self._finish_step(
            connection, "dlq", generation_id, step_name,
            output_json, error_json, reply_metadata,
        )

    async def _finish_step(
        self,
        connection: AsyncConnection,
        status: str,
        generation_id: str,
        step_name: str,
        output_json: dict[str, Any] | None,
        error_json: dict[str, Any] | None,
        reply_metadata: dict[str, Any],
    ) -> None:
        await connection.execute(
            """
            UPDATE generation_steps
            SET status = %s,
                output_json = %s::jsonb,
                error_json = %s::jsonb,
                reply_metadata = %s::jsonb,
                finished_at = now()
            WHERE generation_id = %s AND step_name = %s
            """,
            (
                status,
                _jsonb(output_json),
                _jsonb(error_json),
                json.dumps(reply_metadata),
                generation_id,
                step_name,
            ),
        )

    async def complete_generation(
        self, connection: AsyncConnection, generation_id: str, result_json: dict[str, Any]
    ) -> None:
        await connection.execute(
            """
            UPDATE generations
            SET status = 'completed', result_json = %s::jsonb,
                error_json = NULL, completed_at = now()
            WHERE id = %s
            """,
            (_jsonb(result_json), generation_id),
        )

    async def fail_generation(
        self, connection: AsyncConnection, generation_id: str, error_json: dict[str, Any]
    ) -> None:
        await connection.execute(
            """
            UPDATE generations
            SET status = 'failed', result_json = NULL,
                error_json = %s::jsonb, completed_at = now()
            WHERE id = %s
            """,
            (_jsonb(error_json), generation_id),
        )


class PipelinePresetsRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def find_active_preset_for_user(
        self, preset_id: str, user_id: str
    ) -> dict[str, Any] | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, user_id, name, steps, is_active, created_at
                FROM pipeline_presets
                WHERE id = %s AND is_active = TRUE AND (user_id IS NULL OR user_id = %s)
                LIMIT 1
                """,
                (preset_id, user_id),
            )
            row = await cursor.fetchone()

        if row and not is_pipeline_preset_definition(row["steps"]):
            raise RuntimeError(f"Pipeline preset {preset_id} has an invalid steps payload.")
        return row


class PerformanceEventsRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def insert(
        self,
        *,
        user_id: str,
        generation_id: str | None,
        platform: str,
        post_id: str | None,
        metrics: dict[str, Any],
        document: dict[str, Any],
        embedding: list[float],
    ) -> str:
        """Grava o evento e o documento de RAG dele na mesma transação."""
        async with self._pool.connection() as connection, connection.transaction():
            await self._replace_document(connection, user_id, document, embedding)
            cursor = await connection.execute(
                """
                INSERT INTO performance_events (
                  user_id, generation_id, platform, post_id, metrics
                )
                VALUES (%s, %s, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (user_id, generation_id, platform, post_id, json.dumps(metrics)),
            )
            return (await cursor.fetchone())["id"]

    async def _replace_document(
        self,
        connection: AsyncConnection,
        user_id: str,
        document: dict[str, Any],
        embedding: list[float],
    ) -> None:
        # Só a medição mais recente de um post fica no RAG; o histórico continua
        # em performance_events.
        metadata = document["metadata"]
        source = metadata["source"]
        await connection.execute(
            """
            DELETE FROM rag_documents
            WHERE user_id = %s AND doc_type = 'performance' AND platform = %s
              AND source = %s
              AND (metadata->>'post_id' = %s OR metadata->>'generation_id' = %s)
            """,
            (
                user_id,
                document["platform"],
                source,
                metadata["post_id"],
                metadata["generation_id"],
            ),
        )
        await connection.execute(
            """
            INSERT INTO rag_documents (
              user_id, doc_type, platform, tags, source, content, metadata, embedding
            )
            VALUES (%s, 'performance', %s, %s, %s, %s, %s::jsonb, %s::vector)
            """,
            (
                user_id,
                document["platform"],
                document["tags"],
                source,
                document["content"],
                json.dumps(metadata),
                to_vector_literal(embedding),
            ),
        )


def _jsonb(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value)
