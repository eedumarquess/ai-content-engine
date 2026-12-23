import asyncio
import base64
import binascii
from typing import Any

from psycopg_pool import AsyncConnectionPool

from app.database.password import verify_password
from app.errors import ApiErrorsException, api_error


class AuthService:
    def __init__(self, *, pool: AsyncConnectionPool | Any, realm: str) -> None:
        self._pool = pool
        self._realm = realm

    async def authenticate(self, authorization: str | None) -> dict[str, str]:
        credentials = parse_basic_credentials(authorization)
        if credentials is None:
            raise self._error()

        email = credentials[0].strip().lower()
        password = credentials[1]
        if not email or not password:
            raise self._error()

        user = await self._find_user(email)
        # O scrypt bloquearia o event loop.
        if not user or not await asyncio.to_thread(
            verify_password, password, user["password_hash"]
        ):
            raise self._error()
        return {"id": user["id"], "email": user["email"]}

    async def _find_user(self, email: str) -> dict[str, Any] | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT id, email, password_hash FROM users WHERE lower(email) = %s LIMIT 1",
                (email,),
            )
            return await cursor.fetchone()

    def _error(self) -> ApiErrorsException:
        return ApiErrorsException(
            401,
            [api_error("authentication_failed", "Invalid basic authentication credentials.")],
            headers={"WWW-Authenticate": f'Basic realm="{self._realm}"'},
        )


def parse_basic_credentials(header: str | None) -> tuple[str, str] | None:
    if not header:
        return None
    parts = header.split(" ")
    if len(parts) < 2 or parts[0].lower() != "basic" or not parts[1]:
        return None
    try:
        decoded = base64.b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode(
            "utf-8", errors="replace"
        )
    except (binascii.Error, ValueError):
        return None
    username, separator, password = decoded.partition(":")
    return (username, password) if separator else None
