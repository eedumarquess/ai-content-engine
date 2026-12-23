from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.string import TextLoader


async def configure_connection(connection: AsyncConnection) -> None:
    # UUIDs voltam como texto, como na API e nas mensagens das filas.
    connection.adapters.register_loader("uuid", TextLoader)
    connection.row_factory = dict_row


async def connect(database_url: str) -> AsyncConnection:
    connection = await AsyncConnection.connect(database_url, autocommit=True)
    await configure_connection(connection)
    return connection
