"""
News service / API integration tests on PostgreSQL - OPT-IN, and ONLY
on the disposable database named exactly "poliverse_phase1_test".

Skipped unless MIGRATION_TEST_DATABASE_URL and MIGRATION_TEST_CONFIRM
are set (same opt-in as test_migrations_postgres.py). Before anything
connects, the fixture requires:
  * the URL's database name is exactly REQUIRED_DATABASE,
  * MIGRATION_TEST_CONFIRM equals it,
  * migration_safety.describe_target() does not consider it protected
    (not DATABASE_URL's database, not on the protected list).
Otherwise the test FAILS without connecting.

Each test works inside its own new schema "migtest_news_<random>"
(search_path), creates the News tables there with Alembic only
(-x disposable_database), and drops ONLY that schema afterwards.
GNews is never called: the real client runs on a fake transport.
"""

import os
import threading
import uuid
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.migration_safety import BASELINE_REVISION, describe_target
from app.news_models import NewsAnalysis, NewsArticle
from app.services import news_service
from app.services.news_service import FetchCooldown

from .migration_helpers import NEWS_TABLES, YOUTUBE_TABLES, alembic_config
from .test_migrations_postgres import LIVE_SCHEMA_POSTGRES, SEED, youtube_objects
from .test_news_api import (
    FakeTransport,
    Harness,
    assert_news_error,
    gnews_article,
    json_ok,
)

REQUIRED_DATABASE = "poliverse_phase1_test"
APP_NAME = "poliverse_news_pgtest"

URL = os.getenv("MIGRATION_TEST_DATABASE_URL")
CONFIRM = os.getenv("MIGRATION_TEST_CONFIRM")

pytestmark = pytest.mark.skipif(
    not (URL and CONFIRM),
    reason="PostgreSQL News tests need MIGRATION_TEST_DATABASE_URL + MIGRATION_TEST_CONFIRM "
           f"for the disposable database {REQUIRED_DATABASE}.",
)


# -----------------------------------------
# GUARDED FIXTURES (checks run before any connection)
# -----------------------------------------

@pytest.fixture(scope="module")
def database():
    url = make_url(URL)
    if url.get_backend_name() != "postgresql":
        pytest.fail("MIGRATION_TEST_DATABASE_URL must be a PostgreSQL URL.")
    if url.database != REQUIRED_DATABASE or CONFIRM != REQUIRED_DATABASE:
        pytest.fail(f"Refusing: these tests run only on the database {REQUIRED_DATABASE!r}.")
    target = describe_target(URL, app_url=os.getenv("DATABASE_URL"), source="MIGRATION_TEST_DATABASE_URL")
    if target.protected or target.database != REQUIRED_DATABASE:
        pytest.fail(f"Refusing to test on {target.label}: {'; '.join(target.reasons)}")
    return target.database


def _engine(schema_name, time_zone="UTC"):
    return create_engine(
        URL, hide_parameters=True,
        connect_args={"options": f"-csearch_path={schema_name} -ctimezone={time_zone}",
                      "application_name": APP_NAME},
    )


@pytest.fixture
def pg_schema(database):
    name = f"migtest_news_{uuid.uuid4().hex[:12]}"
    admin = create_engine(URL, hide_parameters=True)
    with admin.connect() as connection:
        assert connection.execute(text("SELECT current_database()")).scalar() == REQUIRED_DATABASE
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{name}"'))
    engines = []

    def make(time_zone="UTC"):
        engine = _engine(name, time_zone)
        engines.append(engine)
        return engine

    try:
        yield make, name, database, admin
    finally:
        for engine in engines:
            engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))   # only this schema
        admin.dispose()


def migrate(engine, database, revision="head"):
    config = alembic_config({"disposable_database": database})
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


@pytest.fixture
def news_db(pg_schema):
    make, name, database, admin = pg_schema
    engine = make()
    migrate(engine, database)
    return engine, name, database, admin


def idle_in_transaction(admin):
    """Sessions of THIS test application that hold an open transaction."""
    with admin.connect() as connection:
        return connection.execute(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND application_name = :app AND state LIKE 'idle in transaction%'"
        ), {"app": APP_NAME}).scalar()


def rows(engine, model):
    with engine.connect() as connection:
        return connection.execute(select(model)).all()


# -----------------------------------------
# READINESS
# -----------------------------------------

def test_readiness_is_read_only_and_503_until_migrated(pg_schema):
    make, name, database, admin = pg_schema
    engine = make()
    h = Harness(engine)
    for response in (h.fetch(), h.articles(), h.summary()):
        assert_news_error(response, 503, "news_storage_unavailable")
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT count(*) FROM pg_tables WHERE schemaname = current_schema()")).scalar() == 0
    assert h.transport.calls == [] and h.cooldown.remaining("kcr") == 0

    migrate(engine, database)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        assert news_service.news_tables_ready(db) is True
    assert h.articles()["status"] == 200


def test_readiness_ignores_news_tables_outside_the_search_path(pg_schema):
    make, name, database, admin = pg_schema
    other = make()
    other_name = f"migtest_news_{uuid.uuid4().hex[:12]}"
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{other_name}"'))
    try:
        elsewhere = _engine(other_name)
        migrate(elsewhere, database)                       # News tables in ANOTHER schema
        elsewhere.dispose()
        with sessionmaker(bind=other)() as db:
            assert news_service.news_tables_ready(db) is False
    finally:
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{other_name}" CASCADE'))


# -----------------------------------------
# TRANSACTIONS AND CONNECTIONS
# -----------------------------------------

def test_no_connection_or_transaction_is_held_during_the_provider_call(news_db):
    engine, name, database, admin = news_db
    seen = {}

    def on_provider():
        seen["checked_out"] = engine.pool.checkedout()
        seen["idle_in_tx"] = idle_in_transaction(admin)

    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)]), on_call=on_provider))
    assert h.fetch()["status"] == 200
    assert seen == {"checked_out": 0, "idle_in_tx": 0}
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0
    assert len(rows(engine, NewsArticle)) == 2


def test_real_constraint_failure_rolls_back_everything(news_db, monkeypatch):
    engine, name, database, admin = news_db
    real = news_service.analyze_article
    calls = {"n": 0}

    def second_breaks_a_check_constraint(*args, **kwargs):
        calls["n"] += 1
        result = real(*args, **kwargs)
        if calls["n"] == 2:   # violates ck_news_analyses_sentiment in PostgreSQL
            object.__setattr__(result, "sentiment", "Happy")
        return result

    monkeypatch.setattr(news_service, "analyze_article", second_breaks_a_check_constraint)
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2), gnews_article(3)])))
    with pytest.raises(Exception) as info:             # IntegrityError -> 500, re-raised
        h.fetch()
    assert "ck_news_analyses_sentiment" in str(info.value)
    assert rows(engine, NewsArticle) == [] and rows(engine, NewsAnalysis) == []
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0
    assert h.cooldown.remaining("kcr") > 0


def test_provider_failure_leaves_no_rows_and_no_open_transaction(news_db):
    engine, name, database, admin = news_db
    h = Harness(engine, FakeTransport((503, {"retry-after": "inf"}, b"")))
    response = h.fetch()
    assert response["status"] == 502 and response["json"]["retry_after_seconds"] is None
    assert rows(engine, NewsArticle) == []
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


# -----------------------------------------
# DATES, OFFSETS AND ORDERING
# -----------------------------------------

def test_date_filters_compare_instants_with_any_offset_and_session_zone(pg_schema):
    make, name, database, admin = pg_schema
    engine = make("America/New_York")                  # session zone must not matter
    migrate(engine, database)
    articles = [
        gnews_article(1, published="2026-12-10T20:00:00Z"),
        gnews_article(2, published="2026-12-10T21:00:00Z"),
        gnews_article(3, published=None),
    ]
    h = Harness(engine, FakeTransport(json_ok(articles)))
    assert h.fetch()["status"] == 200

    def ids(**query):
        response = h.articles(**query)
        assert response["status"] == 200, response
        return [a["id"] for a in response["json"]["articles"]]

    # 2026-12-11T01:30+05:30 == 2026-12-10T20:00Z (inclusive bound)
    assert ids(published_from="2026-12-11T01:30:00+05:30") == [2, 1]
    assert ids(published_from="2026-12-11T01:30:01+05:30") == [2]
    assert ids(published_to="2026-12-10T15:00:00-05:00") == [1]      # == 20:00Z
    assert ids(published_from="2026-12-10T20:30:00Z", published_to="2026-12-11T02:30:00+05:30") == [2]
    assert h.summary(published_from="2026-12-11T01:30:01+05:30")["json"]["articles"] == 1
    # unknown publication time is excluded by any date filter, included without one
    assert 3 in ids() and 3 not in ids(published_from="2000-01-01T00:00:00Z")

    # The value is an aware instant (its offset may follow the session zone).
    published = h.articles()["json"]["articles"][0]["published_at"]
    parsed = datetime.fromisoformat(published.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert parsed == datetime(2026, 12, 10, 21, tzinfo=timezone.utc)


def test_unknown_publication_time_sorts_last_then_newest_id(news_db):
    engine, name, database, admin = news_db
    articles = [
        gnews_article(1, published=None),
        gnews_article(2, published="2026-12-01T00:00:00Z"),
        gnews_article(3, published=None),
        gnews_article(4, published="2026-12-05T00:00:00Z"),
    ]
    h = Harness(engine, FakeTransport(json_ok(articles)))
    assert h.fetch()["status"] == 200
    with engine.connect() as connection:
        by_url = dict(connection.execute(select(NewsArticle.article_url, NewsArticle.id)).all())
    order = [a["id"] for a in h.articles()["json"]["articles"]]
    expected = [by_url[f"https://news.example.com/story-{n}"] for n in (4, 2)]
    expected += sorted((by_url[f"https://news.example.com/story-{n}"] for n in (1, 3)), reverse=True)
    assert order == expected
    page2 = h.articles(page=2, page_size=3)["json"]
    assert page2["total"] == 4 and [a["id"] for a in page2["articles"]] == expected[3:]


# -----------------------------------------
# CONCURRENCY
# -----------------------------------------

def test_concurrent_fetches_for_different_targets_store_one_article(news_db, monkeypatch):
    engine, name, database, admin = news_db
    for round_ in range(5):
        url = f"https://news.example.com/shared-{round_}"
        shared = gnews_article(100 + round_, url=url, title=f"KCR and Congress clash in assembly {round_}")
        start = threading.Barrier(2, timeout=20)
        real_upsert = news_service.upsert_article

        def synchronized_upsert(db, article, _real=real_upsert, _start=start):
            _start.wait()                               # both inserts start together
            return _real(db, article)

        monkeypatch.setattr(news_service, "upsert_article", synchronized_upsert)
        h = Harness(engine, FakeTransport(json_ok([shared])))
        results = {}
        threads = [threading.Thread(target=lambda t=t: results.update({t: h.fetch(t)}))
                   for t in ("KCR", "Congress")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert {t: r["status"] for t, r in results.items()} == {"KCR": 200, "Congress": 200}, results
        assert sorted(r["json"]["created"] for r in results.values()) == [0, 1]
        assert sorted(r["json"]["updated"] for r in results.values()) == [0, 1]

        with engine.connect() as connection:
            article_ids = connection.execute(
                select(NewsArticle.id).where(NewsArticle.article_url == url)).scalars().all()
            assert len(article_ids) == 1
            targets = connection.execute(
                select(NewsAnalysis.target).where(NewsAnalysis.article_id == article_ids[0])).scalars().all()
            assert sorted(targets) == ["congress", "kcr"]
        assert len(h.transport.calls) == 2
        assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_concurrent_fetches_of_one_target_make_one_provider_call(news_db):
    engine, name, database, admin = news_db
    entered, release = threading.Event(), threading.Event()
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)]), gate=(entered, release)))
    first = {}
    worker = threading.Thread(target=lambda: first.update(h.fetch()))
    worker.start()
    try:
        assert entered.wait(20)
        assert idle_in_transaction(admin) == 0          # nothing open while GNews is waited on
        assert_news_error(h.fetch(), 429, "cooldown")
    finally:
        release.set()
        worker.join(30)
    assert first["status"] == 200 and len(h.transport.calls) == 1
    assert len(rows(engine, NewsArticle)) == 1


# -----------------------------------------
# YOUTUBE PRESERVATION
# -----------------------------------------

def test_news_endpoints_keep_youtube_schema_and_rows(pg_schema):
    make, name, database, admin = pg_schema
    engine = make()
    with engine.begin() as connection:
        for statement in LIVE_SCHEMA_POSTGRES + SEED:
            connection.execute(text(statement))
    config = alembic_config({"disposable_database": database})
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.stamp(config, BASELINE_REVISION)
    migrate(engine, database)

    def youtube_rows():
        with engine.connect() as connection:
            return {t: connection.execute(text(f"SELECT * FROM {t} ORDER BY id")).all() for t in YOUTUBE_TABLES}

    def sequences():
        with engine.connect() as connection:
            return {t: connection.execute(text(f"SELECT last_value, is_called FROM {t}_id_seq")).one()
                    for t in YOUTUBE_TABLES}

    before = (youtube_rows(), sequences(), youtube_objects(engine, name))
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)])))
    assert h.fetch()["status"] == 200
    assert h.articles()["json"]["total"] == 2 and h.summary()["json"]["articles"] == 2
    assert (youtube_rows(), sequences(), youtube_objects(engine, name)) == before
    with engine.connect() as connection:
        tables = set(connection.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")).scalars())
    assert tables == set(YOUTUBE_TABLES) | set(NEWS_TABLES) | {"alembic_version"}


# -----------------------------------------
# CRUD ROUND TRIP, CONSTRAINTS AND PROVIDER GATING ON POSTGRESQL
# (fake GNews transport only; the transport also asserts the key is
#  sent only in the X-Api-Key header)
# -----------------------------------------

def test_refetch_updates_rows_and_keeps_one_analysis_per_article_and_target(news_db):
    engine, name, database, admin = news_db
    articles = [gnews_article(1), gnews_article(2)]
    h = Harness(engine, FakeTransport(json_ok(articles)), cooldown=FetchCooldown(0))

    first = h.fetch("KCR")["json"]
    assert (first["created"], first["updated"]) == (2, 0)
    again = h.fetch("KCR")["json"]
    assert (again["created"], again["updated"]) == (0, 2)            # upsert, no duplicates
    other = h.fetch("BRS")["json"]
    assert (other["created"], other["updated"]) == (0, 2)            # same articles, another target

    assert len(rows(engine, NewsArticle)) == 2
    with engine.connect() as connection:
        per_target = dict(connection.execute(text(
            "SELECT target, count(*) FROM news_analyses GROUP BY target")).all())
        duplicates = connection.execute(text(
            "SELECT count(*) FROM (SELECT article_id, target FROM news_analyses "
            "GROUP BY article_id, target HAVING count(*) > 1) d")).scalar()
    assert per_target == {"kcr": 2, "brs": 2} and duplicates == 0

    listed = h.articles()["json"]                                    # retrieval through the API
    assert listed["target"] == "kcr" and listed["total"] == 2
    assert all(a["analysis"]["target"] == "kcr" for a in listed["articles"])
    assert all(a["fetched_at"].endswith("Z") or a["fetched_at"].endswith("+00:00")
               for a in listed["articles"])
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_foreign_key_and_unique_constraints_are_enforced(news_db):
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    engine, name, database, admin = news_db
    with Session(engine) as db:
        article = NewsArticle(provider="gnews", title="t", article_url="https://n.example/1",
                              content_hash="a" * 64, provider_article_id="g-1")
        db.add(article)
        db.flush()
        db.add(NewsAnalysis(article_id=article.id, target="kcr", target_mentioned=True))
        db.commit()
        article_id = article.id

    cases = [
        ("fk_news_analyses_article_id",
         lambda: NewsAnalysis(article_id=article_id + 100000, target="kcr", target_mentioned=True)),
        ("uq_news_articles_provider_url",
         lambda: NewsArticle(provider="gnews", title="t2", article_url="https://n.example/1",
                             content_hash="b" * 64, provider_article_id="g-2")),
        ("uq_news_analyses_article_target",
         lambda: NewsAnalysis(article_id=article_id, target="kcr", target_mentioned=False)),
    ]
    for constraint, make_row in cases:
        with Session(engine) as db:
            db.add(make_row())
            with pytest.raises(IntegrityError) as info:
                db.flush()
            assert constraint in str(info.value), constraint
            db.rollback()

    assert len(rows(engine, NewsArticle)) == 1 and len(rows(engine, NewsAnalysis)) == 1
    with engine.begin() as connection:                               # cascade still removes analyses
        connection.execute(text("DELETE FROM news_articles"))
    assert rows(engine, NewsAnalysis) == []
    assert idle_in_transaction(admin) == 0


def _quota_harness(engine, *responses, sleep=None):
    from datetime import datetime, timezone

    from app.services.news_service import ProviderQuotaGate
    from .test_news_api import StepClock

    clock = StepClock()
    return Harness(engine, FakeTransport(*responses), cooldown=FetchCooldown(900, clock=clock),
                   quota_gate=ProviderQuotaGate(clock=clock),
                   utc_now=lambda: datetime(2026, 12, 11, 18, 30, tzinfo=timezone.utc), sleep=sleep)


QUOTA_403 = (403, {"content-type": "application/json"},
             b'{"errors": ["Your daily quota of 100 requests is used up. The quota resets at 00:00 UTC."]}')


def test_confirmed_quota_stops_every_target_and_writes_nothing(news_db):
    engine, name, database, admin = news_db
    h = _quota_harness(engine, QUOTA_403, json_ok([gnews_article(1)]))
    first = h.fetch("KCR")
    assert_news_error(first, 429, "rate_limited")
    assert first["json"]["retry_after_seconds"] == 19800               # until 00:00 UTC
    assert h.quota_gate.remaining() == 19800.0
    for target in ("Revanth Reddy", "BRS", "Congress", "BJP"):
        assert_news_error(h.fetch(target), 429, "rate_limited")
    assert len(h.transport.calls) == 1                                 # one provider call in total
    assert rows(engine, NewsArticle) == [] and rows(engine, NewsAnalysis) == []
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_retry_after_quota_confirmation_is_not_sent_and_writes_nothing(news_db):
    engine, name, database, admin = news_db
    holder = {}

    def sleep(_seconds):                                               # quota confirmed during backoff
        holder["h"].quota_gate.close(19800)

    h = _quota_harness(engine, (429, {}, b""), json_ok([gnews_article(1)]), sleep=sleep)
    holder["h"] = h
    response = h.fetch("KCR")
    assert_news_error(response, 429, "rate_limited")
    assert len(h.transport.calls) == 1                                 # the retry was never sent
    assert h.cooldown.remaining("kcr") == 900.0                        # one attempt did go out
    assert rows(engine, NewsArticle) == []
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_ambiguous_403_and_ordinary_429_leave_the_gate_open_and_others_store(news_db):
    engine, name, database, admin = news_db
    h = _quota_harness(engine, (403, {}, b""), (429, {"retry-after": "30"}, b""),
                       json_ok([gnews_article(1), gnews_article(2)]))
    assert_news_error(h.fetch("KCR"), 502, "provider_auth")            # unclear 403: not quota
    assert_news_error(h.fetch("BRS"), 429, "rate_limited")             # per-second limit
    assert h.quota_gate.remaining() == 0.0
    assert h.fetch("BJP")["status"] == 200                             # gate open: stores normally
    assert len(rows(engine, NewsArticle)) == 2
    assert len(h.transport.calls) == 3
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


# -----------------------------------------
# SAFEGUARDS ON POSTGRESQL: script check, request budget, local-only guard
# (fake GNews transport only)
# -----------------------------------------

TELUGU_TITLE = "కేసీఆర్ బహిరంగ సభలో ప్రసంగం"
TELUGU_DESCRIPTION = "తెలంగాణ రాజకీయ వార్తలు"
ALL_TARGETS = ["KCR", "Revanth Reddy", "BRS", "Congress", "BJP"]
FIXED_UTC = datetime(2026, 12, 11, 18, 30, tzinfo=timezone.utc)


def _budget(limit):
    from app.services.news_service import DailyRequestBudget
    return DailyRequestBudget(limit, utc_now=lambda: FIXED_UTC)


def _checkouts(engine):
    counter = {"n": 0}
    event.listen(engine, "checkout", lambda *args: counter.__setitem__("n", counter["n"] + 1))
    return counter


def test_telugu_article_is_stored_byte_exact_and_not_analysed(news_db):
    engine, name, database, admin = news_db
    articles = [gnews_article(1, title=TELUGU_TITLE, description=TELUGU_DESCRIPTION, lang="en"),
                gnews_article(2, title="Leaders praise KCR for welfare schemes")]
    seen = []
    h = Harness(engine, FakeTransport(json_ok(articles)))
    real = h.deps.sentiment_fn
    h.deps.sentiment_fn = lambda text: (seen.append(text), real(text))[1]

    body = h.fetch()["json"]
    assert (body["created"], body["analyzed"], body["not_analyzed"]) == (2, 1, 1)
    assert len(seen) == 1 and "కే" not in seen[0]                       # Telugu never reached the model

    with engine.connect() as connection:
        title, description, language, chars, octets = connection.execute(text(
            "SELECT title, description, language, char_length(title), octet_length(title) "
            "FROM news_articles WHERE article_url = :url"), {"url": articles[0]["url"]}).one()
        analysis = connection.execute(text(
            "SELECT a.sentiment, a.sentiment_confidence, a.stance, a.stance_confidence, "
            "a.sentiment_model, a.stance_method, a.stance_reason, a.target_mentioned "
            "FROM news_analyses a JOIN news_articles n ON n.id = a.article_id "
            "WHERE n.article_url = :url"), {"url": articles[0]["url"]}).one()
    assert (title, description, language) == (TELUGU_TITLE, TELUGU_DESCRIPTION, "en")   # original kept
    assert chars == len(TELUGU_TITLE) and octets == len(TELUGU_TITLE.encode("utf-8")) > chars
    assert analysis[:6] == (None, None, None, None, None, None)          # CHECK constraints accept it
    assert "Telugu script" in analysis[6]

    listed = {a["title"]: a for a in h.articles()["json"]["articles"]}
    assert listed[TELUGU_TITLE]["analysis"]["sentiment"] is None
    assert listed["Leaders praise KCR for welfare schemes"]["analysis"]["sentiment"] == "Positive"
    summary = h.summary()["json"]
    assert summary["articles"] == 2 and summary["not_analyzed"] == 1
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_request_budget_caps_concurrent_fetches_and_stays_isolated(news_db, monkeypatch):
    engine, name, database, admin = news_db
    monkeypatch.setattr(news_service, "_request_budget", None)
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)])),
                request_budget=_budget(2))
    barrier = threading.Barrier(len(ALL_TARGETS))
    results = {}

    def run(target):
        barrier.wait(10)
        results[target] = h.fetch(target)

    threads = [threading.Thread(target=run, args=(t,)) for t in ALL_TARGETS]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    ok = sorted(news_service.resolve_news_target(t) for t, r in results.items() if r["status"] == 200)
    refused = [r for r in results.values() if r["status"] != 200]
    assert len(ok) == 2 and len(refused) == 3
    for response in refused:
        assert_news_error(response, 429, "rate_limited")
        assert "request budget" in response["json"]["message"]
    assert len(h.transport.calls) == 2 and h.request_budget.used() == 2
    assert len(rows(engine, NewsArticle)) == 2                       # concurrent upserts: no duplicates
    with engine.connect() as connection:
        targets = sorted(connection.execute(text("SELECT DISTINCT target FROM news_analyses")).scalars())
    assert targets == ok                                             # only admitted fetches wrote
    assert news_service._request_budget is None                      # process-wide budget untouched
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_budget_stops_retries_and_nothing_is_written(news_db):
    engine, name, database, admin = news_db
    h = Harness(engine, FakeTransport((503, {}, b""), (503, {}, b""), json_ok([gnews_article(1)])),
                request_budget=_budget(2))
    response = h.fetch()
    assert_news_error(response, 429, "rate_limited")
    assert response["json"]["retry_after_seconds"] == 19800          # until 00:00 UTC
    assert len(h.transport.calls) == 2 and h.request_budget.used() == 2
    assert rows(engine, NewsArticle) == [] and rows(engine, NewsAnalysis) == []
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


def test_quota_gate_and_budget_are_separate(news_db):
    from app.services.news_service import ProviderQuotaGate
    engine, name, database, admin = news_db
    quota_403 = (403, {}, b'{"errors": ["Your daily quota of 100 requests is used up."]}')
    h = Harness(engine, FakeTransport(quota_403), quota_gate=ProviderQuotaGate(),
                request_budget=_budget(10), utc_now=lambda: FIXED_UTC)
    assert_news_error(h.fetch("KCR"), 429, "rate_limited")
    for target in ALL_TARGETS[1:]:
        response = h.fetch(target)
        assert_news_error(response, 429, "rate_limited")
        assert "provider's daily quota" in response["json"]["message"]   # the gate, not the budget
    assert len(h.transport.calls) == 1 and h.request_budget.used() == 1   # the gate spends no budget
    assert rows(engine, NewsArticle) == []
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0


@pytest.mark.parametrize("client, headers", [
    (("192.168.1.20", 50000), []),
    (("127.0.0.1", 50000), [("X-Forwarded-For", "203.0.113.9")]),
    (("127.0.0.1", 50000), [("Origin", "https://evil.example")]),
])
def test_local_only_guard_refuses_before_any_database_work(pg_schema, client, headers):
    from .test_news_api import call
    make, name, database, admin = pg_schema
    engine = make()                                    # News tables NOT created: any DB work would 503
    checkouts = _checkouts(engine)
    h = Harness(engine)
    response = call(h.app, "POST", "/news/fetch", body={"target": "KCR"}, client=client, headers=headers)
    assert_news_error(response, 403, "fetch_not_allowed")
    assert checkouts["n"] == 0                         # no connection was even taken from the pool
    assert h.transport.calls == [] and h.request_budget.used() == 0 and h.cooldown.remaining("kcr") == 0
    # the reading endpoints are not guarded (here they report the missing tables)
    listing = call(h.app, "GET", "/news/articles", query={"target": "KCR"}, client=client, headers=headers)
    assert_news_error(listing, 503, "news_storage_unavailable")


def test_news_never_mixes_with_youtube_data(pg_schema):
    from .test_news_api import call
    make, name, database, admin = pg_schema
    engine = make()
    with engine.begin() as connection:
        for statement in LIVE_SCHEMA_POSTGRES + SEED:
            connection.execute(text(statement))
    config = alembic_config({"disposable_database": database})
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.stamp(config, BASELINE_REVISION)
    migrate(engine, database)

    def youtube_state():
        with engine.connect() as connection:
            data = {t: connection.execute(text(f"SELECT * FROM {t} ORDER BY id")).all() for t in YOUTUBE_TABLES}
            seqs = {t: connection.execute(text(f"SELECT last_value, is_called FROM {t}_id_seq")).one()
                    for t in YOUTUBE_TABLES}
        return data, seqs, youtube_objects(engine, name)

    before = youtube_state()
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1, title=TELUGU_TITLE, lang="en"),
                                               gnews_article(2), gnews_article(3)])),
                request_budget=_budget(3), cooldown=FetchCooldown(0))
    assert h.fetch("KCR")["status"] == 200
    assert h.fetch("BRS")["status"] == 200
    assert_news_error(call(h.app, "POST", "/news/fetch", body={"target": "BJP"},
                           client=("10.0.0.5", 1)), 403, "fetch_not_allowed")
    assert h.fetch("Congress")["status"] == 200
    assert_news_error(h.fetch("BJP"), 429, "rate_limited")                # budget of 3 used
    assert youtube_state() == before                                       # rows, sequences, objects

    with engine.connect() as connection:
        links = connection.execute(text(
            "SELECT conrelid::regclass::text, confrelid::regclass::text FROM pg_constraint "
            "WHERE contype = 'f' AND (conrelid::regclass::text IN ('news_articles', 'news_analyses') "
            "OR confrelid::regclass::text IN ('news_articles', 'news_analyses'))")).all()
        youtube_comment_count = connection.execute(text("SELECT count(*) FROM comments")).scalar()
    assert links == [("news_analyses", "news_articles")]                   # the only FK: inside News
    assert youtube_comment_count == len(before[0]["comments"]) > 0          # comments untouched
    summary = h.summary()["json"]
    assert summary["articles"] == 3 and summary["not_analyzed"] == 1      # ARTICLE counts only
    assert not any("comment" in key for key in summary)
    assert engine.pool.checkedout() == 0 and idle_in_transaction(admin) == 0
