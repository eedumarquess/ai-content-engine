from psycopg import AsyncConnection

from app.config import Settings
from app.database.connection import connect
from app.database.constants import (
    CONTENT_REVIEW_V1_PRESET_ID,
    SEEDED_RAG_DOCUMENT_IDS,
    SYNTHETIC_OTHER_USER_ID,
)

REQUIRED_RELATIONS = [
    "schema_migrations",
    "users",
    "pipeline_presets",
    "generations",
    "generation_steps",
    "rag_documents",
    "llm_traces",
    "generation_costs",
    "performance_events",
]

REQUIRED_INDEXES = [
    "users_email_lower_unique_idx",
    "rag_documents_type_idx",
    "rag_documents_user_idx",
    "rag_documents_platform_idx",
    "rag_documents_tags_gin_idx",
    "rag_documents_embedding_idx",
    "generations_user_created_at_idx",
    "generation_steps_generation_idx",
    "llm_traces_generation_idx",
    "performance_events_user_created_at_idx",
    "performance_events_platform_created_at_idx",
]


async def run_verification(settings: Settings) -> None:
    connection = await connect(settings.database_url)
    try:
        await _assert_exists(connection, "relation", REQUIRED_RELATIONS)
        await _assert_exists(connection, "index", REQUIRED_INDEXES)
        await _assert_seeded_data(connection, settings)
    finally:
        await connection.close()


async def _assert_exists(connection: AsyncConnection, kind: str, names: list[str]) -> None:
    for name in names:
        cursor = await connection.execute(
            "SELECT to_regclass(%s) IS NOT NULL AS found", (f"public.{name}",)
        )
        if not (await cursor.fetchone())["found"]:
            raise RuntimeError(f"Missing required {kind} public.{name}.")


async def _count(connection: AsyncConnection, sql: str, params: tuple) -> int:
    cursor = await connection.execute(sql, params)
    return (await cursor.fetchone())["count"]


async def _assert_seeded_data(connection: AsyncConnection, settings: Settings) -> None:
    email = settings.auth_bootstrap_admin_email.strip().lower()
    cursor = await connection.execute(
        "SELECT id FROM users WHERE lower(email) = %s LIMIT 1", (email,)
    )
    admin = await cursor.fetchone()
    if not admin:
        raise RuntimeError(f"Bootstrap admin user {email} was not seeded.")

    preset_sql = """
        SELECT COUNT(*) AS count FROM pipeline_presets
        WHERE id = %s AND is_active = TRUE AND (user_id IS NULL OR user_id = %s)
    """
    for user_id, label in ((admin["id"], "the admin user"), (SYNTHETIC_OTHER_USER_ID, "a different user")):
        if await _count(connection, preset_sql, (CONTENT_REVIEW_V1_PRESET_ID, user_id)) != 1:
            raise RuntimeError(f"Seeded pipeline preset is not visible to {label}.")

    cursor = await connection.execute(
        """
        SELECT id, user_id, vector_dims(embedding) AS dimension
        FROM rag_documents
        WHERE id = ANY(%s::uuid[])
        ORDER BY id
        """,
        (SEEDED_RAG_DOCUMENT_IDS,),
    )
    rows = await cursor.fetchall()
    if len(rows) != len(SEEDED_RAG_DOCUMENT_IDS):
        raise RuntimeError("One or more seeded rag documents are missing.")

    for row in rows:
        if row["user_id"] != admin["id"]:
            raise RuntimeError(
                f"Seeded rag document {row['id']} is not owned by the bootstrap admin."
            )
        if row["dimension"] != settings.embedding_dim:
            raise RuntimeError(
                f"Seeded rag document {row['id']} has dimension {row['dimension']}, "
                f"expected {settings.embedding_dim}."
            )

    visible = await _count(
        connection,
        """
        SELECT COUNT(*) AS count FROM rag_documents
        WHERE id = ANY(%s::uuid[]) AND (user_id IS NULL OR user_id = %s)
        """,
        (SEEDED_RAG_DOCUMENT_IDS, SYNTHETIC_OTHER_USER_ID),
    )
    if visible != 0:
        raise RuntimeError(
            "Seeded persona/knowledge documents should not be visible to a different user."
        )
