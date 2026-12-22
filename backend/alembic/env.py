"""
Alembic environment for PoliVerse AI.

Connection (first match wins):
  1. config.attributes["connection"]  - a connection passed in by
     tests; .env is never consulted then.
  2. ALEMBIC_DATABASE_URL             - an explicitly chosen database,
     e.g. a disposable test database.
  3. DATABASE_URL (backend/.env)      - the application database,
     always PROTECTED.

The URL is never written to alembic.ini, logged or printed: only the
database name is shown. Safety rules: app/migration_safety.py and
docs/database.md.

Order of checks (online):
  1. URL rules and protection (describe_target), before connecting;
  2. approval and evidence (check_before_connect), before connecting;
  3. the server's own identity (check_connected_identity), first thing
     after connecting;
  4. live-state checks (check_after_connect);
  5. protected writes: the live YouTube tables and sequences must still
     equal the backup's source fingerprints (check_data_unchanged);
  6. the migrations, in the same single transaction.
Offline (--sql) runs steps 1-2 for the same operations, then writes a
warning header above the generated SQL.
"""

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Does not override variables that are already set.
load_dotenv(BACKEND_DIR / ".env")

from app.migration_safety import (  # noqa: E402
    YOUTUBE_TABLES,
    MigrationSafetyError,
    check_after_connect,
    check_before_connect,
    check_data_unchanged,
    check_connected_identity,
    classify_operation,
    describe_target,
    downgrade_allowed_to,
    live_youtube_fingerprints,
    server_identity,
)

# app.database builds the application engine from DATABASE_URL at
# import time (unchanged application code), so it must be set.
if not os.getenv("DATABASE_URL"):
    raise MigrationSafetyError(
        "DATABASE_URL is not set (backend/.env). Alembic needs it to know "
        "which database is the protected application database."
    )

from app.database import Base  # noqa: E402
from app import models  # noqa: E402,F401  (YouTube tables)
from app import news_models  # noqa: E402,F401  (News tables)


config = context.config

if config.config_file_name and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

# Result of the safety checks, read by the migrations (0002 downgrade).
SAFETY_KEY = "poliverse_safety"


def include_object(obj, name, type_, reflected, compare_to):
    """
    Autogenerate never proposes changes to the YouTube tables: the live
    schema intentionally differs from models.py (docs/database.md).
    """
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
    if table in YOUTUBE_TABLES or table == "alembic_version":
        return False
    return True


def _environment():
    proxy = getattr(context, "_proxy", None)
    return getattr(proxy, "context_opts", {}) or {}


def _x_arguments() -> dict:
    values = dict(context.get_x_argument(as_dictionary=True))
    values.update(config.attributes.get("x", {}))
    return values


def _resolve_url():
    connection = config.attributes.get("connection")
    if connection is not None:
        return connection.engine.url, "connection"
    if os.getenv("ALEMBIC_DATABASE_URL"):
        return os.environ["ALEMBIC_DATABASE_URL"], "ALEMBIC_DATABASE_URL"
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"], "DATABASE_URL"
    raise MigrationSafetyError(
        "No database configured: set ALEMBIC_DATABASE_URL or DATABASE_URL."
    )


def _configure(**kwargs):
    context.configure(
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=True,
        # One transaction for the whole command: a failed migration
        # (or safety guard) leaves nothing half-applied on PostgreSQL.
        transaction_per_migration=False,
        **kwargs,
    )


def _safety_state(target, operation, x):
    return {
        "checked": True,
        "operation": operation,
        "protected": target.protected,
        "news_downgrade_approved": (not target.protected)
        or x.get("approve_news_downgrade") == target.database,
    }


OFFLINE_WARNING = """-- =====================================================================
-- PoliVerse AI - Alembic OFFLINE SQL: {operation} on {label}
-- Generated WITHOUT a database connection. NOT checked here: the
-- server identity, the current Alembic version, the live schema, and
-- the live YouTube table and sequence fingerprints (offline SQL cannot
-- prove that the data still equals the verified backup).
-- Before running it: keep the API (and every other writer) stopped,
-- and make and verify a FRESH backup (scripts/db/verify_backup.py)
-- with the API already stopped. Then run it only on the database named
-- above, in ONE transaction:
--   psql --single-transaction -v ON_ERROR_STOP=1 -f <this file>
-- Prefer running Alembic online, which performs every check.
-- =====================================================================
"""


def _known_revisions():
    return {script.revision for script in context.script.walk_revisions()}


def run_migrations_offline(target, operation, x, destination):
    # --sql mode: prints SQL, never connects. The same approval and
    # evidence as online are required, because the SQL can be run by
    # hand.
    check_before_connect(operation, target, x, destination,
                         known_revisions=_known_revisions())
    if operation == "downgrade":
        downgrade_allowed_to(destination)

    url, _ = _resolve_url()
    buffer = config.output_buffer or sys.stdout
    if operation != "read":
        buffer.write(OFFLINE_WARNING.format(operation=operation, label=target.label))

    config.attributes[SAFETY_KEY] = _safety_state(target, operation, x)
    try:
        _configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"},
                   output_buffer=buffer)
        with context.begin_transaction():
            context.run_migrations()
    finally:
        config.attributes.pop(SAFETY_KEY, None)


def _live_digest(connection):
    from app.schema_snapshot import take_snapshot

    return take_snapshot(connection)["digest"]


def run_migrations_online(target, operation, x, destination):
    evidence = check_before_connect(operation, target, x, destination,
                                    known_revisions=_known_revisions())

    if operation == "downgrade":
        downgrade_allowed_to(destination)

    def run(connection):
        from alembic.runtime.migration import MigrationContext

        # The checks and the migration share ONE transaction: the
        # read-only checks below start it (autobegin), and it is
        # committed only after every migration step succeeded.
        owns_transaction = not connection.in_transaction()
        try:
            # Who did we really reach? Checked before anything else.
            identity = server_identity(connection)
            check_connected_identity(target, identity, os.getenv("DATABASE_URL"))

            heads = MigrationContext.configure(connection).get_current_heads()
            digest = (
                _live_digest(connection)
                if target.protected and operation == "stamp"
                else None
            )
            check_after_connect(operation, target, evidence, heads, digest, identity)

            # Last check, immediately before the migrations run: the
            # verified backup must still hold exactly the live data.
            if target.protected and operation in ("stamp", "upgrade", "downgrade"):
                check_data_unchanged(evidence["manifest"], live_youtube_fingerprints(connection))

            config.attributes[SAFETY_KEY] = _safety_state(target, operation, x)

            transactional = (
                {"transactional_ddl": True}
                if connection.dialect.name == "sqlite"
                else {}
            )
            _configure(connection=connection, **transactional)
            with context.begin_transaction():
                context.run_migrations()
        except BaseException:
            if owns_transaction and connection.in_transaction():
                connection.rollback()
            raise
        else:
            if owns_transaction and connection.in_transaction():
                connection.commit()
        finally:
            config.attributes.pop(SAFETY_KEY, None)

    connection = config.attributes.get("connection")
    if connection is not None:
        run(connection)
        return

    url, _ = _resolve_url()
    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            run(connection)
    finally:
        engine.dispose()


def main():
    options = _environment()
    operation = classify_operation(options.get("fn"))
    destination = options.get("destination_rev")
    x = _x_arguments()

    url, source = _resolve_url()
    target = describe_target(url, app_url=os.getenv("DATABASE_URL"), source=source)

    if source != "connection":
        # A SQL comment in offline mode, so redirected output stays valid SQL.
        prefix = "-- " if context.is_offline_mode() else ""
        config.print_stdout(f"{prefix}Alembic target: {target.label}")

    if context.is_offline_mode():
        run_migrations_offline(target, operation, x, destination)
    else:
        run_migrations_online(target, operation, x, destination)


main()
