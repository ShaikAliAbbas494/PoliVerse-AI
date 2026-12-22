"""Shared helpers for the database scripts."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import create_engine, pool, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.migration_safety import MigrationSafetyError, postgres_identity, server_identity  # noqa: E402

load_dotenv(BACKEND_DIR / ".env")


def url_from_env(variable: str):
    """
    Database URL taken from an environment variable, never from the
    command line (which would expose it in shell history).
    """
    value = os.getenv(variable)
    if not value:
        sys.exit(f"Environment variable {variable} is not set.")
    return value


def database_name(url) -> str:
    return make_url(url).database or ""


def checked_url(url):
    """
    PostgreSQL URLs must pass the URL rules (no query parameter or
    libpq variable that redirects the connection). SQLite is for tests.
    """
    url = make_url(url)
    if url.get_backend_name() != "sqlite":
        postgres_identity(url)
    return url


@contextmanager
def read_only_connection(url):
    """
    A connection whose transaction is REPEATABLE READ, READ ONLY on
    PostgreSQL: any write is rejected by the server and every query
    sees one consistent snapshot. Refuses if the server reports a
    different database than the URL names. Rolled back at the end.
    """
    url = checked_url(url)
    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            if connection.dialect.name == "postgresql":
                connection.execute(text(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                ))
                if server_identity(connection)["database"] != url.database:
                    raise MigrationSafetyError(
                        "The server reports a different database than the URL names."
                    )
            try:
                yield connection
            finally:
                connection.rollback()
    finally:
        engine.dispose()
