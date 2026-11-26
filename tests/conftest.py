"""Pytest fixtures for spinning up an in-memory simulated MySQL server."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest_asyncio
from mysql_mimic import MysqlServer

from tests.mock_mysql import DEFAULT_DATABASE, InMemoryDatabaseStore, InMemoryMySQLSession


@dataclass(frozen=True, slots=True)
class MySQLConnectionParams:
    """Connection parameters for the in-memory MySQL server."""

    host: str
    port: int
    user: str
    password: str
    database: str

    def as_pymysql_kwargs(self) -> dict[str, str | int]:
        """Return a dictionary ready to unpack into pymysql.connect()."""
        return {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "database": self.database,
        }


@pytest_asyncio.fixture
async def mysql_server() -> AsyncIterator[MySQLConnectionParams]:
    """Start a MysqlServer on a random free port and shut it down after each test."""
    store = InMemoryDatabaseStore(initial_database=DEFAULT_DATABASE)
    server = MysqlServer(
        session_factory=lambda: InMemoryMySQLSession(
            store=store,
            default_database=DEFAULT_DATABASE,
        ),
    )
    await server.start_server(host="127.0.0.1", port=0)

    sockets = server.sockets()
    assert sockets, "In-memory MySQL server did not bind any listening socket"
    host, port = sockets[0].getsockname()[:2]

    try:
        yield MySQLConnectionParams(
            host=str(host),
            port=int(port),
            user="root",
            password="",
            database=DEFAULT_DATABASE,
        )
    finally:
        server.close()
        await server.wait_closed()
