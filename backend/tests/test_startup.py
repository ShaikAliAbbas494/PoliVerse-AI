"""
API startup lifecycle (main.py lifespan).

main.py no longer creates tables. At startup (never at import) it runs
app.migration_status.warn_if_database_behind(engine), which only READS
the Alembic version, logs a warning when the database is behind / not
under Alembic / unreadable, and never stops the API.

The real main.app is started through the ASGI lifespan protocol in a
subprocess where:
* PostgreSQL connections are blocked (psycopg raises) and counted,
* MetaData.create_all is recorded, never executed,
* the YouTube client and the transformer model are stubbed,
* main.engine is pointed at a temporary SQLite file prepared by Alembic.
Nothing here touches backend/.env's database, PostgreSQL or the network.
"""

import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import event, text

from app.migration_status import migration_heads, warn_if_database_behind

from .migration_helpers import (
    BACKEND,
    NEWS_TABLES,
    YOUTUBE_TABLES,
    create_live_schema,
    sqlite_engine,
    stamp,
    tables,
    upgrade,
    youtube_rows,
)

STARTUP = r'''
import asyncio, json, logging, sys, types

import psycopg
attempts = []
def _blocked(*args, **kwargs):
    attempts.append(1)
    raise RuntimeError("database connection attempted")
psycopg.connect = _blocked
psycopg.Connection.connect = classmethod(lambda cls, *a, **k: _blocked())

transformers = types.ModuleType("transformers")
transformers.pipeline = lambda *a, **k: (lambda *x, **y: [])
sys.modules["transformers"] = transformers
discovery = types.ModuleType("googleapiclient.discovery")
discovery.build = lambda *a, **k: object()
sys.modules.setdefault("googleapiclient", types.ModuleType("googleapiclient"))
sys.modules["googleapiclient.discovery"] = discovery
errors = types.ModuleType("googleapiclient.errors")
errors.HttpError = type("HttpError", (Exception,), {})
sys.modules["googleapiclient.errors"] = errors

from sqlalchemy import create_engine, event
from sqlalchemy.sql.schema import MetaData
created = []
MetaData.create_all = lambda self, *a, **k: created.append(sorted(self.tables))

records = []
class Collect(logging.Handler):
    def emit(self, record):
        records.append([record.name, record.levelname, record.getMessage()])
for name in ("poliverse.migrations", "uvicorn.error"):
    logging.getLogger(name).addHandler(Collect())
    logging.getLogger(name).setLevel(logging.INFO)

import main
import_connections = len(attempts)

target = sys.argv[1]
statements = []
if target != "unreachable":                       # else: keep main's (blocked) PostgreSQL engine
    engine = create_engine(f"sqlite:///{target}")
    event.listen(engine, "before_cursor_execute",
                 lambda conn, cur, stmt, *a: statements.append(stmt))
    main.engine = engine

async def run_lifespan():
    messages = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
    sent = []
    async def receive():
        return messages.pop(0)
    async def send(message):
        sent.append(message["type"])
    await main.app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
    return sent

sent = asyncio.run(run_lifespan())
from app.database import Base
print(json.dumps({
    "sent": sent,
    "status": {k: list(v) if isinstance(v, tuple) else v
               for k, v in main.app.state.migration_status.items()},
    "import_connections": import_connections,
    "connections": len(attempts),
    "created": created,
    "statements": statements,
    "logs": records,
    "registered": sorted(Base.metadata.tables),
    "paths": sorted(main.app.openapi()["paths"]) + sorted({getattr(r, "path", "") or "" for r in main.app.routes}),
}))
'''


def start_api(target) -> dict:
    env = dict(os.environ)
    env["DATABASE_URL"] = "postgresql+psycopg://nobody@127.0.0.1:1/blocked_startup_check"
    env["YOUTUBE_API_KEY"] = "not-used"
    env["PYTHONPATH"] = str(BACKEND)
    env.pop("GNEWS_API_KEY", None)
    result = subprocess.run([sys.executable, "-c", STARTUP, str(target)], cwd=str(BACKEND), env=env,
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def warnings(report):
    return [msg for name, level, msg in report["logs"] if level == "WARNING"]


def info_lines(report):
    return [msg for name, level, msg in report["logs"] if level == "INFO"]


def assert_startup_ok(report):
    assert report["sent"] == ["lifespan.startup.complete", "lifespan.shutdown.complete"]
    assert report["created"] == []                     # never creates tables
    assert report["import_connections"] == 0           # importing main never connects
    assert not set(report["registered"]) & set(NEWS_TABLES)
    assert not any(path.startswith("/news") for path in report["paths"])
    for path in ("/", "/status", "/db-test", "/compare"):
        assert path in report["paths"]
    for statement in report["statements"]:             # read-only
        assert statement.lstrip().upper().startswith(("SELECT", "PRAGMA")), statement


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "startup.db"


def prepared(path, setup):
    engine = sqlite_engine(path)
    try:
        setup(engine)
        return tables(engine), (youtube_rows(engine) if set(YOUTUBE_TABLES) <= tables(engine) else None)
    finally:
        engine.dispose()


def after(path):
    engine = sqlite_engine(path)
    try:
        return tables(engine), (youtube_rows(engine) if set(YOUTUBE_TABLES) <= tables(engine) else None)
    finally:
        engine.dispose()


# -----------------------------------------
# STARTUP STATES
# -----------------------------------------

def test_up_to_date_database_starts_quietly(db_path):
    before = prepared(db_path, lambda e: upgrade(e, "head"))
    report = start_api(db_path)
    assert_startup_ok(report)
    assert report["status"]["state"] == "up_to_date"
    assert report["status"]["current"] == list(migration_heads())
    assert warnings(report) == []
    assert any("Database migration status: up_to_date" in line for line in info_lines(report))
    assert after(db_path) == before


def test_database_behind_head_warns_and_creates_nothing(db_path):
    def setup(engine):
        create_live_schema(engine, seed=True)
        stamp(engine, "0001_youtube_baseline")          # like production today

    before = prepared(db_path, setup)
    report = start_api(db_path)
    assert_startup_ok(report)
    assert report["status"]["state"] == "behind"
    assert report["status"]["current"] == ["0001_youtube_baseline"]
    assert any("behind the migrations" in w and "Runbook A, Step 6" in w for w in warnings(report))
    assert not any("upgrade head" in w for w in warnings(report))
    tables_after, rows_after = after(db_path)
    assert (tables_after, rows_after) == before         # YouTube rows unchanged
    assert not tables_after & set(NEWS_TABLES)          # News tables NOT created


def test_unversioned_database_warns_and_creates_nothing(db_path):
    before = prepared(db_path, lambda e: create_live_schema(e, seed=True))
    report = start_api(db_path)
    assert_startup_ok(report)
    assert report["status"]["state"] == "unversioned"
    assert any("not under Alembic version control" in w for w in warnings(report))
    assert after(db_path) == before
    assert "alembic_version" not in after(db_path)[0]


def test_empty_database_is_not_built_at_startup(db_path):
    prepared(db_path, lambda e: None)
    report = start_api(db_path)
    assert_startup_ok(report)
    assert report["status"]["state"] == "unversioned"
    assert after(db_path)[0] == set()                   # formerly: YouTube tables appeared here


def test_unknown_revision_warns(db_path):
    def setup(engine):
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(text("INSERT INTO alembic_version VALUES ('9999_from_the_future')"))

    before = prepared(db_path, setup)
    report = start_api(db_path)
    assert_startup_ok(report)
    assert report["status"]["state"] == "unknown_revision"
    assert any("unknown migration revision" in w for w in warnings(report))
    assert after(db_path) == before


def test_unreachable_database_still_starts():
    report = start_api("unreachable")
    assert_startup_ok(report)
    assert report["status"]["state"] == "error"
    assert report["connections"] >= 1                   # tried at startup (blocked), not at import
    assert any("Could not check the database migration version" in w for w in warnings(report))
    assert any("Database migration status: error" in line for line in info_lines(report))
    assert not any("nobody" in line or "127.0.0.1" in line for _, _, line in report["logs"])


# -----------------------------------------
# THE "BEHIND" WARNING POINTS TO THE PROTECTED PROCEDURE
# -----------------------------------------

def test_behind_warning_names_the_runbook_and_the_exact_revision(tmp_path, caplog):
    """
    On the protected database `alembic upgrade head` is refused: the
    runbook pins the revision. The warning must not recommend `upgrade
    head`; it must point to docs/database.md Runbook A Step 6 and name
    the exact revision and the approval arguments.
    """
    import logging

    engine = sqlite_engine(tmp_path / "behind.db")
    try:
        create_live_schema(engine, seed=True)
        stamp(engine, "0001_youtube_baseline")
        with caplog.at_level(logging.WARNING, logger="poliverse.migrations"):
            status = warn_if_database_behind(engine)
    finally:
        engine.dispose()

    assert status["state"] == "behind"
    messages = [r.getMessage() for r in caplog.records if r.name == "poliverse.migrations"]
    assert len(messages) == 1
    message = messages[0]
    head = ",".join(migration_heads())
    assert "upgrade head" not in message
    assert "never use `head` as the target" in message
    assert "docs/database.md, Runbook A, Step 6" in message
    assert f"upgrade to the exact revision {head}" in message
    for argument in ("-x approve_production", "-x approve_revision", "-x backup_manifest"):
        assert argument in message
    assert "fresh backup" in message and "stop the API" in message
    # the documented step exists and uses the same pinned form
    docs = (BACKEND.parent / "docs" / "database.md").read_text(encoding="utf-8")
    assert "### A. Existing database (`poliverse_ai`)" in docs
    assert "6. **Upgrade**" in docs and f"-x approve_revision={head}" in docs
    assert f"upgrade {head}" in docs


# -----------------------------------------
# THE CHECK ITSELF IS READ-ONLY (in process)
# -----------------------------------------

@pytest.mark.parametrize("setup", ["empty", "baseline", "head"])
def test_migration_status_check_is_read_only(tmp_path, setup):
    engine = sqlite_engine(tmp_path / "ro.db")
    if setup == "baseline":
        create_live_schema(engine, seed=True)
        stamp(engine, "0001_youtube_baseline")
    elif setup == "head":
        upgrade(engine, "head")
    before = tables(engine)
    statements = []
    event.listen(engine, "before_cursor_execute", lambda conn, cur, stmt, *a: statements.append(stmt))
    try:
        warn_if_database_behind(engine)
        assert statements, "the check should read the version"
        for statement in statements:
            # BEGIN is issued by the test helper's transactional SQLite engine.
            assert statement.strip().upper() == "BEGIN" or                 statement.lstrip().upper().startswith(("SELECT", "PRAGMA")), statement
        assert tables(engine) == before
    finally:
        engine.dispose()
