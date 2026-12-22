"""
Startup check: is the database at the Alembic migration head?

warn_if_database_behind(engine) logs a clear WARNING when the
database is behind (or not under Alembic yet) and NEVER raises, so
the API keeps starting. It only reads the alembic_version table.

Called from main.py's FastAPI lifespan (at startup, never at import).
It replaced the automatic table creation that main.py used to do:
tables now come only from Alembic migrations (docs/database.md).
"""

import logging
import os

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory


logger = logging.getLogger("poliverse.migrations")

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def migration_heads(backend_dir: str = BACKEND_DIR) -> tuple:
    return tuple(sorted(ScriptDirectory.from_config(_config(backend_dir)).get_heads()))


def migration_status(engine, backend_dir: str = BACKEND_DIR) -> dict:
    """
    {"state": "up_to_date" | "behind" | "unversioned" | "unknown_revision",
     "current": (...), "head": (...)}
    """
    script = ScriptDirectory.from_config(_config(backend_dir))
    heads = tuple(sorted(script.get_heads()))

    with engine.connect() as connection:
        current = tuple(sorted(MigrationContext.configure(connection).get_current_heads()))

    if not current:
        state = "unversioned"
    elif current == heads:
        state = "up_to_date"
    else:
        known = {rev.revision for rev in script.walk_revisions()}
        state = "behind" if set(current) <= known else "unknown_revision"

    return {"state": state, "current": current, "head": heads}


def _config(backend_dir):
    config = Config(os.path.join(backend_dir, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
    return config


def warn_if_database_behind(engine, backend_dir: str = BACKEND_DIR) -> dict:
    """Log a warning when the schema is not at head. Never raises."""
    try:
        status = migration_status(engine, backend_dir)
    except Exception as error:  # startup must continue
        logger.warning(
            "Could not check the database migration version (%s). "
            "The API is starting anyway.", error.__class__.__name__,
        )
        return {"state": "error"}

    state = status["state"]
    if state == "unversioned":
        logger.warning(
            "Database is not under Alembic version control. Back it up "
            "and follow docs/database.md before using News features."
        )
    elif state == "behind":
        logger.warning(
            "Database schema is behind the migrations (current %s, head %s). "
            "Follow the protected migration procedure in docs/database.md, "
            "Runbook A, Step 6: stop the API, make and verify a fresh backup, "
            "then upgrade to the exact revision %s with its approval arguments "
            "(-x approve_production, -x approve_revision, -x backup_manifest); "
            "never use `head` as the target. The API is starting anyway.",
            ",".join(status["current"]), ",".join(status["head"]), ",".join(status["head"]),
        )
    elif state == "unknown_revision":
        logger.warning(
            "Database is at an unknown migration revision (%s). "
            "The API is starting anyway.", ",".join(status["current"]),
        )
    return status
