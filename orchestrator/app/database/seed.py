import json
from pathlib import Path
from typing import Any

from psycopg import AsyncConnection

from app.config import Settings
from app.database.connection import connect
from app.database.constants import CONTENT_REVIEW_V1_PRESET_ID
from app.database.ollama import embed_text
from app.database.password import hash_password, verify_password

PRESET_NAME = "content_review_v1"
DOCUMENTS_FILE = Path(__file__).resolve().parent / "seed_documents.json"


def build_content_review_preset(content_queue: str, review_queue: str) -> dict[str, Any]:
    return {
        "version": "v1",
        "steps": [
            {
                "name": name,
                "agent": name,
                "queue": queue,
                "timeout_ms": 300_000,
                "max_retries": 3,
            }
            for name, queue in (("content", content_queue), ("review", review_queue))
        ],
    }


def load_seed_documents() -> list[dict[str, Any]]:
    return json.loads(DOCUMENTS_FILE.read_text(encoding="utf-8"))


async def run_seed(settings: Settings) -> None:
    connection = await connect(settings.database_url)
    try:
        admin_id = await _upsert_admin(connection, settings)
        await _upsert_preset(connection, settings)
        await _upsert_documents(connection, admin_id, settings)
    finally:
        await connection.close()


async def _upsert_admin(connection: AsyncConnection, settings: Settings) -> str:
    email = settings.auth_bootstrap_admin_email.strip().lower()
    password = settings.auth_bootstrap_admin_password
    cursor = await connection.execute(
        "SELECT id, email, password_hash FROM users WHERE lower(email) = %s LIMIT 1",
        (email,),
    )
    row = await cursor.fetchone()

    if row:
        if not verify_password(password, row["password_hash"]) or row["email"] != email:
            await connection.execute(
                "UPDATE users SET email = %s, password_hash = %s WHERE id = %s",
                (email, hash_password(password), row["id"]),
            )
        return row["id"]

    cursor = await connection.execute(
        "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING id",
        (email, hash_password(password)),
    )
    inserted = await cursor.fetchone()
    return inserted["id"]


async def _upsert_preset(connection: AsyncConnection, settings: Settings) -> None:
    definition = build_content_review_preset(
        settings.content_rpc_queue, settings.review_rpc_queue
    )
    await connection.execute(
        """
        INSERT INTO pipeline_presets (id, user_id, name, steps, is_active)
        VALUES (%s, NULL, %s, %s::jsonb, TRUE)
        ON CONFLICT (id) DO UPDATE
        SET user_id = NULL,
            name = EXCLUDED.name,
            steps = EXCLUDED.steps,
            is_active = EXCLUDED.is_active
        """,
        (CONTENT_REVIEW_V1_PRESET_ID, PRESET_NAME, json.dumps(definition)),
    )


async def _upsert_documents(
    connection: AsyncConnection, admin_id: str, settings: Settings
) -> None:
    for document in load_seed_documents():
        embedding = await embed_text(
            settings.ollama_base_url, settings.ollama_embed_model, document["content"]
        )
        if len(embedding) != settings.embedding_dim:
            raise RuntimeError(
                f"Document {document['id']} embedding dimension mismatch. "
                f"Expected {settings.embedding_dim}, received {len(embedding)}."
            )

        await connection.execute(
            """
            INSERT INTO rag_documents (
              id, user_id, doc_type, platform, structure,
              tags, source, content, metadata, embedding
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector)
            ON CONFLICT (id) DO UPDATE
            SET user_id = EXCLUDED.user_id,
                doc_type = EXCLUDED.doc_type,
                platform = EXCLUDED.platform,
                structure = EXCLUDED.structure,
                tags = EXCLUDED.tags,
                source = EXCLUDED.source,
                content = EXCLUDED.content,
                metadata = EXCLUDED.metadata,
                embedding = EXCLUDED.embedding
            """,
            (
                document["id"],
                admin_id,
                document["doc_type"],
                document["platform"],
                document["structure"],
                document["tags"],
                document["source"],
                document["content"],
                json.dumps(document["metadata"]),
                "[" + ",".join(repr(float(value)) for value in embedding) + "]",
            ),
        )
