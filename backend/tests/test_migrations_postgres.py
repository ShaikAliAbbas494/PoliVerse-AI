"""
PostgreSQL integration tests for the migrations - OPT-IN, DISPOSABLE
DATABASE ONLY. Skipped unless both variables are set:

    MIGRATION_TEST_DATABASE_URL = postgresql+psycopg://USER:PASSWORD@localhost:5432/poliverse_migtest
    MIGRATION_TEST_CONFIRM      = poliverse_migtest      (the same database name)

Refused (test failure, nothing executed) when the database is
protected: the application database (DATABASE_URL), the same server
and database under another URL, or a name on the protected list.

Each test creates its own schema "migtest_<random>" in that database,
works only inside it (search_path) and drops only that schema.

Covers what SQLite cannot: SERIAL sequences and ownership, server
defaults as PostgreSQL stores them, transactional rollback of the
guard, partial unique index, time-zone round trip (as instants, in any
session time zone), byte-length URL check, concurrent upsert, every
schema snapshot query, data fingerprints, the connected-identity check,
a full protected stamp with evidence, and that the baseline is
object-for-object identical to the hand-written live DDL.

Comparisons across schemas remove the schema name from each row AND
from definition texts (pg_get_indexdef always qualifies the table).
"""

import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import migration_safety as ms
from app.migration_safety import (
    BASELINE_REVISION,
    NEWS_REVISION,
    MigrationSafetyError,
    describe_target,
)
from app.news_crud import save_news_analysis, upsert_article
from app.services.news_normalizer import NormalizedArticle, content_hash
from app.news_models import NewsArticle
from app.schema_snapshot import compare, take_snapshot

from .migration_helpers import NEWS_TABLES, YOUTUBE_TABLES, alembic_config

# News objects that are not named after their table (sequences appear
# under "relations" and "sequences" with only a name).
NEWS_OBJECTS = set(NEWS_TABLES) | {f"{table}_id_seq" for table in NEWS_TABLES}


URL = os.getenv("MIGRATION_TEST_DATABASE_URL")
CONFIRM = os.getenv("MIGRATION_TEST_CONFIRM")

pytestmark = pytest.mark.skipif(
    not (URL and CONFIRM),
    reason="PostgreSQL migration tests need a disposable database "
           "(MIGRATION_TEST_DATABASE_URL + MIGRATION_TEST_CONFIRM).",
)


# Reconstruction of the hand-written SQL that created the live tables
# (columns added later appear last, as in the live database).
LIVE_SCHEMA_POSTGRES = [
    """CREATE TABLE videos (
        id SERIAL PRIMARY KEY,
        youtube_video_id VARCHAR(100) UNIQUE NOT NULL,
        title TEXT,
        channel_name TEXT,
        published_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE comments (
        id SERIAL PRIMARY KEY,
        video_id INTEGER REFERENCES videos(id),
        comment_id VARCHAR(100) UNIQUE,
        author_name TEXT,
        comment_text TEXT,
        language VARCHAR(30),
        sentiment VARCHAR(20),
        likes INTEGER,
        published_at TIMESTAMP)""",
    "ALTER TABLE comments ADD COLUMN is_emoji_only BOOLEAN DEFAULT FALSE",
    """CREATE TABLE sentiments (
        id SERIAL PRIMARY KEY,
        comment_id INTEGER REFERENCES comments(id),
        prediction VARCHAR(20),
        confidence DOUBLE PRECISION,
        model_name VARCHAR(100),
        analyzed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    "ALTER TABLE sentiments ADD COLUMN stance VARCHAR(30)",
    "ALTER TABLE sentiments ADD COLUMN stance_confidence VARCHAR(20)",
    "ALTER TABLE sentiments ADD COLUMN stance_target VARCHAR(100)",
    """CREATE TABLE youtube_jobs (
        id SERIAL PRIMARY KEY,
        youtube_video_id VARCHAR(100) NOT NULL,
        youtube_url TEXT NOT NULL,
        video_title TEXT,
        channel_name TEXT,
        fetch_status VARCHAR(20) DEFAULT 'Pending',
        comments_fetched INTEGER DEFAULT 0,
        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP,
        error_message TEXT)""",
]

SEED = [
    "INSERT INTO videos (youtube_video_id, title) VALUES ('vid-a', 'A'), ('vid-b', NULL)",
    "INSERT INTO comments (video_id, comment_id, comment_text) VALUES (1, 'c1', 'KCR'), (1, 'c2', 'Congress'), (2, 'c3', 'x')",
    "INSERT INTO sentiments (comment_id, prediction, stance, stance_confidence, stance_target) VALUES "
    "(1, 'Positive', 'Support', '0.85', 'KCR'), (2, 'Negative', 'Oppose', '0.85', 'Congress')",
]


@pytest.fixture(scope="module")
def database():
    target = describe_target(URL, app_url=os.getenv("DATABASE_URL"),
                             source="MIGRATION_TEST_DATABASE_URL")
    if target.protected:
        pytest.fail(f"Refusing to test on {target.label}: {'; '.join(target.reasons)}")
    if CONFIRM != target.database:
        pytest.fail("MIGRATION_TEST_CONFIRM must equal the test database name.")
    return target.database


@pytest.fixture
def schema(database):
    name = f"migtest_{uuid.uuid4().hex[:12]}"
    admin = create_engine(URL, hide_parameters=True)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{name}"'))
    engine = create_engine(URL, hide_parameters=True,
                           connect_args={"options": f"-csearch_path={name}"})
    try:
        yield engine, name, database
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
        admin.dispose()


def alembic(engine, database, fn, *args):
    config = alembic_config({"disposable_database": database})
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        fn(config, *args)


def run_sql(engine, statements):
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


def unqualified(value, schema):
    """Remove the schema from definition text such as pg_get_indexdef."""
    if not isinstance(value, str):
        return value
    return value.replace(f'"{schema}".', "").replace(f"{schema}.", "")


def objects(engine, schema):
    """
    Schema objects of one schema, with the schema name removed from
    each row and from definition texts, so two schemas compare equal.
    """
    with engine.connect() as connection:
        snapshot = take_snapshot(connection)
    result = {}
    for kind, rows in snapshot["objects"].items():
        if kind in ("extensions", "event_triggers"):  # database-wide
            continue
        result[kind] = [
            {k: unqualified(v, schema) for k, v in row.items() if k != "schema"}
            for row in rows if row.get("schema") == schema
        ]
    return result


def is_news(row) -> bool:
    return bool(NEWS_OBJECTS & {row.get("table"), row.get("name"), row.get("owned_by_table")})


def youtube_objects(engine, schema):
    return {kind: [row for row in rows if not is_news(row)]
            for kind, rows in objects(engine, schema).items()}


def table_names(engine):
    with engine.connect() as connection:
        return set(connection.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        )).scalars())


def counts(engine):
    with engine.connect() as connection:
        return {t: connection.execute(text(f"SELECT count(*) FROM {t}")).scalar()
                for t in YOUTUBE_TABLES}


def test_baseline_is_identical_to_the_hand_written_live_schema(database):
    admin = create_engine(URL, hide_parameters=True)
    names = [f"migtest_{uuid.uuid4().hex[:12]}" for _ in range(2)]
    try:
        with admin.begin() as connection:
            for name in names:
                connection.execute(text(f'CREATE SCHEMA "{name}"'))
        live = create_engine(URL, connect_args={"options": f"-csearch_path={names[0]}"})
        baseline = create_engine(URL, connect_args={"options": f"-csearch_path={names[1]}"})
        run_sql(live, LIVE_SCHEMA_POSTGRES)
        alembic(baseline, database, command.upgrade, BASELINE_REVISION)
        assert compare(objects(live, names[0]), objects(baseline, names[1])) == []
        live.dispose()
        baseline.dispose()
    finally:
        with admin.begin() as connection:
            for name in names:
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
        admin.dispose()


def test_fresh_database_serial_sequences_and_defaults(schema):
    engine, name, database = schema
    alembic(engine, database, command.upgrade, "head")
    assert table_names(engine) == set(YOUTUBE_TABLES) | set(NEWS_TABLES) | {"alembic_version"}

    found = objects(engine, name)
    sequences = {s["name"]: (s["owned_by_table"], s["owned_by_column"]) for s in found["sequences"]}
    for table in YOUTUBE_TABLES + NEWS_TABLES:
        assert sequences[f"{table}_id_seq"] == (table, "id")

    columns = {(c["table"], c["name"]): c for c in found["columns"]}
    assert columns[("youtube_jobs", "fetch_status")]["default"] == "'Pending'::character varying"
    assert columns[("videos", "created_at")]["default"] == "CURRENT_TIMESTAMP"
    assert columns[("news_articles", "fetched_at")]["type"] == "timestamp with time zone"
    assert columns[("sentiments", "stance_confidence")]["type"] == "character varying(20)"


def test_guard_rolls_back_completely(schema):
    engine, _, database = schema
    run_sql(engine, LIVE_SCHEMA_POSTGRES + SEED)
    before = counts(engine)
    with pytest.raises(RuntimeError, match="alembic stamp"):
        alembic(engine, database, command.upgrade, "head")
    assert "alembic_version" not in table_names(engine)
    assert not (set(NEWS_TABLES) & table_names(engine))
    assert counts(engine) == before


def test_stamp_upgrade_downgrade_keep_youtube_schema_and_rows(schema):
    engine, name, database = schema
    run_sql(engine, LIVE_SCHEMA_POSTGRES + SEED)
    before_counts = counts(engine)
    youtube = lambda: youtube_objects(engine, name)
    before = youtube()

    alembic(engine, database, command.stamp, BASELINE_REVISION)
    alembic(engine, database, command.upgrade, "head")
    assert set(NEWS_TABLES) <= table_names(engine)
    assert counts(engine) == before_counts
    assert compare(before, youtube()) == []

    alembic(engine, database, command.downgrade, BASELINE_REVISION)
    assert not (set(NEWS_TABLES) & table_names(engine))
    assert counts(engine) == before_counts
    assert compare(before, youtube()) == []

    alembic(engine, database, command.upgrade, "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == NEWS_REVISION


def test_news_constraints_and_timezones(schema):
    engine, _, database = schema
    alembic(engine, database, command.upgrade, "head")
    with Session(engine) as db:
        a = NewsArticle(provider="gnews", title="t", article_url="https://n/1", content_hash="a" * 64,
                        provider_article_id="g-1")
        db.add(a)
        db.flush()
        saved = save_news_analysis(db, article_id=a.id, target="KCR", target_mentioned=True,
                                   sentiment="Positive", sentiment_confidence=0.9)
        db.commit()
        db.refresh(saved)
        stored = saved.analyzed_at
        # An aware instant close to now; the offset itself follows the
        # session TimeZone and is not compared.
        assert stored.tzinfo is not None
        assert abs(stored - datetime.now(timezone.utc)) < timedelta(minutes=5)

    with engine.connect() as connection:
        instants = []
        for zone in ("UTC", "Asia/Kolkata", "America/Los_Angeles"):
            connection.execute(text(f"SET TIME ZONE '{zone}'"))
            instants.append(connection.execute(text("SELECT analyzed_at FROM news_analyses")).scalar())
        assert instants[0] == instants[1] == instants[2] == stored

    with Session(engine) as db:
        db.add(NewsArticle(provider="gnews", title="t", article_url="https://n/2",
                           content_hash="b" * 64, provider_article_id="g-1"))
        with pytest.raises(IntegrityError):
            db.flush()

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM news_articles"))
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM news_analyses")).scalar() == 0


def test_read_only_connection_rejects_writes(schema):
    import sys
    from .migration_helpers import BACKEND

    sys.path.insert(0, str(BACKEND / "scripts" / "db"))
    from _common import read_only_connection

    engine, name, _ = schema
    with read_only_connection(URL) as connection:
        with pytest.raises(Exception, match="read-only"):
            connection.execute(text(f'CREATE TABLE "{name}".should_fail (id int)'))


def test_url_byte_length_check(schema):
    engine, _, database = schema
    alembic(engine, database, command.upgrade, "head")
    with Session(engine) as db:
        db.add(NewsArticle(provider="gnews", title="t", content_hash="a" * 64,
                           article_url="https://x/" + "\u0c24" * 700))  # 2110 bytes
        with pytest.raises(IntegrityError, match="ck_news_articles_url_length"):
            db.flush()
    with Session(engine) as db:  # the largest allowed URL fits the unique index
        db.add(NewsArticle(provider="gnews", title="t", content_hash="a" * 64,
                           article_url="https://x/" + "\u0c24" * 679 + "a"))  # 2048 bytes
        db.commit()


def test_concurrent_upserts_of_one_article_make_one_row(schema):
    """Phase 2: the second session waits on the unique index, then updates."""
    engine, _, database = schema
    alembic(engine, database, command.upgrade, "head")

    def item(title):
        return NormalizedArticle(provider="gnews", provider_article_id=None, source_name="S",
                                 source_url=None, title=title, description=None,
                                 article_url="https://n/race", language="en", published_at=None,
                                 content_hash=content_hash(title))

    first = Session(engine)
    upsert_article(first, item("first"))  # flushed, not committed: holds the key
    outcome = {}

    def second():
        with Session(engine) as db:
            try:
                row, created = upsert_article(db, item("second"))
                db.commit()
                outcome.update(id=row.id, created=created)
            except Exception as error:  # pragma: no cover - reported below
                outcome["error"] = error

    thread = threading.Thread(target=second)
    thread.start()
    thread.join(timeout=2)
    assert thread.is_alive()  # waiting on the first session's uncommitted row
    first.commit()
    first.close()
    thread.join(timeout=30)
    assert "error" not in outcome, outcome.get("error")

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, title FROM news_articles")).all()
    assert len(rows) == 1 and rows[0].title == "second" and rows[0].id == outcome["id"]
    assert outcome["created"] is False


def test_concurrent_saves_of_one_analysis_make_one_row(schema):
    engine, _, database = schema
    alembic(engine, database, command.upgrade, "head")
    with Session(engine) as db:
        article = NewsArticle(provider="gnews", title="t", article_url="https://n/c", content_hash="c" * 64)
        db.add(article)
        db.commit()
        article_id = article.id

    first = Session(engine)
    save_news_analysis(first, article_id=article_id, target="KCR", target_mentioned=True,
                       sentiment="Positive")  # flushed, not committed: holds the key
    outcome = {}

    def second():
        with Session(engine) as db:
            try:
                saved = save_news_analysis(db, article_id=article_id, target="KCR",
                                           target_mentioned=True, sentiment="Negative")
                db.commit()
                outcome["id"] = saved.id
            except Exception as error:  # pragma: no cover - reported below
                outcome["error"] = error

    thread = threading.Thread(target=second)
    thread.start()
    thread.join(timeout=2)
    assert thread.is_alive()  # waiting on the first session's uncommitted row
    first.commit()
    first.close()
    thread.join(timeout=30)
    assert "error" not in outcome, outcome.get("error")

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, sentiment FROM news_analyses")).all()
    assert len(rows) == 1 and rows[0].sentiment == "Negative" and rows[0].id == outcome["id"]


def test_every_snapshot_query_runs_and_is_stable(schema):
    engine, name, database = schema
    run_sql(engine, LIVE_SCHEMA_POSTGRES)
    with engine.connect() as connection:
        first = take_snapshot(connection)
        second = take_snapshot(connection)
    from app.schema_snapshot import QUERIES
    assert set(first["objects"]) == set(QUERIES)
    assert first["digest"] == second["digest"]
    assert first["alembic_revision"] is None


def test_fingerprints_equal_for_equal_data_and_differ_otherwise(database):
    admin = create_engine(URL, hide_parameters=True)
    names = [f"migtest_{uuid.uuid4().hex[:12]}" for _ in range(2)]
    engines = []
    try:
        with admin.begin() as connection:
            for name in names:
                connection.execute(text(f'CREATE SCHEMA "{name}"'))
        for name in names:
            engine = create_engine(URL, connect_args={"options": f"-csearch_path={name}"})
            engines.append(engine)
            # Identical data in both schemas: the DEFAULT CURRENT_TIMESTAMP
            # columns would otherwise differ (seeding time, session zone).
            run_sql(engine, LIVE_SCHEMA_POSTGRES + SEED + [
                "UPDATE videos SET created_at = TIMESTAMP '2026-01-01 00:00:00'",
                "UPDATE sentiments SET analyzed_at = TIMESTAMP '2026-01-01 00:00:00'",
            ])

        def fingerprints(engine):
            with engine.connect() as connection:
                connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                return ms.table_fingerprints(connection, YOUTUBE_TABLES)

        assert fingerprints(engines[0]) == fingerprints(engines[1])
        run_sql(engines[1], ["UPDATE comments SET comment_text = 'changed' WHERE id = 3"])
        left, right = fingerprints(engines[0]), fingerprints(engines[1])
        assert left["comments"]["rows"] == right["comments"]["rows"]
        assert left["comments"] != right["comments"]
    finally:
        for engine in engines:
            engine.dispose()
        with admin.begin() as connection:
            for name in names:
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
        admin.dispose()


def test_connected_identity_on_a_real_server(schema):
    engine, _, database = schema
    target = describe_target(URL, app_url=os.getenv("DATABASE_URL"), source="MIGRATION_TEST_DATABASE_URL")
    with engine.connect() as connection:
        identity = ms.server_identity(connection)
    assert identity["database"] == database and identity["port"]
    ms.check_connected_identity(target, identity, os.getenv("DATABASE_URL"))
    with pytest.raises(MigrationSafetyError):
        ms.check_connected_identity(target, {**identity, "database": "poliverse_ai"},
                                    os.getenv("DATABASE_URL"))


def _sealed(tmp_path, name, document):
    path = tmp_path / name
    path.write_text(json.dumps(ms.seal(document)), encoding="utf-8")
    return str(path)


def test_protected_stamp_and_pinned_upgrade_with_evidence(schema, tmp_path, monkeypatch):
    """
    The disposable database is declared protected for this test only
    (ALEMBIC_PROTECTED_DATABASES), so env.py runs its protected path:
    approval, sealed evidence, server identity, live schema digest,
    live YouTube table and sequence fingerprints (review M2, L1), the
    stamp, and an upgrade pinned to the approved revision (review M1).
    """
    engine, name, database = schema
    run_sql(engine, LIVE_SCHEMA_POSTGRES + SEED)
    monkeypatch.setenv("ALEMBIC_PROTECTED_DATABASES", database)

    with engine.connect() as connection:
        identity = ms.server_identity(connection)
        digest = take_snapshot(connection)["digest"]
        fingerprints = ms.live_youtube_fingerprints(connection)  # tables + sequences
    assert sorted(fingerprints["sequences"]) == sorted(ms.YOUTUBE_SEQUENCES)
    now = ms.utc_now()
    backup = tmp_path / "test.dump"
    backup.write_bytes(b"PGDMP test")

    def write_manifest(source):
        return _sealed(tmp_path, "manifest.json", {
            "kind": ms.BACKUP_MANIFEST_KIND, "database": database, "verified": True,
            "backup_file": str(backup), "size_bytes": backup.stat().st_size,
            "sha256": ms.sha256_file(backup), "archive_format": "CUSTOM", "archive_problems": [],
            "archive_tables_with_data": list(YOUTUBE_TABLES),
            "archive_created_at": ms.iso(now - timedelta(minutes=10)),
            "restore_exit_code": 0, "restore_database": ms.new_restore_database_name(),
            "fingerprints": {"source": source, "restored": source},
            "verified_at": ms.iso(now), "source_identity": identity,
        })

    manifest = write_manifest(fingerprints)

    def report(actual_digest):
        return _sealed(tmp_path, "report.json", {
            "kind": ms.BASELINE_REPORT_KIND, "result": "match",
            "expected_database": "poliverse_baseline_ref", "expected_revision": BASELINE_REVISION,
            "actual_database": database, "actual_revision": None, "actual_digest": actual_digest,
            "actual_identity": identity, "baseline_sha256": ms.baseline_file_sha256(),
            "created_at": ms.iso(now), "actual_taken_at": ms.iso(now), "expected_taken_at": ms.iso(now),
        })

    def stamp(x):
        config = alembic_config(x)
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.stamp(config, BASELINE_REVISION)

    x = {"approve_production": database, "backup_manifest": manifest}
    with pytest.raises(MigrationSafetyError, match="schema changed"):
        stamp({**x, "baseline_report": report("0" * 64)})
    assert "alembic_version" not in table_names(engine)

    # review M2: live data that no longer matches the backup is refused
    run_sql(engine, ["UPDATE comments SET comment_text = 'edited after backup' WHERE id = 3"])
    with pytest.raises(MigrationSafetyError, match="changed since the backup was verified"):
        stamp({**x, "baseline_report": report(digest)})
    run_sql(engine, ["UPDATE comments SET comment_text = 'x' WHERE id = 3"])  # original value

    # review L1: a sequence advanced since the backup is refused as well
    run_sql(engine, ["SELECT nextval('videos_id_seq')"])
    with pytest.raises(MigrationSafetyError, match="sequences"):
        stamp({**x, "baseline_report": report(digest)})
    with engine.connect() as connection:
        x["backup_manifest"] = write_manifest(ms.live_youtube_fingerprints(connection))

    stamp({**x, "baseline_report": report(digest)})
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == BASELINE_REVISION
    assert "news_articles" not in table_names(engine)

    # review M1: the protected upgrade needs the exact approved revision
    def upgrade(destination, **extra):
        config = alembic_config({**x, **extra})
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, destination)

    with pytest.raises(MigrationSafetyError, match="approve_revision"):
        upgrade("head")
    with pytest.raises(MigrationSafetyError, match="not the approved revision"):
        upgrade("head", approve_revision=NEWS_REVISION)
    upgrade(NEWS_REVISION, approve_revision=NEWS_REVISION)
    assert "news_articles" in table_names(engine)
