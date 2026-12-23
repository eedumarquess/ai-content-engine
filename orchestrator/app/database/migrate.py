import hashlib
from pathlib import Path

from psycopg import AsyncConnection

from app.database.connection import connect
from app.database.constants import (
    DATABASE_BOOTSTRAP_LOCK_KEY,
    DATABASE_BOOTSTRAP_LOCK_NAMESPACE,
    SCHEMA_MIGRATIONS_TABLE,
)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
REQUIRED_EXTENSIONS = ["vector", "pgcrypto"]


def render_migration(filename: str, embedding_dim: int) -> str:
    # read_text normaliza CRLF, então o checksum não depende do checkout.
    template = (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")
    return template.replace("{embedding_dim}", str(embedding_dim))


def checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def list_migrations() -> list[str]:
    return sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql"))


async def run_migrations(database_url: str, embedding_dim: int) -> None:
    connection = await connect(database_url)
    try:
        await _assert_required_extensions(connection)
        await connection.execute(
            "SELECT pg_advisory_lock(%s, %s)",
            (DATABASE_BOOTSTRAP_LOCK_NAMESPACE, DATABASE_BOOTSTRAP_LOCK_KEY),
        )
        await connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA_MIGRATIONS_TABLE} (
              filename TEXT PRIMARY KEY,
              checksum TEXT NOT NULL,
              applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        cursor = await connection.execute(
            f"SELECT filename, checksum FROM {SCHEMA_MIGRATIONS_TABLE}"
        )
        applied = {row["filename"]: row["checksum"] for row in await cursor.fetchall()}

        for filename in list_migrations():
            sql = render_migration(filename, embedding_dim)
            current = checksum(sql)
            if filename in applied:
                if applied[filename] != current:
                    raise RuntimeError(
                        f"Migration {filename} checksum mismatch. "
                        f"Expected {applied[filename]}, received {current}."
                    )
                continue

            async with connection.transaction():
                await connection.execute(sql)
                await connection.execute(
                    f"INSERT INTO {SCHEMA_MIGRATIONS_TABLE} (filename, checksum) "
                    "VALUES (%s, %s)",
                    (filename, current),
                )
    finally:
        # Fechar a sessão libera o advisory lock.
        await connection.close()


async def _assert_required_extensions(connection: AsyncConnection) -> None:
    cursor = await connection.execute(
        "SELECT extname FROM pg_extension WHERE extname = ANY(%s::text[])",
        (REQUIRED_EXTENSIONS,),
    )
    available = {row["extname"] for row in await cursor.fetchall()}
    missing = [name for name in REQUIRED_EXTENSIONS if name not in available]
    if missing:
        raise RuntimeError(f"Missing required Postgres extensions: {', '.join(missing)}.")
