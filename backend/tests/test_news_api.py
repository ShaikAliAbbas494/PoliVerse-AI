"""
News API tests (app/routers/news_router.py, app/services/news_service.py).

Fully offline:
* Every database is an SQLite file in a pytest temporary folder. The
  News tables are created ONLY by the Alembic migrations (never
  create_all); backend/.env and PostgreSQL are never used.
* GNews is never called: the real GNewsClient runs with a fake
  transport (no socket) and a dummy key.
* The sentiment model is replaced by a stub.
* httpx is not installed, so requests go through a minimal ASGI
  driver (call()) into a FastAPI app that mounts only the News router.
  main.py is not imported and is not changed.
"""

import asyncio
import json
import threading
from datetime import datetime, timezone
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import sessionmaker

from app.database import get_db
from app.news_models import NewsAnalysis, NewsArticle
from app.news_schemas import NewsAnalysisOut, NewsArticleOut, NewsError
from app.routers import news_router
from app.services import news_service
from app.services.gnews_client import (
    MAX_REPORTED_RETRY_AFTER,
    GNewsClient,
    TransportResponse,
    bounded_retry_after,
)
from app.services.news_service import (
    DEFAULT_COOLDOWN_SECONDS,
    CooldownActive,
    DailyRequestBudget,
    FetchCooldown,
    FetchDependencies,
    ProviderQuotaGate,
    cooldown_seconds_from_env,
)

from .migration_helpers import (
    BACKEND,
    NEWS_TABLES,
    YOUTUBE_TABLES,
    create_live_schema,
    stamp,
    tables,
    upgrade,
    youtube_rows,
)

TEST_KEY = "test-key-not-real-0001"


# -----------------------------------------
# ASGI DRIVER (no httpx, no network)
# -----------------------------------------

def call(app, method, path, *, query=None, body=None, client=("127.0.0.1", 50000), headers=(),
         content_type="application/json"):
    async def run():
        payload = b"" if body is None else json.dumps(body).encode()
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": urlencode(query or {}).encode(), "root_path": "",
            "headers": [(b"host", b"testserver"), (b"content-type", content_type.encode()),
                        (b"content-length", str(len(payload)).encode())]
                       + [(name.lower().encode(), value.encode()) for name, value in headers],
            "client": client, "server": ("testserver", 80),
        }
        messages = [{"type": "http.request", "body": payload, "more_body": False}]
        response = {"status": None, "headers": {}, "body": b""}

        async def receive():
            return messages.pop(0) if messages else {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                response["status"] = message["status"]
                response["headers"] = {k.decode().lower(): v.decode() for k, v in message["headers"]}
            elif message["type"] == "http.response.body":
                response["body"] += message.get("body", b"")

        await app(scope, receive, send)
        response["json"] = json.loads(response["body"]) if response["body"] else None
        return response

    return asyncio.run(run())


# -----------------------------------------
# FAKE GNEWS (real client, fake transport)
# -----------------------------------------

def gnews_article(n, *, title=None, url=None, lang="en", description=None, published="2026-12-10T08:00:00Z"):
    return {
        "id": f"id-{n}",
        "title": title or f"KCR speaks at rally number {n}",
        "description": description if description is not None else f"Report {n} about KCR and Telangana.",
        "url": url or f"https://news.example.com/story-{n}",
        "publishedAt": published,
        "lang": lang,
        "source": {"name": "Example Daily", "url": "https://news.example.com"},
        "content": "BODY MUST NEVER BE STORED",
    }


def ok_body(articles, total=None):
    return json.dumps({"totalArticles": len(articles) if total is None else total,
                       "articles": articles}).encode()


class FakeTransport:
    """Records every request; answers from a queue of (status, headers, body)."""

    def __init__(self, *responses, gate=None, on_call=None):
        self.responses = list(responses)
        self.calls = []
        self.gate = gate  # (entered, release) events, for concurrency tests
        self.on_call = on_call  # observer, e.g. of the connection pool

    def __call__(self, host, path, connect_timeout, read_timeout, max_bytes, headers):
        assert set(headers) == {"X-Api-Key"} and headers["X-Api-Key"] not in path   # key: header only
        self.calls.append((host, path))
        if self.on_call:
            self.on_call()
        if self.gate:
            entered, release = self.gate
            entered.set()
            assert release.wait(10)
        status, headers, body = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(status, Exception):
            raise status
        return TransportResponse(status=status, headers=headers, body=body)


def json_ok(articles, total=None):
    return (200, {"content-type": "application/json"}, ok_body(articles, total))


def stub_sentiment(text):
    lowered = text.lower()
    if "praise" in lowered:
        return {"sentiment": "Positive", "confidence": 0.91}
    if "criticis" in lowered:
        return {"sentiment": "Negative", "confidence": 0.82}
    return {"sentiment": "Neutral", "confidence": 0.66}


# -----------------------------------------
# FIXTURES
# -----------------------------------------

def make_engine(path):
    """SQLite usable from FastAPI's threadpool; FKs on; transactional DDL."""
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys = ON")

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    return engine


@pytest.fixture
def blank_engine(tmp_path):
    engine = make_engine(tmp_path / "news.db")
    yield engine
    engine.dispose()


@pytest.fixture
def engine(blank_engine):
    upgrade(blank_engine, "head")          # Alembic only: never create_all
    return blank_engine


class Harness:
    def __init__(self, engine, transport=None, cooldown=None, key=TEST_KEY, quota_gate=None, utc_now=None,
                 sleep=None, request_budget=None):
        self.engine = engine
        self.transport = transport or FakeTransport(json_ok([gnews_article(1)]))
        self.cooldown = cooldown or FetchCooldown(600)
        self.factories = 0
        Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

        def get_test_db():
            db = Session()
            try:
                yield db
            finally:
                db.close()

        def client_factory():
            self.factories += 1
            extra = {"clock": utc_now} if utc_now else {}
            return GNewsClient(api_key=key, transport=self.transport, sleep=sleep or (lambda _s: None), **extra)

        self.quota_gate = quota_gate or ProviderQuotaGate()   # never the process-wide gate
        # never the process-wide budget; the default limit, on the test's clock if it has one
        self.request_budget = request_budget or DailyRequestBudget(**({"utc_now": utc_now} if utc_now else {}))
        self.deps = FetchDependencies(client_factory=client_factory, cooldown=self.cooldown,
                                      sentiment_fn=stub_sentiment, quota_gate=self.quota_gate,
                                      request_budget=self.request_budget)
        self.app = FastAPI()
        self.app.include_router(news_router.router)
        self.app.dependency_overrides[get_db] = get_test_db
        self.app.dependency_overrides[news_router.get_fetch_dependencies] = lambda: self.deps

    def fetch(self, target="KCR", **extra):
        return call(self.app, "POST", "/news/fetch", body={"target": target, **extra})

    def articles(self, **query):
        return call(self.app, "GET", "/news/articles", query={"target": "KCR", **query})

    def summary(self, **query):
        return call(self.app, "GET", "/news/summary", query={"target": "KCR", **query})


def assert_news_error(response, status, kind):
    assert response["status"] == status, response
    NewsError.model_validate(response["json"])
    assert response["json"]["error"] == kind
    text = json.dumps(response["json"])
    assert TEST_KEY not in text and "apikey" not in text.lower() and "gnews.io" not in text


# -----------------------------------------
# 1. SCHEMA MAPPING: stance_confidence -> stance_rule_score
# -----------------------------------------

def _orm_analysis(**overrides):
    values = dict(target="kcr", target_mentioned=True, sentiment="Negative", sentiment_confidence=0.8,
                  stance="Oppose", stance_confidence=0.85, stance_reason="r",
                  sentiment_model="m", stance_method="keyword_rules_comment_tuned_v1",
                  analyzed_at=datetime(2026, 12, 11, tzinfo=timezone.utc))
    values.update(overrides)
    return NewsAnalysis(**values)


def test_orm_stance_confidence_maps_to_stance_rule_score():
    out = NewsAnalysisOut.model_validate(_orm_analysis())
    assert out.stance_rule_score == 0.85
    dumped = out.model_dump()
    assert dumped["stance_rule_score"] == 0.85
    assert "stance_confidence" not in dumped
    assert "stance_confidence" not in out.model_dump_json()


def test_mapping_keeps_null_and_validates_range():
    assert NewsAnalysisOut.model_validate(
        _orm_analysis(stance=None, stance_confidence=None)).stance_rule_score is None
    with pytest.raises(ValueError):
        NewsAnalysisOut.model_validate(_orm_analysis(stance_confidence=1.5))


def test_api_name_is_also_accepted_and_is_the_only_published_name():
    data = NewsAnalysisOut.model_validate(_orm_analysis()).model_dump()
    assert NewsAnalysisOut.model_validate(data).stance_rule_score == 0.85
    properties = NewsAnalysisOut.model_json_schema(mode="serialization")["properties"]
    assert "stance_rule_score" in properties and "stance_confidence" not in properties


def test_article_out_carries_only_the_given_analysis():
    article = NewsArticle(id=7, provider="gnews", title="t", article_url="https://e.example/a",
                          content_hash="0" * 64, fetched_at=datetime(2026, 12, 11, tzinfo=timezone.utc))
    out = news_service.article_out(article, _orm_analysis())
    assert isinstance(out, NewsArticleOut)
    assert out.analysis.stance_rule_score == 0.85
    assert news_service.article_out(article, None).analysis is None


def test_openapi_documents_stance_rule_score_and_error_bodies():
    app = FastAPI()
    app.include_router(news_router.router)
    spec = app.openapi()
    assert {"/news/fetch", "/news/articles", "/news/summary"} <= set(spec["paths"])
    schemas = json.dumps(spec["components"]["schemas"])
    assert "stance_rule_score" in schemas and "stance_confidence" not in schemas
    for status in ("400", "429", "502", "503"):
        assert status in spec["paths"]["/news/fetch"]["post"]["responses"]


# -----------------------------------------
# 2. ENDPOINTS
# -----------------------------------------

def test_fetch_stores_and_analyses_articles(engine):
    articles = [
        gnews_article(1, title="Leaders praise KCR for welfare schemes"),
        gnews_article(2, title="Opposition criticises KCR over delays"),
        gnews_article(3, title="Heavy rain expected in Hyderabad", description="Weather update."),
        gnews_article(4, title="KCR సభ", lang="te", description="తెలుగు వార్త"),
        gnews_article(5, url="javascript:alert(1)"),          # unsafe URL: rejected
        {"title": "", "url": "https://news.example.com/x"},     # malformed: rejected by client
    ]
    h = Harness(engine, FakeTransport(json_ok(articles)))
    response = h.fetch("KCR", max_results=10)

    assert response["status"] == 200, response
    body = response["json"]
    assert body["target"] == "kcr" and body["provider"] == "gnews"
    assert (body["received"], body["rejected"], body["created"], body["updated"]) == (6, 2, 4, 0)
    assert (body["analyzed"], body["not_analyzed"]) == (3, 1)
    assert "not public opinion" in body["scope"]

    host, path = h.transport.calls[0]
    assert host == "gnews.io" and "max=10" in path and "in=title%2Cdescription" in path
    with engine.connect() as connection:
        stored = connection.execute(select(NewsArticle.title, NewsArticle.description)).all()
    assert len(stored) == 4
    assert not any("BODY MUST NEVER BE STORED" in (d or "") for _, d in stored)


def test_fetch_twice_updates_instead_of_duplicating(engine):
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)])),
                cooldown=FetchCooldown(0))
    assert h.fetch()["json"]["created"] == 2
    second = h.fetch()["json"]
    assert (second["created"], second["updated"]) == (0, 2)
    with engine.connect() as connection:
        assert connection.execute(select(NewsAnalysis)).all().__len__() == 2


def test_fetch_request_validation(engine):
    h = Harness(engine)
    assert h.fetch(max_results=11)["status"] == 422                # limit stays 10
    assert h.fetch(max_results=0)["status"] == 422
    assert h.fetch(language="te")["status"] == 422                 # English only
    assert call(h.app, "POST", "/news/fetch", body={"target": "KCR", "extra": 1})["status"] == 422
    assert_news_error(h.fetch("Somebody Else"), 400, "invalid_request")
    assert h.transport.calls == []


def test_articles_endpoint_pages_newest_first_with_target_analysis(engine):
    articles = [gnews_article(n, published=f"2026-12-0{n}T10:00:00Z") for n in (1, 2, 3)]
    articles.append(gnews_article(4, published=None))
    h = Harness(engine, FakeTransport(json_ok(articles)))
    assert h.fetch()["status"] == 200

    first = h.articles(page=1, page_size=2)
    assert first["status"] == 200
    page = first["json"]
    assert page["total"] == 4 and page["target"] == "kcr"
    assert [a["id"] for a in page["articles"]] == [3, 2]
    analysis = page["articles"][0]["analysis"]
    assert analysis["target"] == "kcr" and "stance_rule_score" in analysis
    assert "stance_confidence" not in json.dumps(page)
    last = h.articles(page=2, page_size=2)["json"]["articles"]
    assert [a["id"] for a in last] == [1, 4]                       # unknown date last

    with engine.connect() as connection:
        stored = connection.execute(select(NewsAnalysis.stance_confidence).where(NewsAnalysis.article_id == 3)).scalar_one()
    assert analysis["stance_rule_score"] == stored

    window = h.articles(published_from="2026-12-02T00:00:00Z", published_to="2026-12-02T23:59:59Z")["json"]
    assert [a["id"] for a in window["articles"]] == [2]
    assert h.articles(target="BJP")["json"]["total"] == 0          # other targets see nothing
    assert_news_error(h.articles(published_from="2026-12-02T00:00:00"), 400, "invalid_request")
    assert_news_error(h.articles(published_from="2026-12-03T00:00:00Z",
                                 published_to="2026-12-01T00:00:00Z"), 400, "invalid_request")
    assert h.articles(page_size=51)["status"] == 422
    assert_news_error(h.articles(target="nobody"), 400, "invalid_request")


def test_summary_counts_articles_not_comments(engine):
    articles = [
        gnews_article(1, title="Leaders praise KCR"),
        gnews_article(2, title="Critics criticise KCR"),
        gnews_article(3, title="KCR attends meeting"),
        gnews_article(4, title="Heavy rain in Hyderabad", description="Weather."),
        gnews_article(5, title="KCR సభ", lang="te", description="తెలుగు"),
    ]
    h = Harness(engine, FakeTransport(json_ok(articles)))
    assert h.fetch()["status"] == 200

    response = h.summary()
    assert response["status"] == 200
    s = response["json"]
    assert s["articles"] == 5
    assert s["articles_mentioning_target"] == 4
    assert s["analyzed_mentioning_target"] == 3
    assert s["not_analyzed"] == 1
    assert s["sentiment"] == {"Positive": 1, "Neutral": 1, "Negative": 1}
    assert sum(s["stance"].values()) == 3
    assert set(s["stance"]) == {"Support", "Oppose", "Neutral", "Uncertain", "No Political Stance"}
    assert "not public opinion" in s["scope"] and "not_analyzed" in s["definitions"]
    assert "comment" not in json.dumps({k: v for k, v in s.items() if k != "scope"}).lower()

    empty = h.summary(target="Congress")["json"]
    assert empty["articles"] == 0 and empty["sentiment"] == {"Positive": 0, "Neutral": 0, "Negative": 0}


# -----------------------------------------
# 3. MISSING NEWS TABLES -> 503, nothing created
# -----------------------------------------

def test_every_endpoint_returns_503_when_news_tables_are_missing(blank_engine):
    h = Harness(blank_engine)
    for response in (h.fetch(), h.articles(), h.summary()):
        assert_news_error(response, 503, "news_storage_unavailable")
        assert "never created automatically" in response["json"]["message"]
    assert tables(blank_engine) == set()                             # nothing was created
    assert h.transport.calls == [] and h.factories == 0              # no provider call
    assert h.cooldown.remaining("kcr") == 0                          # no cooldown started


def test_503_on_a_youtube_only_database_leaves_youtube_untouched(blank_engine):
    create_live_schema(blank_engine, seed=True)
    before_rows, before_tables = youtube_rows(blank_engine), tables(blank_engine)
    h = Harness(blank_engine)
    for response in (h.fetch(), h.articles(), h.summary()):
        assert_news_error(response, 503, "news_storage_unavailable")
    assert tables(blank_engine) == before_tables
    assert not tables(blank_engine) & set(NEWS_TABLES)
    assert youtube_rows(blank_engine) == before_rows


def test_503_when_only_one_news_table_exists(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE news_analyses")
    h = Harness(engine)
    assert_news_error(h.summary(), 503, "news_storage_unavailable")
    assert "news_analyses" not in tables(engine)


def test_fetch_keeps_youtube_data_unchanged(blank_engine):
    create_live_schema(blank_engine, seed=True)
    stamp(blank_engine, "0001_youtube_baseline")
    upgrade(blank_engine, "head")
    before = youtube_rows(blank_engine)
    h = Harness(blank_engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)])))
    assert h.fetch()["status"] == 200
    assert h.summary()["json"]["articles"] == 2
    assert youtube_rows(blank_engine) == before
    assert set(YOUTUBE_TABLES) <= tables(blank_engine)


# -----------------------------------------
# 4. COOLDOWN
# -----------------------------------------

def test_second_fetch_of_a_target_is_refused_with_429(engine):
    clock = [1000.0]
    h = Harness(engine, cooldown=FetchCooldown(900, clock=lambda: clock[0]))
    assert h.fetch()["status"] == 200
    refused = h.fetch()
    assert_news_error(refused, 429, "cooldown")
    assert refused["json"]["retry_after_seconds"] == 900
    assert refused["headers"]["retry-after"] == "900"
    assert len(h.transport.calls) == 1                               # no second provider call

    assert h.fetch("Congress")["status"] == 200                      # per target
    assert h.articles()["status"] == 200 and h.summary()["status"] == 200   # reads unaffected

    clock[0] += 899
    assert_news_error(h.fetch(), 429, "cooldown")
    clock[0] += 1.5
    assert h.fetch()["status"] == 200
    assert len(h.transport.calls) == 3


def test_aliases_share_one_cooldown(engine):
    h = Harness(engine)
    assert h.fetch("KCR")["status"] == 200
    assert_news_error(h.fetch("kcr"), 429, "cooldown")
    assert_news_error(h.fetch("K Chandrasekhar Rao"), 429, "cooldown")


def test_concurrent_fetches_of_one_target_make_one_provider_call(engine):
    entered, release = threading.Event(), threading.Event()
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)]), gate=(entered, release)))
    first = {}
    worker = threading.Thread(target=lambda: first.update(h.fetch()))
    worker.start()
    try:
        assert entered.wait(10)                                      # first is inside GNews
        second = h.fetch()
        assert_news_error(second, 429, "cooldown")
        assert "already running" in second["json"]["message"]
    finally:
        release.set()
        worker.join(10)
    assert first["status"] == 200
    assert len(h.transport.calls) == 1


def test_cooldown_reservation_is_thread_safe():
    cooldown = FetchCooldown(60)
    barrier = threading.Barrier(24)
    won, refused = [], []

    def attempt():
        barrier.wait()
        try:
            won.append(cooldown.reserve("kcr"))
        except CooldownActive as active:
            refused.append(active.in_progress)

    threads = [threading.Thread(target=attempt) for _ in range(24)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(won) == 1 and len(refused) == 23 and all(refused)
    cooldown.finish("kcr", won[0], provider_called=True)
    with pytest.raises(CooldownActive) as info:
        cooldown.reserve("kcr")
    assert not info.value.in_progress and 59 <= info.value.retry_after_seconds <= 60


def test_stale_token_cannot_release_a_newer_reservation():
    cooldown = FetchCooldown(0)
    token = cooldown.reserve("kcr")
    cooldown.finish("kcr", token, provider_called=False)
    newer = cooldown.reserve("kcr")
    cooldown.finish("kcr", token, provider_called=False)            # stale: ignored
    with pytest.raises(CooldownActive):
        cooldown.reserve("kcr")
    cooldown.finish("kcr", newer, provider_called=False)
    cooldown.reserve("kcr")


def test_cooldown_configuration():
    assert DEFAULT_COOLDOWN_SECONDS == 900
    assert cooldown_seconds_from_env({}) == 900
    assert cooldown_seconds_from_env({"NEWS_FETCH_COOLDOWN_SECONDS": "120"}) == 120
    assert cooldown_seconds_from_env({"NEWS_FETCH_COOLDOWN_SECONDS": "0"}) == 0
    for bad in ("-5", "abc", "nan", "inf", "86401"):
        assert cooldown_seconds_from_env({"NEWS_FETCH_COOLDOWN_SECONDS": bad}) == 900, bad
    with pytest.raises(ValueError):
        FetchCooldown(-1)


def test_process_cooldown_is_a_single_shared_instance(monkeypatch):
    monkeypatch.setattr(news_service, "_cooldown", None)
    monkeypatch.setenv("NEWS_FETCH_COOLDOWN_SECONDS", "42")
    first = news_service.get_fetch_cooldown()
    assert first is news_service.get_fetch_cooldown() and first.seconds == 42


# -----------------------------------------
# 5. PROVIDER FAILURES AND MALFORMED RESPONSES
# -----------------------------------------

@pytest.mark.parametrize("response, status, kind", [
    ((401, {}, b'{"errors":["bad key"]}'), 502, "provider_auth"),
    ((403, {}, b'{"errors":["Your account email address is not verified."]}'), 502, "provider_auth"),
    ((400, {}, b'{"errors":["The API key is malformed: an API key is 32 characters"]}'), 502, "provider_auth"),
    ((403, {}, b'{"errors":["Your daily quota of 100 requests is used up."]}'), 429, "rate_limited"),
    ((403, {}, b""), 502, "provider_auth"),                      # unclear 403: never assumed quota
    ((500, {}, b"oops"), 502, "provider_unavailable"),
    ((418, {}, b""), 502, "provider_unavailable"),
    ((200, {"content-type": "text/html"}, b"<html>"), 502, "invalid_provider_response"),
    ((200, {"content-type": "application/json"}, b"{not json"), 502, "invalid_provider_response"),
    ((200, {"content-type": "application/json"}, b'{"totalArticles": 1}'), 502, "invalid_provider_response"),
    ((200, {"content-type": "application/json"}, b'{"totalArticles": -1, "articles": []}'), 502,
     "invalid_provider_response"),
    ((200, {"content-type": "application/json"}, b"[]"), 502, "invalid_provider_response"),
])
def test_provider_failures_map_to_safe_errors(engine, response, status, kind):
    h = Harness(engine, FakeTransport(response))
    result = h.fetch()
    assert_news_error(result, status, kind)
    assert h.cooldown.remaining("kcr") > 0           # the provider may have counted it
    with engine.connect() as connection:
        assert connection.execute(select(NewsArticle)).all() == []


@pytest.mark.parametrize("provider_retry_after, reported, cooldown_seconds", [
    ("3600", 3600, 3600.0),          # longer than the 60 s default: honoured
    ("86400", 86400, 86400.0),       # exactly the 24 h safety cap
    ("999999", 86400, 86400.0),      # beyond the cap: clamped to it
    ("30", 30, 60.0),                # shorter than the default: the default applies
])
def test_provider_rate_limit_uses_its_retry_after_when_longer(engine, provider_retry_after, reported,
                                                               cooldown_seconds):
    # Fixed clock: the cooldown deadline and remaining() are exact (no wall-clock drift).
    h = Harness(engine, FakeTransport((429, {"retry-after": provider_retry_after}, b"")),
                cooldown=FetchCooldown(60, clock=lambda: 1000.0))
    result = h.fetch()
    assert_news_error(result, 429, "rate_limited")
    assert result["json"]["retry_after_seconds"] == reported
    assert result["headers"]["retry-after"] == str(reported)
    assert h.cooldown.remaining("kcr") == cooldown_seconds


@pytest.mark.parametrize("error", [TimeoutError("slow"), ConnectionResetError("reset")])
def test_timeouts_and_network_errors(engine, error):
    h = Harness(engine, FakeTransport((error, {}, b"")))
    assert_news_error(h.fetch(), 502, "provider_unavailable")
    assert len(h.transport.calls) == 1                # not retried


def test_missing_key_is_503_without_request_or_cooldown(engine, monkeypatch):
    monkeypatch.delenv("GNEWS_API_KEY", raising=False)
    h = Harness(engine)
    h.deps.client_factory = news_service.default_client_factory   # the real factory, no key
    result = h.fetch()
    assert_news_error(result, 503, "not_configured")
    assert "GNEWS_API_KEY" in result["json"]["message"]
    assert h.transport.calls == [] and h.cooldown.remaining("kcr") == 0


def test_secrets_never_reach_the_response(engine):
    body = (500, {}, f"failed for https://gnews.io/api/v4/search?apikey={TEST_KEY}".encode())
    h = Harness(engine, FakeTransport(body))
    assert_news_error(h.fetch(), 502, "provider_unavailable")


def test_empty_provider_result_is_a_successful_zero(engine):
    h = Harness(engine, FakeTransport(json_ok([])))
    body = h.fetch()["json"]
    assert (body["received"], body["created"], body["analyzed"]) == (0, 0, 0)
    assert h.articles()["json"]["total"] == 0


def test_analysis_failure_keeps_the_article_unanalysed(engine):
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)])))

    def broken(_text):
        raise RuntimeError("model crashed")

    h.deps.sentiment_fn = broken
    body = h.fetch()["json"]
    assert (body["created"], body["analyzed"], body["not_analyzed"]) == (1, 0, 1)
    assert h.articles()["json"]["total"] == 0          # no analysis row for this target
    with engine.connect() as connection:
        assert len(connection.execute(select(NewsArticle)).all()) == 1


# -----------------------------------------
# 6. ISOLATION FROM YOUTUBE / STARTUP
# -----------------------------------------

NEWS_ROUTER_MODULE = "app.routers.news_router"


def news_registration_state(main_source):
    """Classify main.py's News wiring as "unregistered" or "registered".

    Reads the source with ast; main.py is never imported. Raises
    AssertionError for anything in between or anything unsafe.

    * unregistered: the word "news" does not occur in main.py at all
      (the original tripwire, unchanged).
    * registered (runbook §9 step 1): exactly one
      `from app.routers.news_router import router as <name>`, exactly one
      module-level `app.include_router(<name>)` with no arguments that
      could move or duplicate the paths (no prefix, no extra options), no
      other import of News code (models, schemas, services) and no
      create_all / metadata.create.
    """
    import ast

    if "news" not in main_source.lower():
        return "unregistered"

    tree = ast.parse(main_source)
    aliases = []
    other_news_imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names]
            if node.module == NEWS_ROUTER_MODULE and names == ["router"]:
                aliases.append(node.names[0].asname or "router")
            elif "news" in (node.module or "").lower() or any("news" in n.lower() for n in names):
                other_news_imports.append(f"{node.module}: {names}")
        elif isinstance(node, ast.Import):
            other_news_imports += [a.name for a in node.names if "news" in a.name.lower()]
    assert other_news_imports == [], f"main.py imports other News code: {other_news_imports}"
    assert len(aliases) == 1, f"expected one import of {NEWS_ROUTER_MODULE}.router, found {len(aliases)}"
    alias = aliases[0]

    includes = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "include_router"):
            if any(isinstance(arg, ast.Name) and arg.id == alias for arg in node.args):
                includes.append(node)
    assert len(includes) == 1, f"news router included {len(includes)} times, expected exactly once"
    call = includes[0]
    assert len(call.args) == 1 and not call.keywords, "include the News router without prefix or options"
    module_level = [n.value for n in tree.body if isinstance(n, ast.Expr)]
    assert call in module_level, "include the News router at module level, once, at import time"
    assert "create_all" not in main_source and "metadata.create" not in main_source
    return "registered"


def test_news_router_registration_is_safe_in_both_states():
    """Formerly test_router_is_not_registered_in_main_and_uses_sync_handlers.

    Before activation main.py must not mention News at all; after the
    runbook §9 change it must register the News router exactly once.
    Either way the handlers must be synchronous and the router must
    expose exactly the three /news paths.
    """
    import inspect as pyinspect

    source = open(news_router.__file__, encoding="utf-8").read()
    assert "async def" not in source                   # blocking work runs in the threadpool
    for route in news_router.router.routes:
        assert not pyinspect.iscoroutinefunction(route.endpoint), route.path
    assert sorted(route.path for route in news_router.router.routes) == [
        "/news/articles", "/news/fetch", "/news/summary"]

    main = (BACKEND / "main.py").read_text(encoding="utf-8")
    state = news_registration_state(main)
    assert state in ("unregistered", "registered")
    if state == "unregistered":
        assert NEWS_ROUTER_MODULE not in main and "include_router(news" not in main


REGISTERED_MAIN = (
    "from fastapi import FastAPI\n"
    "from app.routers.youtube_router import router as youtube_router\n"
    "from app.routers.news_router import router as news_router\n"
    "app = FastAPI()\n"
    "app.include_router(youtube_router)\n"
    "app.include_router(news_router)\n"
)


@pytest.mark.parametrize("source, expected", [
    ("from fastapi import FastAPI\napp = FastAPI()\n", "unregistered"),
    (REGISTERED_MAIN, "registered"),
])
def test_news_registration_state_accepts_the_two_safe_states(source, expected):
    assert news_registration_state(source) == expected


@pytest.mark.parametrize("source", [
    REGISTERED_MAIN + "app.include_router(news_router)\n",                       # twice
    REGISTERED_MAIN.replace("app.include_router(news_router)\n", ""),            # imported only
    REGISTERED_MAIN.replace("include_router(news_router)", "include_router(news_router, prefix='/v2')"),
    REGISTERED_MAIN + "from app.routers.news_router import router as news_router_2\n"
                      "app.include_router(news_router_2)\n",                     # two imports
    REGISTERED_MAIN + "from app import news_models\n",                           # models in main
    REGISTERED_MAIN + "import app.news_models\n",
    REGISTERED_MAIN + "Base.metadata.create_all(bind=engine)\n",
    REGISTERED_MAIN.replace("app.include_router(news_router)\n",
                            "if True:\n    app.include_router(news_router)\n"),  # conditional
    "# news is coming soon\nfrom fastapi import FastAPI\napp = FastAPI()\n",     # mentioned, not wired
])
def test_news_registration_state_rejects_unsafe_wiring(source):
    with pytest.raises(AssertionError):
        news_registration_state(source)


def test_news_code_never_creates_tables():
    for module in (news_router, news_service):
        text = open(module.__file__, encoding="utf-8").read()
        assert "create_all" not in text and "metadata.create" not in text


def test_news_router_paths_are_only_under_news():
    paths = {route.path for route in news_router.router.routes}
    assert paths == {"/news/fetch", "/news/articles", "/news/summary"}


def test_search_queries_cover_every_target():
    from app.services.target_matcher import TARGET_ALIASES
    assert set(news_service.SEARCH_QUERIES) == set(TARGET_ALIASES)
    for query in news_service.SEARCH_QUERIES.values():
        GNewsClient.build_params(query, lang="en", max_results=10, search_in=("title", "description"))


def test_tables_present_check_does_not_create(blank_engine):
    Session = sessionmaker(bind=blank_engine)
    with Session() as db:
        assert news_service.news_tables_ready(db) is False
    assert inspect(blank_engine).get_table_names() == []


# -----------------------------------------
# 7. M2: NO CONNECTION HELD DURING GNEWS OR THE MODEL
# -----------------------------------------

def _record_transactions(engine, log):
    for name in ("begin", "commit", "rollback"):
        event.listen(engine, name, lambda *_a, _n=name: log.append(_n))


def test_connection_is_released_before_the_provider_call_and_the_model(engine):
    log, held = [], {}
    _record_transactions(engine, log)

    def on_provider():
        log.append("provider")
        held["provider"] = engine.pool.checkedout()

    def sentiment(text):
        held.setdefault("model", []).append(engine.pool.checkedout())
        return stub_sentiment(text)

    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)]), on_call=on_provider))
    h.deps.sentiment_fn = sentiment
    assert h.fetch()["status"] == 200

    assert held["provider"] == 0                       # no connection during GNews
    assert held["model"] == [0, 0]                     # nor during analysis
    assert engine.pool.checkedout() == 0               # nothing left checked out
    # readiness check: its own transaction, ended BEFORE the provider call;
    # storage: a new transaction AFTER it, committed.
    assert log == ["begin", "rollback", "provider", "begin", "commit"]


def test_storage_database_failure_rolls_back_releases_and_keeps_cooldown(engine, monkeypatch):
    from sqlalchemy.exc import OperationalError

    calls = {"n": 0}
    real_save = news_service.save_news_analysis

    def failing_save(db, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:                            # after one article was written
            raise OperationalError("UPDATE ...", {}, Exception("disk I/O error"))
        return real_save(db, **kwargs)

    monkeypatch.setattr(news_service, "save_news_analysis", failing_save)
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1), gnews_article(2)])))
    assert_news_error(h.fetch(), 503, "news_storage_unavailable")
    with engine.connect() as connection:
        assert connection.execute(select(NewsArticle)).all() == []     # no partial write
        assert connection.execute(select(NewsAnalysis)).all() == []
    assert engine.pool.checkedout() == 0
    assert h.cooldown.remaining("kcr") > 0             # the provider was called


def test_unexpected_storage_error_rolls_back_and_releases(engine, monkeypatch):
    def boom(db, article):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(news_service, "upsert_article", boom)
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)])))
    with pytest.raises(RuntimeError):                  # FastAPI answers 500 and re-raises
        h.fetch()
    assert engine.pool.checkedout() == 0
    with engine.connect() as connection:
        assert connection.execute(select(NewsArticle)).all() == []
    assert h.cooldown.remaining("kcr") > 0


@pytest.mark.parametrize("response", [
    (500, {}, b""),
    (200, {"content-type": "application/json"}, b"{bad"),
    (TimeoutError("slow"), {}, b""),
])
def test_provider_failure_holds_no_connection_and_writes_nothing(engine, response):
    log, held = [], []
    _record_transactions(engine, log)
    h = Harness(engine, FakeTransport(response, on_call=lambda: held.append(engine.pool.checkedout())))
    assert h.fetch()["status"] == 502
    assert held and set(held) == {0}
    assert engine.pool.checkedout() == 0
    assert log == ["begin", "rollback"]                # only the readiness check ran
    with engine.connect() as connection:
        assert connection.execute(select(NewsArticle)).all() == []


def test_missing_tables_503_releases_connection_without_provider_call(blank_engine):
    log = []
    _record_transactions(blank_engine, log)
    h = Harness(blank_engine)
    assert_news_error(h.fetch(), 503, "news_storage_unavailable")
    assert h.transport.calls == [] and h.factories == 0
    assert blank_engine.pool.checkedout() == 0
    assert "commit" not in log and tables(blank_engine) == set()
    assert h.cooldown.remaining("kcr") == 0


def test_release_connection_keeps_the_session_usable(engine):
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        news_service.require_news_tables(db)
        news_service.release_connection(db)
        assert not db.in_transaction() and engine.pool.checkedout() == 0
        assert news_service.news_tables_ready(db) is True   # fresh checkout works
    finally:
        db.close()
    assert engine.pool.checkedout() == 0


# -----------------------------------------
# 8. M3: RETRY-AFTER BOUNDS
# -----------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("120", 120.0),
    (" 30 ", 30.0),
    ("1.5", 1.5),
    ("0", 0.0),
    (0, 0.0),
    ("-5", None),
    ("-0.1", None),
    ("abc", None),
    ("", None),
    ("Wed, 21 Oct 2026 07:28:00 GMT", None),           # HTTP-date: not parsed
    ("nan", None),
    ("NaN", None),
    (float("nan"), None),
    ("inf", None),
    ("Infinity", None),
    (float("inf"), None),
    ("-inf", None),
    (float("-inf"), None),
    ("1e400", None),                                   # overflows to infinity
    (10 ** 400, None),                                 # int too large for float
    ("86400", 86400.0),
    ("86401", MAX_REPORTED_RETRY_AFTER),
    ("1e308", MAX_REPORTED_RETRY_AFTER),
    (None, None),
    (True, None),
    ([], None),
])
def test_bounded_retry_after(value, expected):
    assert bounded_retry_after(value) == expected


def test_reported_maximum_is_one_day():
    assert MAX_REPORTED_RETRY_AFTER == 86400


def _strict_json(raw: bytes):
    def reject(constant):
        raise AssertionError(f"non-finite JSON constant {constant}")
    return json.loads(raw, parse_constant=reject)


def _assert_safe_retry(response):
    body = _strict_json(response["body"])
    value = body.get("retry_after_seconds")
    assert value is None or (isinstance(value, (int, float)) and 0 <= value <= MAX_REPORTED_RETRY_AFTER)
    header = response["headers"].get("retry-after")
    if value is None:
        assert header is None
    else:
        assert header.isdigit() and 1 <= int(header) <= int(MAX_REPORTED_RETRY_AFTER)
    return value, header


# expected_cooldown = max(configured 60 s, the bounded Retry-After), exactly.
@pytest.mark.parametrize("header, expected_body, expected_header, expected_cooldown", [
    ("5", 5.0, "5", 60.0),                             # normal (slept, retried, still 429)
    ("0", 0.0, "1", 60.0),
    ("3600", 3600.0, "3600", 3600.0),                  # longer provider wait is honoured
    ("-10", None, None, 60.0),
    ("soon", None, None, 60.0),
    ("nan", None, None, 60.0),
    ("inf", None, None, 60.0),
    ("-inf", None, None, 60.0),
    ("1e308", MAX_REPORTED_RETRY_AFTER, "86400", 86400.0),   # clamped, never beyond
    ("1e400", None, None, 60.0),                       # overflows to infinity: unusable
])
def test_provider_429_retry_after_is_always_safe(engine, header, expected_body, expected_header,
                                                 expected_cooldown):
    # Fixed clock (as in test_provider_5xx_with_odd_retry_after_is_safe): with a
    # real monotonic clock, (start + 86400) - later can round to 86400.00000000001.
    h = Harness(engine, FakeTransport((429, {"retry-after": header}, b"")),
                cooldown=FetchCooldown(60, clock=lambda: 1000.0))
    response = h.fetch()
    assert response["status"] == 429 and response["json"]["error"] == "rate_limited"
    assert _assert_safe_retry(response) == (expected_body, expected_header)
    assert h.cooldown.remaining("kcr") == expected_cooldown
    assert h.cooldown.remaining("kcr") <= MAX_REPORTED_RETRY_AFTER


@pytest.mark.parametrize("header, expected_cooldown", [
    ("inf", 600.0),       # not a usable Retry-After: the configured cooldown applies
    ("nan", 600.0),
    ("-1", 600.0),
    ("1e308", 86400.0),   # clamped to MAX_REPORTED_RETRY_AFTER, never beyond
])
def test_provider_5xx_with_odd_retry_after_is_safe(engine, header, expected_cooldown):
    # Fixed clock (as in test_cooldown_ignores_or_caps_odd_retry_after): with a
    # real monotonic clock, (start + 86400) - later can round to 86400.00000000001.
    h = Harness(engine, FakeTransport((503, {"retry-after": header}, b"")),
                cooldown=FetchCooldown(600, clock=lambda: 1000.0))
    response = h.fetch()
    assert response["status"] == 502
    assert _assert_safe_retry(response) == (None, None)     # 5xx: no Retry-After is reported
    assert h.cooldown.remaining("kcr") == expected_cooldown
    assert h.cooldown.remaining("kcr") <= MAX_REPORTED_RETRY_AFTER


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan"), 1e308, -3.0, 10 ** 400])
def test_error_response_never_overflows_or_emits_non_finite_json(value):
    error = news_service.NewsServiceError("rate_limited", "limit", retry_after_seconds=value)
    response = news_router.error_response(error)
    _assert_safe_retry({"body": response.body,
                        "headers": {k.lower(): v for k, v in response.headers.items()}})
    error.retry_after_seconds = value                  # even if set behind the service's back
    response = news_router.error_response(error)
    _assert_safe_retry({"body": response.body,
                        "headers": {k.lower(): v for k, v in response.headers.items()}})


@pytest.mark.parametrize("value", [float("inf"), float("nan"), -5.0, 1e308])
def test_cooldown_ignores_or_caps_odd_retry_after(value):
    cooldown = FetchCooldown(60, clock=lambda: 0.0)
    token = cooldown.reserve("kcr")
    cooldown.finish("kcr", token, provider_called=True, retry_after=value)
    assert 60 <= cooldown.remaining("kcr") <= 86400


# -----------------------------------------
# PROVIDER-WIDE DAILY-QUOTA GATE (process-local, mocked GNews only)
# -----------------------------------------

QUOTA_NOW = datetime(2026, 12, 11, 18, 30, 0, tzinfo=timezone.utc)        # 5 h 30 min before 00:00 UTC
QUOTA_403 = (403, {"content-type": "application/json"},
             b'{"errors": ["Your daily quota of 100 requests is used up. The quota resets at 00:00 UTC. '
             b'Upgrade: https://gnews.io/pricing"]}')
OTHER_TARGETS = ["Revanth Reddy", "BRS", "Congress", "BJP"]


class StepClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now


def quota_harness(engine, *responses, clock=None):
    clock = clock or StepClock()
    h = Harness(engine, FakeTransport(*responses), cooldown=FetchCooldown(900, clock=clock),
                quota_gate=ProviderQuotaGate(clock=clock), utc_now=lambda: QUOTA_NOW)
    return h, clock


def test_confirmed_quota_exhaustion_stops_every_target_until_the_utc_reset(engine):
    h, clock = quota_harness(engine, QUOTA_403, json_ok([gnews_article(1)]))
    first = h.fetch("KCR")
    assert_news_error(first, 429, "rate_limited")
    assert first["json"]["retry_after_seconds"] == 19800                # until 00:00 UTC
    assert first["headers"]["retry-after"] == "19800"
    assert "daily quota" in first["json"]["message"]
    assert h.quota_gate.remaining() == 19800.0
    assert len(h.transport.calls) == 1

    for target in OTHER_TARGETS:                                        # no further provider calls
        response = h.fetch(target)
        assert_news_error(response, 429, "rate_limited")
        assert response["json"]["retry_after_seconds"] == 19800
    assert len(h.transport.calls) == 1
    for key in ("revanth reddy", "brs", "congress", "bjp"):
        assert h.cooldown.remaining(key) == 0.0                         # no per-target cooldown started

    clock.now += 19800 - 1                                              # one second before the reset
    assert_news_error(h.fetch("BRS"), 429, "rate_limited")
    assert h.quota_gate.remaining() == 1.0
    assert len(h.transport.calls) == 1

    clock.now += 1                                                      # reset reached: calls resume
    assert h.fetch("BRS")["status"] == 200
    assert len(h.transport.calls) == 2


def test_gate_uses_the_reset_time_named_by_the_provider(engine):
    body = b'{"errors": ["Your daily quota of 100 requests is used up. The quota resets at 06:15 UTC."]}'
    h, _ = quota_harness(engine, (403, {}, body))
    response = h.fetch("KCR")
    assert response["json"]["retry_after_seconds"] == 42300              # 18:30 -> 06:15 UTC
    assert h.quota_gate.remaining() == 42300.0


@pytest.mark.parametrize("body", [b'{"errors": ["Daily quota used up. Resets at 31:75 UTC."]}',
                                  b'{"errors": ["Daily quota used up. Resets at midnight-ish."]}',
                                  b'{"errors": ["Daily quota used up."]}'])
def test_malformed_reset_message_falls_back_to_documented_midnight_utc(engine, body):
    h, _ = quota_harness(engine, (403, {}, body))
    assert h.fetch("KCR")["json"]["retry_after_seconds"] == 19800
    assert h.quota_gate.remaining() == 19800.0


@pytest.mark.parametrize("body, kind", [
    (b"", "provider_auth"),
    (b"<html>Forbidden</html>", "provider_auth"),
    (b'{"errors": ["Access denied."]}', "provider_auth"),
    (b'{"errors": ["Your account\'s email address isn\'t verified."]}', "provider_auth"),
])
def test_unclear_or_auth_403_never_closes_the_gate(engine, body, kind):
    h, _ = quota_harness(engine, (403, {}, body), json_ok([gnews_article(1)]))
    assert_news_error(h.fetch("KCR"), 502, kind)
    assert h.quota_gate.remaining() == 0.0
    assert h.fetch("BRS")["status"] == 200                               # other targets still fetch
    assert len(h.transport.calls) == 2


def test_ordinary_429_keeps_the_per_target_cooldown_only(engine):
    h, _ = quota_harness(engine, (429, {"retry-after": "30"}, b'{"errors": ["too many requests per second"]}'),
                         json_ok([gnews_article(1)]))
    response = h.fetch("KCR")
    assert_news_error(response, 429, "rate_limited")
    assert "request-rate" in response["json"]["message"]
    assert h.quota_gate.remaining() == 0.0                               # gate stays open
    assert h.cooldown.remaining("kcr") == 900.0                          # per-target default applies
    assert_news_error(h.fetch("KCR"), 429, "cooldown")
    assert h.fetch("BRS")["status"] == 200                               # another target is not blocked
    # Retry-After 30 s exceeds the client's 10 s in-process wait (MAX_RETRY_AFTER): reported, not
    # slept or retried. So: one KCR call, one BRS call.
    assert len(h.transport.calls) == 2


def test_concurrent_targets_after_confirmation_make_no_provider_calls(engine):
    h, _ = quota_harness(engine, QUOTA_403, json_ok([gnews_article(1)]))
    assert_news_error(h.fetch("KCR"), 429, "rate_limited")
    assert len(h.transport.calls) == 1
    barrier = threading.Barrier(20)
    results = []

    def attempt(target):
        barrier.wait()
        results.append(h.fetch(target))

    threads = [threading.Thread(target=attempt, args=(OTHER_TARGETS[i % 4],)) for i in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(results) == 20
    assert all(result["status"] == 429 for result in results)
    assert {result["json"]["error"] for result in results} <= {"rate_limited", "cooldown"}
    assert len(h.transport.calls) == 1                                   # nothing got through


def test_requests_already_in_flight_when_quota_is_confirmed(engine):
    """Admitted before confirmation: may still complete. Anything after: refused."""
    entered, release = threading.Event(), threading.Event()
    clock = StepClock()
    h = Harness(engine, FakeTransport(QUOTA_403, gate=(entered, release)),
                cooldown=FetchCooldown(900, clock=clock), quota_gate=ProviderQuotaGate(clock=clock),
                utc_now=lambda: QUOTA_NOW)
    first = {}
    worker = threading.Thread(target=lambda: first.update(h.fetch("KCR")))
    worker.start()
    try:
        assert entered.wait(10)                                          # KCR is inside GNews
        assert h.quota_gate.remaining() == 0.0                           # not confirmed yet
    finally:
        release.set()
        worker.join(10)
    assert_news_error(first, 429, "rate_limited")
    assert h.quota_gate.remaining() == 19800.0
    h.transport.gate = None
    assert_news_error(h.fetch("BJP"), 429, "rate_limited")
    assert len(h.transport.calls) == 1


def test_gate_waits_are_clamped_and_only_extended():
    clock = StepClock()
    gate = ProviderQuotaGate(clock=clock)
    assert gate.remaining() == 0.0
    gate.check()                                                         # open: no error
    assert gate.close(999999) == 86400.0 and gate.remaining() == 86400.0  # 24 h cap
    assert gate.close(60) == 60.0 and gate.remaining() == 86400.0        # never shortened
    clock.now += 86400
    assert gate.remaining() == 0.0
    for bad in (None, float("nan"), float("inf"), -5, 0, 0.5, "soon"):
        fresh = ProviderQuotaGate(clock=StepClock())
        assert fresh.close(bad) == DEFAULT_COOLDOWN_SECONDS, bad          # unknown: safe default
        assert fresh.remaining() == DEFAULT_COOLDOWN_SECONDS
    gate.close(120)
    with pytest.raises(news_service.NewsServiceError) as error:
        gate.check()
    assert (error.value.kind, error.value.retry_after_seconds) == ("rate_limited", 120.0)


def test_gate_is_thread_safe():
    clock = StepClock()
    gate = ProviderQuotaGate(clock=clock)
    barrier = threading.Barrier(24)
    refused = []

    def attempt(seconds):
        barrier.wait()
        gate.close(seconds)
        try:
            gate.check()
        except news_service.NewsServiceError:
            refused.append(seconds)

    threads = [threading.Thread(target=attempt, args=(100 + i,)) for i in range(24)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(refused) == 24
    assert gate.remaining() == 123.0                                     # the longest wait wins


def test_gate_stores_no_key_or_provider_text(engine):
    leaky = (403, {}, b'{"errors": ["Daily quota used up for key ' + TEST_KEY.encode()
             + b'. The quota resets at 00:00 UTC. https://gnews.io/pricing"]}')
    h, _ = quota_harness(engine, leaky)
    response = h.fetch("KCR")
    assert_news_error(response, 429, "rate_limited")
    state = repr(vars(h.quota_gate)) + repr(vars(h.cooldown))
    assert TEST_KEY not in state and "gnews" not in state.lower() and "resets" not in state
    assert set(vars(h.quota_gate)) == {"_clock", "_lock", "_closed_until"}


def test_router_uses_the_process_wide_gate():
    deps = news_router.get_fetch_dependencies()
    assert deps.quota_gate is news_service.get_provider_quota_gate()
    assert deps.quota_gate is news_service.get_provider_quota_gate()      # one per process


# -----------------------------------------
# GATE RACES: checking the gate vs. another request confirming the quota
# -----------------------------------------

def test_a_retry_after_quota_confirmation_makes_no_new_provider_call(engine):
    """
    Request A gets a retryable 429 and sleeps before its retry. While it
    sleeps, another request confirms the daily quota (gate closed). A's
    retry must not reach GNews.
    """
    clock = StepClock()
    gate = ProviderQuotaGate(clock=clock)

    def sleep(_seconds):
        gate.close(19800)                      # the quota is confirmed during A's backoff

    h = Harness(engine, FakeTransport((429, {}, b""), json_ok([gnews_article(1)])),
                cooldown=FetchCooldown(900, clock=clock), quota_gate=gate, sleep=sleep)
    response = h.fetch("KCR")
    assert len(h.transport.calls) == 1                 # the retry was not sent
    assert_news_error(response, 429, "rate_limited")
    assert response["json"]["retry_after_seconds"] == 19800
    assert h.cooldown.remaining("kcr") == 900.0        # A did reach GNews once: per-target cooldown


@pytest.fixture(autouse=True)
def _isolated_process_wide_gate(monkeypatch):
    """Every test starts with no process-wide gate or budget; whatever a test creates is discarded."""
    monkeypatch.setattr(news_service, "_quota_gate", None)
    monkeypatch.setattr(news_service, "_request_budget", None)


def test_a_retry_admitted_before_confirmation_is_sent_but_none_after():
    """
    The exact remaining window, made deterministic: request A passes the
    gate check (admitted), then B confirms the quota, then A's attempt is
    sent. A was admitted first, so it goes through; any attempt whose
    admission comes after close() is refused.
    """
    clock = StepClock()

    class PausingGate(ProviderQuotaGate):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.admitted, self.proceed = threading.Event(), threading.Event()
            self.pause = True

        def check(self):
            super().check()
            if self.pause:
                self.pause = False
                self.admitted.set()
                assert self.proceed.wait(10)

    gate = PausingGate(clock=clock)
    calls = []

    def transport(host, path, connect_timeout, read_timeout, max_bytes, headers):
        calls.append(path)
        return TransportResponse(200, {"content-type": "application/json"}, json_ok([gnews_article(1)])[2])

    client = GNewsClient(api_key=TEST_KEY, transport=transport, sleep=lambda _s: None)
    result = {}
    worker = threading.Thread(target=lambda: result.update(r=client.search("KCR", before_attempt=gate.check)))
    worker.start()
    try:
        assert gate.admitted.wait(10)                    # A is admitted, not yet sent
        gate.close(19800)                                # B confirms the quota now
        with pytest.raises(news_service.NewsServiceError):
            client.search("BRS", before_attempt=gate.check)   # admitted after close(): refused
        assert calls == []
    finally:
        gate.proceed.set()
        worker.join(10)
    assert len(calls) == 1 and "KCR" in calls[0]         # only A's already-admitted attempt
    assert len(result["r"].articles) == 1


def test_the_running_app_shares_one_gate_that_new_requests_do_not_reset():
    first = news_router.get_fetch_dependencies()
    second = news_router.get_fetch_dependencies()        # a new request
    assert first.quota_gate is second.quota_gate is news_service.get_provider_quota_gate()
    first.quota_gate.close(600)
    third = news_router.get_fetch_dependencies()         # another request after the close
    assert third.quota_gate.remaining() > 0              # still closed: not reset
    with pytest.raises(news_service.NewsServiceError):
        third.quota_gate.check()
    # creating new provider clients does not touch the gate
    for _ in range(3):
        GNewsClient(api_key=TEST_KEY, transport=FakeTransport(json_ok([])), sleep=lambda _s: None)
    assert news_service.get_provider_quota_gate() is first.quota_gate
    assert first.quota_gate.remaining() > 0
    # the dataclass default is the same process-wide gate
    default = FetchDependencies(client_factory=lambda: None, cooldown=FetchCooldown(0))
    assert default.quota_gate is first.quota_gate


def test_each_harness_has_its_own_gate(engine):
    a, b = Harness(engine), Harness(engine)
    assert a.quota_gate is not b.quota_gate
    assert a.quota_gate is not news_service.get_provider_quota_gate()
    a.quota_gate.close(600)
    assert b.quota_gate.remaining() == 0.0


@pytest.mark.parametrize("body", [
    b'{"errors": ["Your daily quota of 100 requests is used up. The quota resets at 00:00 UTC."]}',
    b'{"errors": ["You sent too many requests per second. Wait 1 second."]}',
    b"",
])
def test_no_429_ever_closes_the_gate_even_if_it_mentions_the_quota(engine, body):
    h, _ = quota_harness(engine, (429, {"retry-after": "30"}, body), json_ok([gnews_article(1)]))
    assert_news_error(h.fetch("KCR"), 429, "rate_limited")
    assert h.quota_gate.remaining() == 0.0
    assert h.fetch("BRS")["status"] == 200


def test_a_blocked_retry_starts_a_per_target_cooldown_but_a_blocked_first_attempt_does_not(engine):
    # blocked before any attempt: nothing was sent, so no per-target cooldown
    clock = StepClock()
    gate = ProviderQuotaGate(clock=clock)
    gate.close(600)
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)])),
                cooldown=FetchCooldown(900, clock=clock), quota_gate=gate)
    assert_news_error(h.fetch("KCR"), 429, "rate_limited")
    assert h.transport.calls == [] and h.cooldown.remaining("kcr") == 0.0


# -----------------------------------------
# LANGUAGE SAFEGUARD THROUGH THE API (original stored, not analysed)
# -----------------------------------------

TELUGU_TITLE = "కేసీఆర్ బహిరంగ సభలో ప్రసంగం"


def test_telugu_article_labelled_english_is_stored_unchanged_but_not_analysed(engine):
    seen = []

    def sentiment(text):
        seen.append(text)
        return stub_sentiment(text)

    articles = [gnews_article(1, title=TELUGU_TITLE, description="తెలుగు వార్త", lang="en"),
                gnews_article(2, title="Leaders praise KCR for welfare schemes")]
    h = Harness(engine, FakeTransport(json_ok(articles)))
    h.deps.sentiment_fn = sentiment
    body = h.fetch()["json"]
    assert (body["created"], body["analyzed"], body["not_analyzed"]) == (2, 1, 1)
    assert seen == ["Leaders praise KCR for welfare schemes . Report 2 about KCR and Telangana."]

    listed = {a["title"]: a for a in h.articles()["json"]["articles"]}
    telugu = listed[TELUGU_TITLE]                                        # original text, as published
    assert telugu["description"] == "తెలుగు వార్త" and telugu["language"] == "en"
    analysis = telugu["analysis"]
    assert analysis["sentiment"] is None and analysis["stance"] is None
    assert analysis["sentiment_confidence"] is None and analysis["stance_rule_score"] is None
    assert "Telugu script" in analysis["stance_reason"]
    assert listed["Leaders praise KCR for welfare schemes"]["analysis"]["sentiment"] == "Positive"
    summary = h.summary()["json"]
    assert summary["articles"] == 2 and summary["not_analyzed"] == 1
    assert sum(summary["sentiment"].values()) == 1          # only the English article is counted


@pytest.mark.parametrize("title, analysed", [("KCR speaks at rally", True), (TELUGU_TITLE, False)])
def test_missing_provider_language_is_checked_by_script(engine, title, analysed):
    """GNews gave no language: the requested 'en' is assumed, but the script check still applies."""
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1, title=title, description="", lang=None)])))
    body = h.fetch()["json"]
    assert (body["analyzed"], body["not_analyzed"]) == ((1, 0) if analysed else (0, 1))


# -----------------------------------------
# DAILY REQUEST BUDGET (process-local, UTC day, every attempt)
# -----------------------------------------

import logging  # noqa: E402
from datetime import timedelta  # noqa: E402

from app.services.news_service import (  # noqa: E402
    NewsServiceError,
    BUDGET_DISABLED_MESSAGE,
    BUDGET_EXHAUSTED_MESSAGE,
    DEFAULT_DAILY_REQUEST_BUDGET,
    daily_request_budget_from_env,
    seconds_until_utc_midnight,
)


class UtcClock:
    """A UTC wall clock the test sets by hand."""

    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def test_budget_admits_exactly_its_limit_then_refuses_until_utc_midnight():
    clock = UtcClock(QUOTA_NOW)                                  # 18:30 UTC
    budget = DailyRequestBudget(3, utc_now=clock)
    for _ in range(3):
        budget.acquire()
    assert (budget.used(), budget.remaining()) == (3, 0)
    with pytest.raises(NewsServiceError) as info:
        budget.acquire()
    assert info.value.kind == "rate_limited" and info.value.message == BUDGET_EXHAUSTED_MESSAGE
    assert info.value.retry_after_seconds == 19800               # 5 h 30 min to 00:00 UTC
    assert budget.used() == 3                                    # a refusal is never counted


def test_budget_resets_at_utc_midnight_not_local_midnight():
    clock = UtcClock(datetime(2026, 12, 11, 23, 59, 59, tzinfo=timezone.utc))
    budget = DailyRequestBudget(1, utc_now=clock)
    budget.acquire()
    # 05:29:59 the next day in India (+05:30) is still 23:59:59 on the same UTC day
    clock.now = datetime(2026, 12, 12, 5, 29, 59, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    with pytest.raises(NewsServiceError) as info:
        budget.acquire()
    assert info.value.retry_after_seconds == 1.0
    clock.now = datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc)   # new UTC day
    assert budget.remaining() == 1
    budget.acquire()
    assert budget.used() == 1


def test_budget_never_resets_when_the_clock_goes_back():
    clock = UtcClock(datetime(2026, 12, 12, 0, 0, 5, tzinfo=timezone.utc))
    budget = DailyRequestBudget(1, utc_now=clock)
    budget.acquire()
    clock.now = datetime(2026, 12, 11, 23, 59, 0, tzinfo=timezone.utc)  # NTP step backwards
    with pytest.raises(NewsServiceError):
        budget.acquire()
    assert budget.used() == 1


def test_budget_takes_naive_datetimes_as_utc():
    budget = DailyRequestBudget(1, utc_now=lambda: datetime(2026, 12, 11, 18, 30))
    budget.acquire()
    with pytest.raises(NewsServiceError) as info:
        budget.acquire()
    assert info.value.retry_after_seconds == 19800


def test_seconds_until_utc_midnight():
    assert seconds_until_utc_midnight(QUOTA_NOW) == 19800
    assert seconds_until_utc_midnight(datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)) == 86400
    assert seconds_until_utc_midnight(datetime(2026, 12, 11, 23, 59, 59, 999999, tzinfo=timezone.utc)) == 1.0


def test_budget_zero_switches_fetching_off_without_counting():
    budget = DailyRequestBudget(0)
    with pytest.raises(NewsServiceError) as info:
        budget.acquire()
    assert (info.value.kind, info.value.message) == ("not_configured", BUDGET_DISABLED_MESSAGE)
    assert info.value.retry_after_seconds is None and budget.used() == 0


@pytest.mark.parametrize("limit", [-1, 100001, 1.5, "50", None, True])
def test_budget_rejects_invalid_limits(limit):
    with pytest.raises(ValueError):
        DailyRequestBudget(limit)


@pytest.mark.parametrize("raw, expected", [
    (None, 50), ("", 50), ("  ", 50), ("0", 0), ("1", 1), ("80", 80), (" 25 ", 25), ("100000", 100000),
    ("100001", 50), ("-1", 50), ("1.5", 50), ("abc", 50), ("1e3", 50), ("٣", 50), ("nan", 50),
])
def test_budget_configuration(raw, expected, caplog):
    environ = {} if raw is None else {"NEWS_DAILY_REQUEST_BUDGET": raw}
    with caplog.at_level(logging.WARNING, logger="poliverse.news"):
        assert daily_request_budget_from_env(environ) == expected
    invalid = raw is not None and raw.strip() != "" and expected == 50
    assert ("NEWS_DAILY_REQUEST_BUDGET is invalid" in caplog.text) == invalid
    assert DEFAULT_DAILY_REQUEST_BUDGET == 50


def test_concurrent_acquires_never_exceed_the_budget():
    for _ in range(20):
        budget = DailyRequestBudget(7, utc_now=lambda: QUOTA_NOW)
        barrier = threading.Barrier(40)
        admitted, refused = [], []

        def attempt():
            barrier.wait(10)
            try:
                budget.acquire()
                admitted.append(1)
            except NewsServiceError:
                refused.append(1)

        threads = [threading.Thread(target=attempt) for _ in range(40)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert (len(admitted), len(refused), budget.used()) == (7, 33, 7)


ALL_TARGETS = ["KCR", "Revanth Reddy", "BRS", "Congress", "BJP"]


def test_concurrent_fetches_of_all_targets_make_at_most_budget_provider_calls(engine):
    for _ in range(5):
        h = Harness(engine, FakeTransport(json_ok([])),
                    request_budget=DailyRequestBudget(2, utc_now=lambda: QUOTA_NOW))
        barrier = threading.Barrier(len(ALL_TARGETS))
        results = {}

        def run(target):
            barrier.wait(10)
            results[target] = h.fetch(target)

        threads = [threading.Thread(target=run, args=(t,)) for t in ALL_TARGETS]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        statuses = sorted(r["status"] for r in results.values())
        assert statuses == [200, 200, 429, 429, 429]
        assert len(h.transport.calls) == 2 and h.request_budget.used() == 2
        for target, response in results.items():
            if response["status"] == 429:
                assert_news_error(response, 429, "rate_limited")
                assert response["json"]["message"] == BUDGET_EXHAUSTED_MESSAGE
                assert h.cooldown.remaining(resolve_key(target)) == 0     # no provider call: no cooldown


def resolve_key(target):
    return news_service.resolve_news_target(target)


def test_retries_are_counted_and_stopped_by_the_budget(engine):
    h = Harness(engine, FakeTransport((503, {}, b""), (503, {}, b""), json_ok([gnews_article(1)])),
                request_budget=DailyRequestBudget(2, utc_now=lambda: QUOTA_NOW))
    response = h.fetch()
    assert_news_error(response, 429, "rate_limited")
    assert response["json"]["message"] == BUDGET_EXHAUSTED_MESSAGE
    assert response["json"]["retry_after_seconds"] == 19800
    assert response["headers"]["retry-after"] == "19800"
    assert len(h.transport.calls) == 2                       # attempt 1 + one retry; the second retry refused
    assert h.request_budget.used() == 2
    assert h.cooldown.remaining("kcr") > 0                   # the provider was called: cooldown applies
    assert rows_of(engine, NewsArticle) == []


def test_a_successful_retry_counts_every_attempt(engine):
    h = Harness(engine, FakeTransport((503, {}, b""), json_ok([gnews_article(1)])),
                request_budget=DailyRequestBudget(5, utc_now=lambda: QUOTA_NOW))
    assert h.fetch()["status"] == 200
    assert len(h.transport.calls) == 2 and h.request_budget.used() == 2


def test_exhausted_budget_refuses_before_any_provider_call_or_cooldown(engine, caplog):
    budget = DailyRequestBudget(1, utc_now=lambda: QUOTA_NOW)
    budget.acquire()
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)])), request_budget=budget)
    with caplog.at_level(logging.WARNING, logger="poliverse.news"):
        for target in ALL_TARGETS:
            assert_news_error(h.fetch(target), 429, "rate_limited")
    assert h.transport.calls == [] and all(h.cooldown.remaining(resolve_key(t)) == 0 for t in ALL_TARGETS)
    assert caplog.text.count("daily request budget used up") == 1          # logged once per UTC day
    assert TEST_KEY not in caplog.text


def test_budget_zero_answers_not_configured_without_provider_call(engine):
    h = Harness(engine, FakeTransport(json_ok([gnews_article(1)])), request_budget=DailyRequestBudget(0))
    response = h.fetch()
    assert_news_error(response, 503, "not_configured")
    assert response["json"]["message"] == BUDGET_DISABLED_MESSAGE
    assert h.transport.calls == [] and h.cooldown.remaining("kcr") == 0


def test_closed_quota_gate_does_not_spend_the_budget(engine):
    h, clock = quota_harness(engine, QUOTA_403)
    assert_news_error(h.fetch("KCR"), 429, "rate_limited")              # confirms the quota
    assert h.request_budget.used() == 1
    for target in OTHER_TARGETS:
        assert_news_error(h.fetch(target), 429, "rate_limited")
    assert h.request_budget.used() == 1 and len(h.transport.calls) == 1


def test_process_budget_is_a_single_shared_instance_from_the_environment(monkeypatch):
    monkeypatch.setenv("NEWS_DAILY_REQUEST_BUDGET", "7")
    first = news_service.get_daily_request_budget()
    assert first is news_service.get_daily_request_budget() and first.limit == 7
    deps = news_router.get_fetch_dependencies()
    assert deps.request_budget is first and deps.quota_gate is news_service.get_provider_quota_gate()


def rows_of(engine, model):
    with engine.connect() as connection:
        return connection.execute(select(model)).all()


# -----------------------------------------
# LOCAL-ONLY FETCH GUARD
# -----------------------------------------

def fetch_from(h, client=("127.0.0.1", 50000), headers=()):
    return call(h.app, "POST", "/news/fetch", body={"target": "KCR"}, client=client, headers=headers)


@pytest.mark.parametrize("client", [("127.0.0.1", 1), ("127.8.9.10", 1), ("::1", 1), ("::ffff:127.0.0.1", 1)])
def test_fetch_from_this_computer_is_allowed(engine, client):
    h = Harness(engine)
    assert fetch_from(h, client)["status"] == 200


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:3000", "http://[::1]:3000",
                                    "https://LOCALHOST"])
def test_fetch_from_a_local_web_page_is_allowed(engine, origin):
    h = Harness(engine)
    assert fetch_from(h, headers=[("Origin", origin)])["status"] == 200


def _assert_refused(h, response, engine_has_rows=False):
    assert_news_error(response, 403, "fetch_not_allowed")
    assert response["json"]["retry_after_seconds"] is None and "retry-after" not in response["headers"]
    assert h.transport.calls == [] and h.factories == 0                 # no client, no provider call
    assert h.cooldown.remaining("kcr") == 0 and h.request_budget.used() == 0


@pytest.mark.parametrize("client", [("192.168.1.20", 1), ("10.0.0.5", 1), ("2001:db8::1", 1),
                                    ("0.0.0.0", 1), ("testclient", 1), None])
def test_fetch_from_another_computer_is_refused_before_any_work(blank_engine, client, caplog):
    h = Harness(blank_engine)                                # no News tables: a 403 proves no DB work ran
    with caplog.at_level(logging.WARNING, logger="poliverse.news"):
        _assert_refused(h, fetch_from(h, client))
    assert "News fetch refused: client is not on this computer." in caplog.text
    assert "192.168" not in caplog.text and "2001:db8" not in caplog.text   # no client address logged


@pytest.mark.parametrize("header", [("X-Forwarded-For", "203.0.113.9"), ("Forwarded", "for=203.0.113.9"),
                                    ("X-Real-IP", "203.0.113.9"), ("X-Forwarded-Host", "poliverse.example"),
                                    ("X-Forwarded-For", "127.0.0.1")])
def test_fetch_through_a_proxy_is_refused_even_from_loopback(blank_engine, header):
    h = Harness(blank_engine)
    _assert_refused(h, fetch_from(h, headers=[header]))


@pytest.mark.parametrize("origin", ["https://evil.example", "http://192.168.1.10:3000", "null",
                                    "http://localhost.evil.example", "http://127.0.0.1.nip.io:3000",
                                    "file://", "http://[::1", ""])
def test_fetch_from_another_web_site_is_refused(blank_engine, origin):
    """Blocks cross-site and DNS-rebinding pages making the local browser spend the quota."""
    h = Harness(blank_engine)
    _assert_refused(h, fetch_from(h, headers=[("Origin", origin)]))


def test_reading_endpoints_stay_open_to_other_computers(engine):
    h = Harness(engine)
    assert h.fetch()["status"] == 200
    for path in ("/news/articles", "/news/summary"):
        response = call(h.app, "GET", path, query={"target": "KCR"}, client=("192.168.1.20", 1),
                        headers=[("Origin", "http://192.168.1.10:3000")])
        assert response["status"] == 200


def test_guard_is_applied_only_to_the_fetch_route():
    source = (BACKEND / "app" / "routers" / "news_router.py").read_text(encoding="utf-8")
    assert source.count("local_fetch_refusal(http_request)") == 1
    handler = source.split("def fetch_news(", 1)[1].split("\n@router", 1)[0]
    assert "local_fetch_refusal(http_request)" in handler
    assert "fetch_not_allowed" in NewsError.model_fields["error"].annotation.__args__


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded",
                                          "multipart/form-data; boundary=x"])
def test_cross_site_simple_requests_cannot_trigger_a_fetch(engine, content_type):
    """A form or no-preflight fetch() from another site cannot send JSON: refused before any work."""
    h = Harness(engine)
    response = call(h.app, "POST", "/news/fetch", body={"target": "KCR"}, content_type=content_type,
                    headers=[("Origin", "http://localhost:3000")])
    assert response["status"] == 422
    assert h.transport.calls == [] and h.factories == 0 and h.request_budget.used() == 0
