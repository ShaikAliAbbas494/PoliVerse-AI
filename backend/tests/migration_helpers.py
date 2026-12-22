"""
Helpers for the migration tests (not a test module).

Every database here is an SQLite file in a pytest temporary folder.
Alembic always receives that connection explicitly, so backend/.env
and PostgreSQL are never used.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text


BACKEND = Path(__file__).resolve().parents[1]

YOUTUBE_TABLES = ("videos", "comments", "sentiments", "youtube_jobs")
NEWS_TABLES = ("news_articles", "news_analyses")


def sqlite_engine(path):
    """
    SQLite with foreign keys ON and transactional DDL (like
    PostgreSQL): a failed migration leaves nothing behind.
    """
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys = ON")

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    return engine


def alembic_config(x=None) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    config.attributes["skip_logging_config"] = True
    if x:
        config.attributes["x"] = dict(x)
    return config


def run(engine, fn, *args, x=None, **kwargs):
    """Run an alembic.command function on the given engine."""
    config = alembic_config(x)
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        fn(config, *args, **kwargs)


def upgrade(engine, revision="head", **kw):
    run(engine, command.upgrade, revision, **kw)


def downgrade(engine, revision, **kw):
    run(engine, command.downgrade, revision, **kw)


def stamp(engine, revision, **kw):
    run(engine, command.stamp, revision, **kw)


def tables(engine) -> set:
    return set(inspect(engine).get_table_names())


def version(engine):
    if "alembic_version" not in tables(engine):
        return None
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    return tuple(sorted(rows))


# The live tables were created with hand-written SQL, later extended
# with ALTER TABLE (is_emoji_only, stance columns). This reproduces
# that history in SQLite syntax, with the live constraint names.
LIVE_SCHEMA_SQLITE = [
    """CREATE TABLE videos (
        id INTEGER NOT NULL,
        youtube_video_id VARCHAR(100) NOT NULL,
        title TEXT,
        channel_name TEXT,
        published_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT videos_pkey PRIMARY KEY (id),
        CONSTRAINT videos_youtube_video_id_key UNIQUE (youtube_video_id))""",
    """CREATE TABLE comments (
        id INTEGER NOT NULL,
        video_id INTEGER,
        comment_id VARCHAR(100),
        author_name TEXT,
        comment_text TEXT,
        language VARCHAR(30),
        sentiment VARCHAR(20),
        likes INTEGER,
        published_at TIMESTAMP,
        CONSTRAINT comments_pkey PRIMARY KEY (id),
        CONSTRAINT comments_video_id_fkey FOREIGN KEY (video_id) REFERENCES videos (id),
        CONSTRAINT comments_comment_id_key UNIQUE (comment_id))""",
    "ALTER TABLE comments ADD COLUMN is_emoji_only BOOLEAN DEFAULT false",
    """CREATE TABLE sentiments (
        id INTEGER NOT NULL,
        comment_id INTEGER,
        prediction VARCHAR(20),
        confidence DOUBLE PRECISION,
        model_name VARCHAR(100),
        analyzed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT sentiments_pkey PRIMARY KEY (id),
        CONSTRAINT sentiments_comment_id_fkey FOREIGN KEY (comment_id) REFERENCES comments (id))""",
    "ALTER TABLE sentiments ADD COLUMN stance VARCHAR(30)",
    "ALTER TABLE sentiments ADD COLUMN stance_confidence VARCHAR(20)",
    "ALTER TABLE sentiments ADD COLUMN stance_target VARCHAR(100)",
    """CREATE TABLE youtube_jobs (
        id INTEGER NOT NULL,
        youtube_video_id VARCHAR(100) NOT NULL,
        youtube_url TEXT NOT NULL,
        video_title TEXT,
        channel_name TEXT,
        fetch_status VARCHAR(20) DEFAULT 'Pending',
        comments_fetched INTEGER DEFAULT 0,
        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP,
        error_message TEXT,
        CONSTRAINT youtube_jobs_pkey PRIMARY KEY (id))""",
]

SEED_SQL = [
    "INSERT INTO videos (id, youtube_video_id, title, channel_name) VALUES (1, 'vid-a', 'A', 'Chan'), (2, 'vid-b', NULL, NULL)",
    "INSERT INTO comments (id, video_id, comment_id, comment_text, likes, is_emoji_only) VALUES "
    "(1, 1, 'c1', 'KCR is great', 3, 0), (2, 1, 'c2', 'Congress failed', 0, 0), (3, 2, 'c3', '👍', 1, 1)",
    "INSERT INTO sentiments (id, comment_id, prediction, confidence, model_name, stance, stance_confidence, stance_target) VALUES "
    "(1, 1, 'Positive', 0.9, 'm', 'Support', '0.85', 'KCR'), (2, 2, 'Negative', 0.8, 'm', 'Oppose', '0.85', 'Congress'), "
    "(3, 2, 'Negative', 0.8, 'm', 'Oppose', '0.85', 'CONGRESS'), (4, 3, 'Neutral', 0.5, 'm', NULL, NULL, NULL)",
]


def create_live_schema(engine, seed=True):
    with engine.begin() as connection:
        for statement in LIVE_SCHEMA_SQLITE + (SEED_SQL if seed else []):
            connection.exec_driver_sql(statement)


def youtube_rows(engine) -> dict:
    with engine.connect() as connection:
        return {
            table: [tuple(row) for row in connection.execute(text(f"SELECT * FROM {table} ORDER BY id"))]
            for table in YOUTUBE_TABLES
            if table in tables(engine)
        }


def youtube_schema(engine) -> dict:
    """Everything SQLite knows about the YouTube tables."""
    with engine.connect() as connection:
        master = connection.execute(text(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE tbl_name IN ('videos', 'comments', 'sentiments', 'youtube_jobs') "
            "ORDER BY type, name"
        )).all()
    inspector = inspect(engine)
    detail = {}
    for table in YOUTUBE_TABLES:
        detail[table] = {
            "columns": [
                (c["name"], str(c["type"]), c["nullable"], c.get("default"))
                for c in inspector.get_columns(table)
            ],
            "pk": inspector.get_pk_constraint(table),
            "fks": inspector.get_foreign_keys(table),
            "unique": inspector.get_unique_constraints(table),
            "indexes": inspector.get_indexes(table),
        }
    return {"master": [tuple(row) for row in master], "detail": detail}
