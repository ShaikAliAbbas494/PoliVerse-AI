"""
Alembic migrations on throwaway SQLite databases (pytest tmp_path).

Covers: fresh database, baseline guard, existing-schema stamping,
upgrade / downgrade, News tables and constraints, one analysis per
article and target, the startup status check, and env.py safety
refusals. PostgreSQL-only checks: test_migrations_postgres.py.
"""

import importlib.util
import logging

import pytest
from alembic import command
from alembic.runtime.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.migration_safety import (
    BASELINE_REVISION,
    NEWS_REVISION,
    MigrationSafetyError,
)
from app.migration_status import migration_heads, migration_status, warn_if_database_behind
from app.news_crud import save_news_analysis
from app.news_models import NewsAnalysis, NewsArticle
from app.database import Base

from .migration_helpers import (
    BACKEND,
    run,
    NEWS_TABLES,
    YOUTUBE_TABLES,
    alembic_config,
    create_live_schema,
    downgrade,
    sqlite_engine,
    stamp,
    tables,
    upgrade,
    version,
    youtube_rows,
    youtube_schema,
)


HASH = "a" * 64


@pytest.fixture
def engine(tmp_path):
    engine = sqlite_engine(tmp_path / "test.db")
    yield engine
    engine.dispose()


@pytest.fixture
def migrated(engine):
    upgrade(engine, "head")
    return engine


# -----------------------------------------
# FRESH DATABASE
# -----------------------------------------

def test_fresh_database_gets_full_schema(migrated):
    assert tables(migrated) == set(YOUTUBE_TABLES) | set(NEWS_TABLES) | {"alembic_version"}
    assert version(migrated) == (NEWS_REVISION,)


def test_baseline_reproduces_the_live_youtube_schema(migrated):
    inspector = inspect(migrated)
    columns = {
        table: [(c["name"], c["nullable"]) for c in inspector.get_columns(table)]
        for table in YOUTUBE_TABLES
    }
    # Live column order and nullability (not models.py).
    assert columns["videos"] == [
        ("id", False), ("youtube_video_id", False), ("title", True),
        ("channel_name", True), ("published_at", True), ("created_at", True),
    ]
    assert columns["comments"][-1] == ("is_emoji_only", True)
    assert ("video_id", True) in columns["comments"]
    assert ("comment_id", True) in columns["comments"]
    assert [name for name, _ in columns["sentiments"]][-3:] == [
        "stance", "stance_confidence", "stance_target",
    ]
    assert ("youtube_url", False) in columns["youtube_jobs"]

    assert inspector.get_unique_constraints("videos")[0]["name"] == "videos_youtube_video_id_key"
    assert inspector.get_unique_constraints("comments")[0]["name"] == "comments_comment_id_key"
    assert inspector.get_foreign_keys("comments")[0]["name"] == "comments_video_id_fkey"
    assert inspector.get_foreign_keys("sentiments")[0]["name"] == "sentiments_comment_id_fkey"
    # No ix_* indexes from models.py.
    for table in YOUTUBE_TABLES:
        assert inspector.get_indexes(table) == []

    defaults = {c["name"]: c.get("default") for c in inspector.get_columns("youtube_jobs")}
    assert defaults["fetch_status"] == "'Pending'"
    assert defaults["comments_fetched"] == "0"


def _news_shape(engine):
    inspector = inspect(engine)
    shape = {}
    for table in NEWS_TABLES:
        shape[table] = {
            "columns": [
                (c["name"], str(c["type"]), c["nullable"], c.get("default"))
                for c in inspector.get_columns(table)
            ],
            "pk": inspector.get_pk_constraint(table)["constrained_columns"],
            "fks": [
                (fk["name"], fk["constrained_columns"], fk["referred_table"],
                 fk["referred_columns"], fk.get("options", {}).get("ondelete"))
                for fk in inspector.get_foreign_keys(table)
            ],
            "unique": sorted((u["name"], tuple(u["column_names"])) for u in inspector.get_unique_constraints(table)),
            "checks": sorted((c["name"], " ".join(c["sqltext"].split())) for c in inspector.get_check_constraints(table)),
            "indexes": sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in inspector.get_indexes(table)),
        }
    return shape


def test_news_migration_matches_news_models(migrated, tmp_path):
    reference = sqlite_engine(tmp_path / "models.db")
    Base.metadata.create_all(
        reference, tables=[NewsArticle.__table__, NewsAnalysis.__table__]
    )
    assert _news_shape(migrated) == _news_shape(reference)
    reference.dispose()


def test_news_tables_are_separate_from_youtube(migrated):
    inspector = inspect(migrated)
    for table in NEWS_TABLES:
        for fk in inspector.get_foreign_keys(table):
            assert fk["referred_table"] not in YOUTUBE_TABLES
    for table in YOUTUBE_TABLES:
        for fk in inspector.get_foreign_keys(table):
            assert fk["referred_table"] not in NEWS_TABLES


# -----------------------------------------
# BASELINE GUARD (existing database)
# -----------------------------------------

def test_baseline_refuses_existing_tables_and_changes_nothing(engine):
    create_live_schema(engine)
    rows, schema = youtube_rows(engine), youtube_schema(engine)

    with pytest.raises(RuntimeError, match="alembic stamp 0001_youtube_baseline"):
        upgrade(engine, "head")

    assert youtube_rows(engine) == rows
    assert youtube_schema(engine) == schema
    assert not (set(NEWS_TABLES) & tables(engine))
    assert "alembic_version" not in tables(engine)  # rolled back


def test_baseline_refuses_even_one_existing_youtube_table(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE youtube_jobs (id INTEGER PRIMARY KEY)")
    with pytest.raises(RuntimeError, match="Existing PoliVerse tables"):
        upgrade(engine, BASELINE_REVISION)
    assert tables(engine) == {"youtube_jobs"}


# -----------------------------------------
# EXISTING SCHEMA: STAMP, THEN NEWS
# -----------------------------------------

def test_stamp_then_upgrade_keeps_every_youtube_record(engine):
    create_live_schema(engine)
    rows, schema = youtube_rows(engine), youtube_schema(engine)

    stamp(engine, BASELINE_REVISION)
    assert version(engine) == (BASELINE_REVISION,)
    assert youtube_rows(engine) == rows and youtube_schema(engine) == schema

    upgrade(engine, "head")
    assert version(engine) == (NEWS_REVISION,)
    assert set(NEWS_TABLES) <= tables(engine)
    assert youtube_rows(engine) == rows
    assert youtube_schema(engine) == schema
    assert sum(len(v) for v in rows.values()) == 9


# -----------------------------------------
# UPGRADE / DOWNGRADE
# -----------------------------------------

def _add_article(engine):
    with Session(engine) as db:
        article = NewsArticle(provider="gnews", title="t", article_url="https://n/1", content_hash=HASH)
        db.add(article)
        db.flush()
        save_news_analysis(db, article_id=article.id, target="KCR", target_mentioned=True,
                           sentiment="Positive", sentiment_confidence=0.9)
        db.commit()


def test_downgrade_removes_only_news_tables_and_upgrade_again(engine):
    create_live_schema(engine)
    stamp(engine, BASELINE_REVISION)
    upgrade(engine, "head")
    _add_article(engine)
    rows, schema = youtube_rows(engine), youtube_schema(engine)

    downgrade(engine, BASELINE_REVISION)
    assert version(engine) == (BASELINE_REVISION,)
    assert not (set(NEWS_TABLES) & tables(engine))
    assert youtube_rows(engine) == rows and youtube_schema(engine) == schema

    upgrade(engine, "head")
    assert version(engine) == (NEWS_REVISION,)
    assert youtube_rows(engine) == rows


def test_downgrade_to_base_is_refused_before_anything_runs(migrated):
    _add_article(migrated)
    with pytest.raises(MigrationSafetyError, match="below the YouTube baseline"):
        downgrade(migrated, "base")
    assert version(migrated) == (NEWS_REVISION,)
    assert set(NEWS_TABLES) <= tables(migrated)


def test_baseline_downgrade_always_raises_and_rolls_back(engine):
    upgrade(engine, BASELINE_REVISION)
    with pytest.raises(RuntimeError, match="cannot be downgraded"):
        downgrade(engine, "-1")
    assert set(YOUTUBE_TABLES) <= tables(engine)
    assert version(engine) == (BASELINE_REVISION,)


def test_news_downgrade_outside_env_is_refused(migrated):
    path = BACKEND / "alembic" / "versions" / "0002_news_tables.py"
    spec = importlib.util.spec_from_file_location("news_rev", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with migrated.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            with pytest.raises(RuntimeError, match="News downgrade refused"):
                module.downgrade()
    assert set(NEWS_TABLES) <= tables(migrated)


# -----------------------------------------
# NEWS CONSTRAINTS
# -----------------------------------------

def _article(db, **overrides):
    values = dict(provider="gnews", title="Title", article_url="https://news/1", content_hash=HASH)
    values.update(overrides)
    article = NewsArticle(**values)
    db.add(article)
    db.flush()
    return article


def _expect_integrity_error(engine, build):
    with Session(engine) as db:
        with pytest.raises(IntegrityError):
            build(db)
            db.flush()


def test_duplicate_article_url_per_provider_rejected(migrated):
    with Session(migrated) as db:
        _article(db)
        db.commit()
    _expect_integrity_error(migrated, lambda db: _article(db))
    with Session(migrated) as db:  # other provider, same URL: allowed
        _article(db, provider="other")
        db.commit()


def test_provider_article_id_unique_only_when_present(migrated):
    with Session(migrated) as db:
        _article(db, article_url="https://n/1")
        _article(db, article_url="https://n/2")  # both NULL ids
        _article(db, article_url="https://n/3", provider_article_id="g-1")
        db.commit()
    _expect_integrity_error(
        migrated, lambda db: _article(db, article_url="https://n/4", provider_article_id="g-1")
    )


def test_article_value_checks(migrated):
    _expect_integrity_error(migrated, lambda db: _article(db, article_url="https://x/" + "a" * 2100))
    # 710 characters but 2110 bytes: the limit is in bytes (index byte limit)
    _expect_integrity_error(migrated, lambda db: _article(db, article_url="https://x/" + "త" * 700))
    with Session(migrated) as db:
        _article(db, article_url="https://x/" + "a" * 2038)  # exactly 2048 bytes
        _article(db, article_url="https://x/" + "త" * 600)  # 1810 bytes
        db.commit()
    _expect_integrity_error(migrated, lambda db: _article(db, content_hash="short"))


@pytest.mark.parametrize("fields", [
    {"sentiment": "Happy"},
    {"stance": "Maybe"},
    {"sentiment": "Positive", "sentiment_confidence": 1.5},
    {"sentiment": "Positive", "sentiment_confidence": -0.1},
    {"stance": "Support", "stance_confidence": 2.0},
    {"sentiment_confidence": 0.5},             # confidence without label
    {"stance_confidence": 0.5},
])
def test_analysis_checks_reject_bad_values(migrated, fields):
    def build(db):
        article = _article(db)
        db.add(NewsAnalysis(article_id=article.id, target="kcr", target_mentioned=True, **fields))
    _expect_integrity_error(migrated, build)


@pytest.mark.parametrize("fields", [
    {},                                         # all NULL: not analysed
    {"sentiment": "Neutral"},                   # label without confidence
    {"sentiment": "Positive", "sentiment_confidence": 0.0},
    {"sentiment": "Negative", "sentiment_confidence": 1.0},
    {"stance": "No Political Stance", "stance_confidence": 0.4},
])
def test_analysis_checks_accept_null_and_bounds(migrated, fields):
    with Session(migrated) as db:
        article = _article(db)
        db.add(NewsAnalysis(article_id=article.id, target="kcr", target_mentioned=False, **fields))
        db.commit()


def test_one_analysis_per_article_and_target_enforced(migrated):
    def build(db):
        article = _article(db)
        db.add(NewsAnalysis(article_id=article.id, target="kcr", target_mentioned=True))
        db.flush()
        db.add(NewsAnalysis(article_id=article.id, target="kcr", target_mentioned=False))
    _expect_integrity_error(migrated, build)


def test_deleting_an_article_deletes_its_analyses(migrated):
    _add_article(migrated)
    with migrated.begin() as connection:
        connection.execute(text("DELETE FROM news_articles"))
    with migrated.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM news_analyses")).scalar() == 0


# -----------------------------------------
# REPROCESSING UPDATES THE EXISTING ANALYSIS
# -----------------------------------------

def test_reprocessing_updates_the_same_row(migrated):
    with Session(migrated) as db:
        article = _article(db)
        first = save_news_analysis(db, article_id=article.id, target="Congress",
                                   target_mentioned=True, sentiment="Negative",
                                   sentiment_confidence=0.7, stance="Oppose",
                                   stance_confidence=0.85, stance_method="rules-v1")
        db.commit()
        first_id, first_time = first.id, first.analyzed_at

        second = save_news_analysis(db, article_id=article.id, target="CONGRESS",
                                    target_mentioned=True, sentiment="Positive",
                                    sentiment_confidence=0.6, stance="Support",
                                    stance_confidence=0.95, stance_method="rules-v2")
        db.commit()

        assert second.id == first_id
        rows = db.execute(select(NewsAnalysis)).scalars().all()
        assert len(rows) == 1
        assert rows[0].target == "congress"
        assert (rows[0].sentiment, rows[0].stance, rows[0].stance_method) == ("Positive", "Support", "rules-v2")
        assert second.analyzed_at >= first_time
        # Time-zone round trip is PostgreSQL-only (SQLite stores no zone):
        # see test_migrations_postgres.py.


@pytest.mark.parametrize("target", ["Harish", "", "   ", "KCR vs Revanth"])
def test_unsupported_or_ambiguous_targets_rejected(migrated, target):
    with Session(migrated) as db:
        article = _article(db)
        with pytest.raises(ValueError):
            save_news_analysis(db, article_id=article.id, target=target, target_mentioned=False)


# -----------------------------------------
# STARTUP STATUS (warn, never refuse)
# -----------------------------------------

def test_status_states_and_warnings(engine, caplog):
    assert migration_heads() == (NEWS_REVISION,)

    create_live_schema(engine)
    with caplog.at_level(logging.WARNING, logger="poliverse.migrations"):
        assert warn_if_database_behind(engine)["state"] == "unversioned"
    assert "not under Alembic" in caplog.text

    stamp(engine, BASELINE_REVISION)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="poliverse.migrations"):
        status = warn_if_database_behind(engine)
    assert status["state"] == "behind"
    assert "docs/database.md, Runbook A, Step 6" in caplog.text
    assert "upgrade head" not in caplog.text

    upgrade(engine, "head")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="poliverse.migrations"):
        assert warn_if_database_behind(engine)["state"] == "up_to_date"
    assert caplog.text == ""

    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = 'zzz_unknown'"))
    assert migration_status(engine)["state"] == "unknown_revision"


def test_status_check_never_raises(tmp_path, caplog):
    broken = sqlite_engine(tmp_path / "missing" / "nowhere.db")
    with caplog.at_level(logging.WARNING, logger="poliverse.migrations"):
        assert warn_if_database_behind(broken) == {"state": "error"}
    assert "starting anyway" in caplog.text


# -----------------------------------------
# env.py SAFETY (refused before any connection)
# -----------------------------------------
# Unreachable local port: if a guard ever failed to refuse, the attempt
# would fail to connect instead of reaching a real server.
UNREACHABLE = "postgresql+psycopg://nobody@127.0.0.1:1/{name}"


def _cli(monkeypatch, name, fn, *args, x=None):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name=name))
    config = alembic_config(x)
    fn(config, *args)


def test_env_refuses_protected_database_without_approval(monkeypatch):
    with pytest.raises(MigrationSafetyError, match="approve_production=poliverse_ai"):
        _cli(monkeypatch, "poliverse_ai", command.upgrade, "head")


def test_env_refuses_protected_database_without_backup(monkeypatch):
    with pytest.raises(MigrationSafetyError, match="backup manifest"):
        _cli(monkeypatch, "poliverse_ai", command.stamp, BASELINE_REVISION,
             x={"approve_production": "poliverse_ai"})


def test_env_refuses_undeclared_disposable_database(monkeypatch):
    with pytest.raises(MigrationSafetyError, match="disposable_database=poliverse_scratch"):
        _cli(monkeypatch, "poliverse_scratch", command.upgrade, "head")


def test_env_lets_a_declared_disposable_database_through(monkeypatch):
    # Passes every guard, then fails to connect to the unreachable port.
    with pytest.raises(Exception) as error:
        _cli(monkeypatch, "poliverse_scratch", command.upgrade, "head",
             x={"disposable_database": "poliverse_scratch"})
    assert not isinstance(error.value, MigrationSafetyError)


def test_offline_sql_mode_never_connects(monkeypatch, capsys):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_scratch"))
    command.upgrade(alembic_config({"disposable_database": "poliverse_scratch"}), "head", sql=True)
    out = capsys.readouterr().out
    assert "CREATE TABLE videos" in out and "CREATE TABLE news_articles" in out
    assert "nobody" not in out  # user name never printed
    # the warning header comes before any SQL
    assert out.index("Alembic OFFLINE SQL") < out.index("CREATE TABLE")
    assert "psql --single-transaction" in out


# -----------------------------------------
# OFFLINE (--sql) SAFETY (audit M1)
# -----------------------------------------

@pytest.mark.parametrize("fn, args, x", [
    (command.upgrade, ("head",), None),
    (command.upgrade, ("0001_youtube_baseline:head",), {"approve_production": "poliverse_ai"}),
    (command.stamp, (BASELINE_REVISION,), None),
    (command.stamp, (BASELINE_REVISION,), {"approve_production": "poliverse_ai"}),
    (command.downgrade, ("0002_news_tables:0001_youtube_baseline",), None),
])
def test_offline_sql_for_protected_database_needs_the_same_evidence(monkeypatch, capsys, fn, args, x):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_ai"))
    with pytest.raises(MigrationSafetyError, match="approve_production|backup manifest"):
        fn(alembic_config(x), *args, sql=True)
    out = capsys.readouterr().out
    assert "CREATE TABLE" not in out and "DROP TABLE" not in out and "alembic_version" not in out


def test_offline_sql_for_undeclared_disposable_database_refused(monkeypatch):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_scratch"))
    with pytest.raises(MigrationSafetyError, match="disposable_database"):
        command.upgrade(alembic_config(), "head", sql=True)


def test_offline_sql_protected_upgrade_with_evidence(monkeypatch, capsys, tmp_path):
    from .test_migration_safety import write_manifest

    backup = tmp_path / "poliverse_ai.dump"
    backup.write_bytes(b"PGDMP fake archive bytes")
    x = {"approve_production": "poliverse_ai", "backup_manifest": write_manifest(tmp_path, backup),
         "approve_revision": NEWS_REVISION}
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_ai"))
    command.upgrade(alembic_config(x), f"{BASELINE_REVISION}:{NEWS_REVISION}", sql=True)
    out = capsys.readouterr().out
    assert "Alembic OFFLINE SQL: upgrade" in out and "[PROTECTED]" in out
    assert "CREATE TABLE news_articles" in out and "CREATE TABLE videos" not in out


def test_offline_news_downgrade_on_disposable_drops_only_news(monkeypatch, capsys):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_scratch"))
    config = alembic_config({"disposable_database": "poliverse_scratch"})
    command.downgrade(config, "0002_news_tables:0001_youtube_baseline", sql=True)
    out = capsys.readouterr().out
    assert "DROP TABLE news_analyses" in out and "DROP TABLE news_articles" in out
    for table in YOUTUBE_TABLES:
        assert f"DROP TABLE {table}" not in out


def test_offline_downgrade_below_baseline_refused(monkeypatch):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_scratch"))
    with pytest.raises(MigrationSafetyError, match="below the YouTube baseline"):
        command.downgrade(alembic_config({"disposable_database": "poliverse_scratch"}),
                          "0001_youtube_baseline:base", sql=True)


def test_redirecting_url_refused_before_anything(monkeypatch):
    # audit H1: the URL names a scratch database, libpq would connect to poliverse_ai
    monkeypatch.setenv("ALEMBIC_DATABASE_URL",
                       UNREACHABLE.format(name="poliverse_scratch") + "?dbname=poliverse_ai")
    for sql in (False, True):
        with pytest.raises(MigrationSafetyError, match="query parameters"):
            command.upgrade(alembic_config({"disposable_database": "poliverse_scratch"}), "head", sql=sql)


def test_env_requires_database_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")  # set but empty: .env does not override it
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_scratch"))
    with pytest.raises(MigrationSafetyError, match="DATABASE_URL is not set"):
        command.upgrade(alembic_config({"disposable_database": "poliverse_scratch"}), "head", sql=True)


# -----------------------------------------
# REAL ALEMBIC COMMANDS ARE CLASSIFIED CORRECTLY (audit L1)
# -----------------------------------------

def test_every_alembic_command_is_classified(engine, monkeypatch):
    import app.migration_safety as ms

    seen = []
    original = ms.classify_operation

    def spy(fn):
        seen.append(original(fn))
        return seen[-1]

    monkeypatch.setattr(ms, "classify_operation", spy)  # env.py imports it on each run

    def last(fn, *args, **kwargs):
        run(engine, fn, *args, **kwargs)
        return seen[-1]

    assert last(command.upgrade, BASELINE_REVISION) == "upgrade"
    assert last(command.stamp, BASELINE_REVISION) == "stamp"
    assert last(command.upgrade, NEWS_REVISION) == "upgrade"
    assert last(command.downgrade, BASELINE_REVISION) == "downgrade"
    assert last(command.current) == "read"
    assert last(command.history, indicate_current=True) == "read"
    assert last(command.ensure_version) == "ensure_version"
    assert "unknown" not in seen


@pytest.mark.parametrize("destination, approval", [
    ("0001_youtube_baseline:head", NEWS_REVISION),          # head is never approved
    (f"{BASELINE_REVISION}:{NEWS_REVISION}", None),         # no revision approval
    (f"{BASELINE_REVISION}:{NEWS_REVISION}", "0003_future"),  # unknown revision
])
def test_protected_upgrade_revision_is_pinned_through_alembic(monkeypatch, capsys, tmp_path,
                                                              destination, approval):
    # Real Alembic command line path (offline): review M1
    from .test_migration_safety import write_manifest

    backup = tmp_path / "poliverse_ai.dump"
    backup.write_bytes(b"PGDMP fake archive bytes")
    x = {"approve_production": "poliverse_ai", "backup_manifest": write_manifest(tmp_path, backup)}
    if approval:
        x["approve_revision"] = approval
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", UNREACHABLE.format(name="poliverse_ai"))
    with pytest.raises(MigrationSafetyError, match="approve_revision|not the approved revision"):
        command.upgrade(alembic_config(x), destination, sql=True)
    assert "CREATE TABLE" not in capsys.readouterr().out
