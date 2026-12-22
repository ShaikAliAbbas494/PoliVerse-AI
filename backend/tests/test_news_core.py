"""
Phase 2 News backend core, fully offline:
GNews client (validation, timeouts, retries, key redaction), the
normaliser (URLs, text, hashes, time zones), article upsert (duplicates
and concurrent inserts), the per-article analysis (English only), the
future endpoint schemas, and that none of it reaches the API startup path.

No network, no PostgreSQL, no Alembic: GNews is a fake transport and the
database is a throwaway SQLite file holding only the two News tables.
"""

import json
import logging
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app import news_crud
from app.news_crud import save_news_analysis, upsert_article
from app.news_models import NewsAnalysis, NewsArticle
from app.news_schemas import NewsAnalysisOut, NewsArticlesQuery, NewsFetchRequest
from app.services import gnews_client as gc
from app.services import news_analysis_service as nas
from app.services import news_normalizer as nn
from app.services.gnews_client import GNewsClient, GNewsError, TransportResponse, redact

BACKEND = Path(__file__).resolve().parents[1]
KEY = "k3y-SECRET-0123456789abcdef"


# -----------------------------------------
# HELPERS
# -----------------------------------------

def body(articles=None, total=None, **extra):
    articles = [article()] if articles is None else articles
    document = {"totalArticles": len(articles) if total is None else total, "articles": articles}
    document.update(extra)
    return json.dumps(document).encode("utf-8")


def article(**overrides):
    item = {
        "id": "abc123",
        "title": "KCR criticises Congress government over farm loans",
        "description": "BRS chief KCR said the Congress government failed farmers.",
        "content": "FULL BODY TEXT THAT MUST NEVER BE STORED " * 20,
        "url": "https://news.example.com/politics/kcr-farm-loans",
        "image": "https://news.example.com/img.jpg",
        "publishedAt": "2026-12-10T08:30:00Z",
        "lang": "en",
        "source": {"name": "Example News", "url": "https://news.example.com"},
    }
    item.update(overrides)
    return item


class FakeTransport:
    """Returns queued responses (or raises queued exceptions); records calls."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, host, path, connect_timeout, read_timeout, max_bytes, headers):
        self.calls.append({"host": host, "path": path, "connect": connect_timeout,
                           "read": read_timeout, "max_bytes": max_bytes, "headers": dict(headers)})
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def ok(payload=None, content_type="application/json; charset=utf-8"):
    return TransportResponse(200, {"content-type": content_type}, body() if payload is None else payload)


def status(code, retry_after=None, body=None):
    headers = {"content-type": "application/json"}
    if retry_after is not None:
        headers["retry-after"] = str(retry_after)
    if body is None:
        body = b'{"errors": ["apikey=' + KEY.encode() + b' is bad"]}'
    return TransportResponse(code, headers, body)


def client(*responses, **kwargs):
    transport = FakeTransport(*responses)
    sleeps = []
    instance = GNewsClient(KEY, transport=transport, sleep=sleeps.append, **kwargs)
    return instance, transport, sleeps


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'news.db'}")
    NewsArticle.metadata.create_all(engine, tables=[NewsArticle.__table__, NewsAnalysis.__table__])
    with Session(engine) as session:
        yield session
    engine.dispose()


def normalized(**overrides):
    from app.services.gnews_client import GNewsArticle
    return nn.normalize_gnews_article(GNewsArticle.model_validate(article(**overrides)))


# -----------------------------------------
# GNEWS CLIENT: REQUEST
# -----------------------------------------

def test_fixed_host_endpoint_and_parameters():
    instance, transport, _ = client(ok())
    instance.search("KCR", lang="en", country="in", max_results=5)
    call = transport.calls[0]
    assert call["host"] == "gnews.io" and call["path"].startswith("/api/v4/search?")
    assert "q=KCR" in call["path"] and "lang=en" in call["path"] and "max=5" in call["path"]
    assert "country=in" in call["path"]
    assert call["headers"] == {"X-Api-Key": KEY}                 # key only in the header
    assert KEY not in call["path"] and "apikey" not in call["path"].lower()


def test_api_key_only_from_environment(monkeypatch):
    monkeypatch.delenv("GNEWS_API_KEY", raising=False)
    with pytest.raises(GNewsError) as error:
        GNewsClient(transport=FakeTransport())
    assert error.value.kind == "config" and "GNEWS_API_KEY is not set" in str(error.value)
    monkeypatch.setenv("GNEWS_API_KEY", KEY)
    transport = FakeTransport(ok())
    GNewsClient(transport=transport).search("KCR")
    assert transport.calls[0]["headers"]["X-Api-Key"] == KEY
    assert KEY not in transport.calls[0]["path"]


@pytest.mark.parametrize("bad", ["has space", "x" * 300, "   ", "line\r\nX-Evil: 1", "k\u00e9y-non-ascii", "tab\tkey"])
def test_malformed_api_key_is_refused_without_echo(bad):
    with pytest.raises(GNewsError) as error:
        GNewsClient(bad, transport=FakeTransport())
    assert error.value.kind == "config"
    if bad.strip():
        assert bad not in str(error.value)


@pytest.mark.parametrize("options", [
    {"query": ""}, {"query": "  "}, {"query": "x" * 201}, {"query": "bad\x00query"},
    {"query": "KCR", "lang": "english"}, {"query": "KCR", "country": "IND"},
    {"query": "KCR", "max_results": 0}, {"query": "KCR", "max_results": 11},
    {"query": "KCR", "max_results": 101}, {"query": "\"KCR"}, {"query": "(KCR OR BRS"},
    {"query": "KCR) OR (BRS"}, {"query": "Left - Right"}, {"query": "K.C.R"}, {"query": "KCR\x7f"},
    {"query": "KCR", "max_results": True}, {"query": "KCR", "sortby": "random"},
    {"query": "KCR", "search_in": ("body",)}, {"query": "KCR", "from_time": "2026-01-01"},
])
def test_invalid_search_parameters_are_refused_before_any_request(options):
    instance, transport, _ = client()
    query = options.pop("query")
    with pytest.raises(GNewsError) as error:
        instance.search(query, **options)
    assert error.value.kind == "invalid_request" and transport.calls == []


def test_timeouts_are_bounded_and_passed_to_the_transport():
    instance, transport, _ = client(ok(), connect_timeout=2, read_timeout=7)
    instance.search("KCR")
    assert (transport.calls[0]["connect"], transport.calls[0]["read"]) == (2.0, 7.0)
    assert transport.calls[0]["max_bytes"] == gc.MAX_RESPONSE_BYTES
    for bad in ({"connect_timeout": 0}, {"read_timeout": 31}, {"max_retries": 4}, {"max_retries": -1}):
        with pytest.raises(ValueError):
            GNewsClient(KEY, transport=FakeTransport(), **bad)


# -----------------------------------------
# GNEWS CLIENT: RETRIES AND ERRORS
# -----------------------------------------

@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_retries_429_and_5xx_then_succeeds(code):
    instance, transport, sleeps = client(status(code), status(code), ok())
    result = instance.search("KCR")
    assert len(transport.calls) == 3 and sleeps == [1.0, 2.0] and len(result.articles) == 1


@pytest.mark.parametrize("code, kind", [(429, "rate_limited"), (503, "upstream")])
def test_retry_limit_is_enforced(code, kind):
    instance, transport, sleeps = client(*[status(code)] * 5)
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert len(transport.calls) == 1 + gc.DEFAULT_MAX_RETRIES and len(sleeps) == gc.DEFAULT_MAX_RETRIES
    assert error.value.kind == kind and error.value.status == code


def test_zero_retries_means_one_attempt():
    instance, transport, sleeps = client(status(500), max_retries=0)
    with pytest.raises(GNewsError):
        instance.search("KCR")
    assert len(transport.calls) == 1 and sleeps == []


def test_retry_after_is_honoured_and_long_waits_are_not_slept():
    instance, transport, sleeps = client(status(429, retry_after=5), ok())
    instance.search("KCR")
    assert sleeps == [5.0]
    instance, transport, sleeps = client(status(429, retry_after=3600))
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert sleeps == [] and len(transport.calls) == 1
    assert error.value.kind == "rate_limited" and error.value.retry_after == 3600


@pytest.mark.parametrize("code, kind", [(400, "invalid_request"), (401, "auth"), (403, "forbidden"),
                                        (404, "upstream"), (418, "upstream")])
def test_other_statuses_are_not_retried(code, kind):
    # neutral body: a body naming the API key turns a 400 into "auth" (tested below)
    instance, transport, sleeps = client(status(code, body=b'{"errors": ["rejected"]}'))
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert len(transport.calls) == 1 and sleeps == [] and error.value.kind == kind


@pytest.mark.parametrize("exc, kind", [(socket.timeout("timed out"), "timeout"),
                                       (TimeoutError(), "timeout"),
                                       (ConnectionResetError("reset"), "network"),
                                       (OSError(f"failed GET /api/v4/search?apikey={KEY}"), "network")])
def test_timeouts_and_network_errors_are_not_retried(exc, kind):
    instance, transport, sleeps = client(exc, ok())
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert error.value.kind == kind and len(transport.calls) == 1 and sleeps == []
    assert error.value.__cause__ is None and error.value.__suppress_context__


# -----------------------------------------
# GNEWS CLIENT: KEY REDACTION
# -----------------------------------------

def test_redact_removes_key_and_apikey_parameters(monkeypatch):
    monkeypatch.setenv("GNEWS_API_KEY", KEY)
    text = f"GET /api/v4/search?q=a&apikey={KEY}&x=1 key={KEY} api_key=other API-KEY=zzz"
    cleaned = redact(text)
    assert KEY not in cleaned and "other" not in cleaned and "zzz" not in cleaned
    assert cleaned.count("[REDACTED]") >= 4


def test_key_never_appears_in_errors_logs_or_repr(caplog):
    caplog.set_level(logging.DEBUG)
    failures = [status(401), status(429, retry_after=999), status(500), status(500), status(500),
                OSError(f"https://gnews.io/api/v4/search?apikey={KEY}"), socket.timeout()]
    messages = []
    instance, _, _ = client(*failures)
    for _ in range(5):
        try:
            instance.search("KCR")
        except GNewsError as error:
            messages += [str(error), repr(error), str(error.args)]
    messages.append(repr(instance))
    everything = "\n".join(messages) + "\n" + caplog.text
    assert KEY not in everything and "apikey=" not in caplog.text
    assert "/api/v4/search?" not in caplog.text  # the full URL is never logged
    assert "x-api-key" not in caplog.text.lower()
    assert "GNews search lang=en max=10" in caplog.text


# -----------------------------------------
# GNEWS CLIENT: OFFICIAL DOCUMENTATION CONFORMANCE (mocked HTTP only)
#   docs.gnews.io/endpoints/search-endpoint, /authentication,
#   /error-handling, /query-syntax, gnews.io/faq
# -----------------------------------------

FIXED_NOW = datetime(2026, 12, 11, 18, 30, 0, tzinfo=timezone.utc)   # 5 h 30 min before 00:00 UTC
QUOTA_BODY = (b'{"errors": ["Your daily quota of 100 requests is used up. The quota resets at 00:00 UTC. '
              b'Upgrade to a plan with a higher daily quota: https://gnews.io/pricing"]}')
UNVERIFIED_BODY = b'{"errors": ["Your account\'s email address isn\'t verified. Go to https://gnews.io/verify-email"]}'
NO_ACCOUNT_BODY = b'{"errors": ["The API key doesn\'t match any account. Replace it with the API key shown on https://gnews.io/dashboard"]}'
MALFORMED_KEY_BODY = b'{"errors": ["The API key is malformed: an API key is 32 characters, digits 0-9 and letters a-f."]}'
MISSING_KEY_BODY = b'{"errors": ["The request has no API key. Send your API key in the apikey query parameter or the X-Api-Key header."]}'
SYNTAX_BODY = b'{"errors": {"q": "The query has a syntax error. Check quotes, parentheses, and the AND, OR, and NOT operators."}}'
PER_SECOND_BODY = b'{"errors": ["You sent too many requests per second, so this request was blocked. Wait 1 second."]}'


def fixed_client(*responses, **kwargs):
    transport = FakeTransport(*responses)
    sleeps = []
    instance = GNewsClient(KEY, transport=transport, sleep=sleeps.append, clock=lambda: FIXED_NOW, **kwargs)
    return instance, transport, sleeps


def test_key_is_sent_only_in_the_x_api_key_header_on_every_attempt():
    instance, transport, _ = fixed_client(status(503), status(429), ok())
    instance.search('"Revanth Reddy"', max_results=10)
    assert len(transport.calls) == 3
    for call in transport.calls:
        assert call["host"] == "gnews.io"
        assert call["path"].startswith("/api/v4/search?")
        assert call["headers"] == {"X-Api-Key": KEY}
        assert KEY not in call["path"] and "apikey" not in call["path"].lower()


def test_https_transport_sends_the_key_header_and_keeps_the_url_clean(monkeypatch):
    """The real transport, with http.client replaced: no socket is opened."""
    seen = {}

    class FakeSocket:
        def settimeout(self, value):
            seen["read_timeout"] = value

    class FakeResponse:
        status = 200

        def read(self, limit):
            seen["read_limit"] = limit
            return b'{"totalArticles": 0, "articles": []}'

        def getheaders(self):
            return [("Content-Type", "application/json")]

    class FakeConnection:
        def __init__(self, host, port, timeout, context):
            seen.update(host=host, port=port, connect_timeout=timeout)
            self.sock = FakeSocket()

        def connect(self):
            pass

        def request(self, method, path, headers):
            seen.update(method=method, path=path, headers=headers)

        def getresponse(self):
            return FakeResponse()

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr(gc.http.client, "HTTPSConnection", FakeConnection)
    GNewsClient(KEY, connect_timeout=3, read_timeout=8).search("KCR")
    assert (seen["host"], seen["port"], seen["method"]) == ("gnews.io", 443, "GET")
    assert seen["path"].startswith("/api/v4/search?") and KEY not in seen["path"]
    assert seen["headers"]["X-Api-Key"] == KEY
    assert seen["headers"]["Accept"] == "application/json"
    assert (seen["connect_timeout"], seen["read_timeout"]) == (3.0, 8.0)
    assert seen["read_limit"] == gc.MAX_RESPONSE_BYTES + 1 and seen["closed"]


def test_search_parameters_follow_the_documented_names_and_limits():
    params = GNewsClient.build_params('"KCR" OR "Chandrasekhar Rao"', lang="en", max_results=10,
                                      sortby="publishedAt", search_in=("title", "description"),
                                      country="in", from_time="2026-12-01T00:00:00Z",
                                      to_time="2026-12-10T00:00:00Z")
    assert params == {"q": '"KCR" OR "Chandrasekhar Rao"', "lang": "en", "max": "10", "sortby": "publishedAt",
                      "country": "in", "in": "title,description", "from": "2026-12-01T00:00:00Z",
                      "to": "2026-12-10T00:00:00Z"}
    assert "apikey" not in params
    assert gc.FREE_PLAN_MAX_RESULTS == gc.MAX_RESULTS_LIMIT == 10
    from app.news_schemas import MAX_FETCH_RESULTS
    assert MAX_FETCH_RESULTS <= gc.FREE_PLAN_MAX_RESULTS
    for bad in (11, 100):
        with pytest.raises(GNewsError) as error:
            GNewsClient.build_params("KCR", max_results=bad)
        assert error.value.kind == "invalid_request"


def test_query_length_and_whitespace():
    assert GNewsClient.build_params("x" * 200)["q"] == "x" * 200
    assert GNewsClient.build_params("  KCR    OR   BRS  ")["q"] == "KCR OR BRS"   # single spaces
    with pytest.raises(GNewsError):
        GNewsClient.build_params("x" * 201)
    with pytest.raises(GNewsError):
        GNewsClient.build_params("KCR\tOR BRS")                              # control characters


@pytest.mark.parametrize("query", [
    "KCR", '"KCR" OR "Chandrasekhar Rao"', '"Revanth Reddy"', '"BRS" AND Telangana',
    "Congress AND Telangana", "BJP AND Telangana", "(AI OR robotics) AND (companies OR market)",
    '"artificial intelligence" AND NOT "machine learning"', 'AI AND ("data center" OR "data centers")',
    '"Left - Right"', '"K.C.R"', "AI and chips", "తెలంగాణ", "Hyderabad2026",
])
def test_documented_query_syntax_is_accepted(query):
    assert gc.query_syntax_problem(query) is None
    GNewsClient.build_params(query)


@pytest.mark.parametrize("query, problem", [
    ('"KCR', "quotes"), ('KCR"', "quotes"), ("(KCR OR BRS", "parentheses"), ("KCR) OR (BRS", "parentheses"),
    ("Left - Right", "quoted"), ("K.C.R", "quoted"), ("Hello!", "quoted"), ("AI OR C++", "quoted"),
    ('"" OR KCR', "empty"),
])
def test_query_syntax_errors_are_refused_before_any_request(query, problem):
    assert problem in gc.query_syntax_problem(query)
    instance, transport, _ = fixed_client()
    with pytest.raises(GNewsError) as error:
        instance.search(query)
    assert error.value.kind == "invalid_request" and transport.calls == []


def test_every_configured_news_query_is_valid_for_gnews():
    from app.services.news_service import SEARCH_QUERIES
    assert SEARCH_QUERIES
    for key, query in SEARCH_QUERIES.items():
        assert len(query) <= gc.MAX_QUERY_LENGTH, key
        assert gc.query_syntax_problem(query) is None, key
        assert GNewsClient.build_params(query)["q"] == query, key            # sent unchanged


def test_403_daily_quota_is_its_own_kind_with_the_reset_time_and_is_not_retried():
    for body in (QUOTA_BODY, b'{"errors": {"quota": "Daily quota exceeded."}}'):
        instance, transport, sleeps = fixed_client(status(403, body=body), ok())
        with pytest.raises(GNewsError) as error:
            instance.search("KCR")
        assert error.value.kind == "quota_exhausted" and error.value.status == 403
        assert error.value.retry_after == 5.5 * 3600                       # until 00:00 UTC
        assert len(transport.calls) == 1 and sleeps == []                  # never retried
        assert "pricing" not in str(error.value) and KEY not in str(error.value)


def test_403_unverified_account_401_and_bad_keys_are_auth_and_not_retried():
    cases = [(403, UNVERIFIED_BODY, "auth"), (401, NO_ACCOUNT_BODY, "auth"), (401, b"", "auth"),
             (400, MALFORMED_KEY_BODY, "auth"), (400, MISSING_KEY_BODY, "auth"),
             (400, SYNTAX_BODY, "invalid_request"), (400, b"<html>", "invalid_request")]
    for code, body, kind in cases:
        instance, transport, sleeps = fixed_client(status(code, body=body), ok())
        with pytest.raises(GNewsError) as error:
            instance.search("KCR")
        assert (error.value.kind, error.value.status) == (kind, code), (code, body)
        assert error.value.retry_after is None
        assert len(transport.calls) == 1 and sleeps == []


def test_429_is_the_per_second_limit_retried_with_bounded_backoff():
    instance, transport, sleeps = fixed_client(status(429, body=PER_SECOND_BODY), ok())
    assert len(instance.search("KCR").articles) == 1
    assert sleeps == [1.0] and len(transport.calls) == 2
    instance, transport, sleeps = fixed_client(*[status(429, body=PER_SECOND_BODY)] * 5)
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert error.value.kind == "rate_limited" and error.value.kind != "quota_exhausted"
    assert len(transport.calls) == 1 + gc.DEFAULT_MAX_RETRIES and sleeps == [1.0, 2.0]


def test_quota_reset_time_is_utc_midnight_and_bounded():
    assert gc.seconds_until_quota_reset(datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)) == 86400.0
    assert gc.seconds_until_quota_reset(datetime(2026, 12, 11, 23, 59, 59, 900000, tzinfo=timezone.utc)) == 1.0
    ist = timezone(timedelta(hours=5, minutes=30))
    assert gc.seconds_until_quota_reset(datetime(2026, 12, 12, 0, 0, tzinfo=ist)) == 5.5 * 3600
    for moment in (FIXED_NOW, datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)):
        assert 1.0 <= gc.seconds_until_quota_reset(moment) <= gc.MAX_REPORTED_RETRY_AFTER


def test_provider_errors_map_to_distinct_api_errors():
    from app.services.news_service import provider_error
    quota = provider_error(GNewsError("quota_exhausted", "x", status=403, retry_after=19800.0))
    assert (quota.kind, quota.retry_after_seconds) == ("rate_limited", 19800.0)
    assert "daily quota" in quota.message and "00:00 UTC" in quota.message
    per_second = provider_error(GNewsError("rate_limited", "x", status=429, retry_after=1.0))
    assert per_second.kind == "rate_limited" and "request-rate" in per_second.message
    auth = provider_error(GNewsError("auth", "x", status=401))
    assert (auth.kind, auth.retry_after_seconds) == ("provider_auth", None)
    assert "quota" not in auth.message


def test_error_bodies_and_headers_never_leak_the_key(caplog):
    caplog.set_level(logging.DEBUG)
    leaky = (b'{"errors": ["apikey=' + KEY.encode() + b' X-Api-Key: ' + KEY.encode()
             + b' daily quota used up https://gnews.io/pricing"]}')
    messages = []
    for code in (400, 401, 403, 429, 500):
        instance, _, _ = fixed_client(*[status(code, body=leaky)] * 3)
        with pytest.raises(GNewsError) as error:
            instance.search("KCR")
        messages += [str(error.value), repr(error.value)]
    everything = "\n".join(messages) + caplog.text
    assert KEY not in everything and "x-api-key" not in everything.lower()


def test_redact_covers_header_forms(monkeypatch):
    monkeypatch.delenv("GNEWS_API_KEY", raising=False)
    for text in ("X-Api-Key: abcdef0123", "x-api-key=abcdef0123", "{'X-Api-Key': 'abcdef0123'}",
                 '{"X-Api-Key": "abcdef0123"}'):
        assert "abcdef0123" not in redact(text), text


# -----------------------------------------
# GNEWS CLIENT: 403 CLASSIFICATION AND QUOTA RESET TIME (mocked HTTP only)
# -----------------------------------------

AMBIGUOUS_403_BODIES = [
    b"",                                                     # empty
    b"<html><body>403 Forbidden</body></html>",              # proxy / CDN page
    b"not json",
    b'{"errors": "odd"}',                                    # errors is not a list or object
    b'{"message": "Your daily quota is used up"}',           # not the documented "errors" shape
    b'{"errors": ["Access denied."]}',                       # a reason that is neither documented 403
    b'{"errors": ["Daily quota used up and email address is not verified."]}',   # both: ambiguous
]


@pytest.mark.parametrize("body", AMBIGUOUS_403_BODIES)
def test_unclear_403_is_forbidden_never_assumed_quota_and_not_retried(body):
    instance, transport, sleeps = fixed_client(status(403, retry_after=60, body=body), ok())
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert (error.value.kind, error.value.status) == ("forbidden", 403)
    assert error.value.retry_after is None                   # no quota wait is invented
    assert len(transport.calls) == 1 and sleeps == []


def test_403_unverified_account_is_auth():
    instance, transport, sleeps = fixed_client(status(403, body=UNVERIFIED_BODY), ok())
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert (error.value.kind, error.value.retry_after) == ("auth", None)
    assert len(transport.calls) == 1 and sleeps == []


@pytest.mark.parametrize("message, expected", [
    ("Your daily quota of 100 requests is used up. The quota resets at 00:00 UTC.", 5.5 * 3600),
    ("Daily quota used up. The quota resets at 06:15 UTC.", 11 * 3600 + 45 * 60),   # later that night
    ("Daily quota used up. The quota resets at 18:00 UTC.", 23.5 * 3600),          # already passed today
    ("Daily quota used up. The quota resets at 18:30 UTC.", 86400.0),              # exactly now: next day
    ("Daily quota used up. The quota resets at 25:99 UTC.", 5.5 * 3600),           # malformed: 00:00 UTC
    ("Daily quota used up. The quota resets at 7:5 UTC.", 5.5 * 3600),             # malformed: 00:00 UTC
    ("Daily quota used up. The quota resets at noon UTC.", 5.5 * 3600),            # malformed: 00:00 UTC
    ("Daily quota used up. The quota resets at 00:00 IST.", 5.5 * 3600),           # not UTC: 00:00 UTC
    ("Daily quota used up.", 5.5 * 3600),                                          # no time: 00:00 UTC
])
def test_quota_reset_time_comes_from_the_provider_message(message, expected):
    import json as _json
    body = _json.dumps({"errors": [message]}).encode()
    instance, transport, sleeps = fixed_client(status(403, body=body), ok())
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert error.value.kind == "quota_exhausted"
    assert error.value.retry_after == expected
    assert len(transport.calls) == 1 and sleeps == []
    assert "resets" not in str(error.value)                  # provider text is not carried along


@pytest.mark.parametrize("header, expected", [
    ("120", 120.0),                  # a usable Retry-After wins
    ("999999", 86400.0),             # clamped to the 24 h cap
    ("0", 5.5 * 3600),               # unusable: the message / documented reset is used
    ("nan", 5.5 * 3600),
    ("-5", 5.5 * 3600),
    ("Wed, 21 Oct 2026 07:28:00 GMT", 5.5 * 3600),
])
def test_quota_reset_prefers_a_usable_retry_after_header(header, expected):
    instance, _, _ = fixed_client(status(403, retry_after=header, body=QUOTA_BODY))
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert (error.value.kind, error.value.retry_after) == ("quota_exhausted", expected)


def test_quota_reset_seconds_is_always_within_one_second_and_the_cap():
    for minute in range(0, 24 * 60, 7):
        now = FIXED_NOW.replace(hour=minute // 60, minute=minute % 60, second=13)
        for text in ("resets at 00:00 utc", "resets at 23:59 utc", "resets at 99:99 utc", ""):
            wait = gc.quota_reset_seconds(text, now)
            assert 1.0 <= wait <= gc.MAX_REPORTED_RETRY_AFTER, (now, text, wait)


def test_before_attempt_runs_before_every_attempt_and_can_stop_a_retry():
    order = []
    instance, transport, sleeps = fixed_client(status(503, body=b""), status(503, body=b""), ok())

    def hook():
        order.append(("admit", len(transport.calls)))

    instance.search("KCR", before_attempt=hook)
    assert order == [("admit", 0), ("admit", 1), ("admit", 2)]        # before each of the 3 attempts
    assert len(transport.calls) == 3

    class Refused(Exception):
        pass

    instance, transport, sleeps = fixed_client(status(503, body=b""), ok())
    admitted = []

    def refuse_retry():
        if admitted:
            raise Refused()
        admitted.append(1)

    with pytest.raises(Refused):
        instance.search("KCR", before_attempt=refuse_retry)
    assert len(transport.calls) == 1 and sleeps == [1.0]               # the retry was never sent


def test_quota_reset_with_naive_and_non_utc_clocks():
    naive = datetime(2026, 12, 11, 18, 30, 0)                           # naive: taken as UTC
    assert gc.seconds_until_quota_reset(naive) == 5.5 * 3600
    ist = timezone(timedelta(hours=5, minutes=30))
    same_moment_ist = datetime(2026, 12, 12, 0, 0, 0, tzinfo=ist)       # 18:30 UTC
    assert gc.seconds_until_quota_reset(same_moment_ist) == 5.5 * 3600
    assert gc.quota_reset_seconds("resets at 06:15 utc", same_moment_ist) == 11 * 3600 + 45 * 60
    behind = timezone(timedelta(hours=-8))
    assert gc.seconds_until_quota_reset(datetime(2026, 12, 11, 10, 30, tzinfo=behind)) == 5.5 * 3600
    # an IST clock through the client gives the UTC-based wait, not an IST-midnight one
    transport = FakeTransport(status(403, body=QUOTA_BODY))
    instance = GNewsClient(KEY, transport=transport, sleep=lambda _s: None, clock=lambda: same_moment_ist)
    with pytest.raises(GNewsError) as error:
        instance.search("KCR")
    assert (error.value.kind, error.value.retry_after) == ("quota_exhausted", 5.5 * 3600)


def test_quota_reset_at_and_around_utc_midnight():
    midnight = datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc)
    assert gc.seconds_until_quota_reset(midnight) == 86400.0                       # exactly at reset
    assert gc.seconds_until_quota_reset(midnight + timedelta(microseconds=1)) == (timedelta(days=1) - timedelta(microseconds=1)).total_seconds()
    assert gc.seconds_until_quota_reset(midnight - timedelta(seconds=1)) == 1.0
    assert gc.seconds_until_quota_reset(midnight - timedelta(milliseconds=200)) == 1.0   # floor of 1 s
    assert gc.quota_reset_seconds("resets at 00:00 utc", midnight, retry_after=999999) == 86400.0
    assert gc.quota_reset_seconds("resets at 23:59 utc", midnight) == 86340.0


# -----------------------------------------
# GNEWS CLIENT: RESPONSE VALIDATION
# -----------------------------------------

def test_valid_response_drops_body_and_counts_rejects():
    payload = body([article(), article(title=""), article(url=None), {"nonsense": 1}, "text",
                    article(id=987, url="https://news.example.com/b")], total=6)
    result = client(ok(payload))[0].search("KCR")
    assert result.total_articles == 6 and result.rejected == 4 and len(result.articles) == 2
    assert result.articles[1].id == "987"
    assert not hasattr(result.articles[0], "content")
    assert "FULL BODY" not in result.model_dump_json()


@pytest.mark.parametrize("payload, content_type", [
    (b"not json", "application/json"),
    (b"\xff\xfe", "application/json"),
    (b"[]", "application/json"),
    (b'{"totalArticles": 1}', "application/json"),
    (b'{"totalArticles": -1, "articles": []}', "application/json"),
    (b'{"totalArticles": "5", "articles": []}', "application/json"),
    (b'{"totalArticles": true, "articles": []}', "application/json"),
    (b'{"articles": "x"}', "application/json"),
    (body(), "text/html"),
    (b"{" + b" " * (gc.MAX_RESPONSE_BYTES + 1) + b"}", "application/json"),
])
def test_malformed_provider_responses_are_errors(payload, content_type):
    with pytest.raises(GNewsError) as error:
        client(ok(payload, content_type))[0].search("KCR")
    assert error.value.kind == "invalid_response"


# -----------------------------------------
# NORMALISER
# -----------------------------------------

@pytest.mark.parametrize("url, expected", [
    ("https://News.Example.COM/a?b=1#frag", "https://news.example.com/a?b=1"),
    ("HTTP://example.com", "http://example.com/"),
    ("  https://example.com/x  ", "https://example.com/x"),
    ("https://example.com:8443/x", "https://example.com:8443/x"),
    ("https://example.com/తెలుగు", "https://example.com/తెలుగు"),
])
def test_valid_urls(url, expected):
    assert nn.validate_article_url(url) == expected


@pytest.mark.parametrize("url", [
    None, 5, "", "   ", "javascript:alert(1)", "data:text/html,x", "ftp://example.com/a",
    "file:///etc/passwd", "//example.com/a", "https:///nohost", "https://user:pw@example.com/",
    "https://user@example.com/", "https://exa mple.com/", "https://example.com/a\nb",
    "https://example.com/\x00", "https://example.com:99999/", "mailto:a@example.com",
    "https://example.com/" + "a" * 2048,
])
def test_invalid_urls_are_rejected(url):
    with pytest.raises(nn.ArticleRejected):
        nn.validate_article_url(url)


def test_url_byte_limit_matches_the_database_check():
    base = "https://x/"
    fits = base + "త" * 679 + "a"           # 10 + 2037 + 1 = 2048 bytes
    assert len(fits.encode()) == 2048 and nn.validate_article_url(fits) == fits
    with pytest.raises(nn.ArticleRejected):
        nn.validate_article_url(fits + "a")


def test_text_normalisation():
    assert nn.normalize_text("  A\tb\n\n c\u0000d‮ ") == "A b c d"
    assert nn.normalize_text("Café") == "Café"                 # NFC
    assert nn.normalize_text("స్‌త") == "స్‌త"  # ZWNJ kept
    assert nn.normalize_text("   ") is None and nn.normalize_text(None) is None
    assert nn.normalize_text("x" * 50, 10) == "x" * 10


def test_content_hash():
    first = nn.content_hash("KCR  says", "Farm loans")
    assert len(first) == 64 and all(c in "0123456789abcdef" for c in first)
    assert first == nn.content_hash("kcr says", " farm   LOANS ")     # case and spacing
    assert first != nn.content_hash("KCR says", "Farm loan")
    assert nn.content_hash("a", "b") != nn.content_hash("a b", None)   # field boundary kept
    assert nn.content_hash("t", None) == nn.content_hash("t", "")


@pytest.mark.parametrize("value, expected", [
    ("2026-12-10T08:30:00Z", datetime(2026, 12, 10, 8, 30, tzinfo=timezone.utc)),
    ("2026-12-10T14:00:00+05:30", datetime(2026, 12, 10, 8, 30, tzinfo=timezone.utc)),
    ("2026-12-10T08:30:00.123z", datetime(2026, 12, 10, 8, 30, 0, 123000, tzinfo=timezone.utc)),
    ("2026-12-10T08:30:00", None),       # no zone: unknown, not guessed
    ("yesterday", None), ("", None), (None, None), (12345, None),
])
def test_published_at_is_timezone_aware(value, expected):
    result = nn.parse_published_at(value)
    assert result == expected
    if result is not None:
        assert result.tzinfo is not None and result.utcoffset() == timedelta(0)


def test_normalize_gnews_article_keeps_no_body():
    row = normalized()
    assert row.provider == "gnews" and row.provider_article_id == "abc123"
    assert row.article_url == "https://news.example.com/politics/kcr-farm-loans"
    assert row.published_at == datetime(2026, 12, 10, 8, 30, tzinfo=timezone.utc)
    assert row.language == "en" and row.source_name == "Example News"
    assert row.content_hash == nn.content_hash(row.title, row.description)
    assert "content" not in row.__dataclass_fields__ and "FULL BODY" not in repr(row)


def test_normalize_gnews_article_edge_cases():
    assert normalized(source={"name": "S", "url": "javascript:x"}).source_url is None
    assert normalized(lang=None).language is None
    from app.services.gnews_client import GNewsArticle
    item = GNewsArticle.model_validate(article(lang=None))
    assert nn.normalize_gnews_article(item, requested_language="en").language == "en"
    with pytest.raises(nn.ArticleRejected):
        normalized(url="javascript:alert(1)")
    with pytest.raises(nn.ArticleRejected):
        normalized(title="\u0000 ​ ")


# -----------------------------------------
# ARTICLE UPSERT
# -----------------------------------------

def count(db):
    return db.execute(select(func.count()).select_from(NewsArticle)).scalar()


def test_insert_then_same_url_updates(db):
    row, created = upsert_article(db, normalized(id=None))
    db.commit()
    first_id, first_fetched = row.id, row.fetched_at
    again, created_again = upsert_article(db, normalized(id=None, title="Updated title"))
    db.commit()
    assert created and not created_again and again.id == first_id and count(db) == 1
    assert again.title == "Updated title" and again.fetched_at == first_fetched
    assert again.content_hash == nn.content_hash("Updated title", again.description)


def test_url_variants_are_one_article(db):
    upsert_article(db, normalized(id=None, url="https://NEWS.example.com/politics/kcr-farm-loans#top"))
    upsert_article(db, normalized(id=None, url="https://news.example.com/politics/kcr-farm-loans"))
    db.commit()
    assert count(db) == 1


def test_same_provider_id_with_new_url_updates_and_keeps_url(db):
    row, _ = upsert_article(db, normalized())
    db.commit()
    again, created = upsert_article(db, normalized(url="https://mirror.example.com/x"))
    db.commit()
    assert not created and again.id == row.id and count(db) == 1
    assert again.article_url == "https://news.example.com/politics/kcr-farm-loans"


def test_provider_id_is_recorded_once_and_never_overwritten(db):
    row, _ = upsert_article(db, normalized(id=None))
    upsert_article(db, normalized(id="first-id"))
    upsert_article(db, normalized(id="second-id"))
    db.commit()
    assert row.provider_article_id == "first-id" and count(db) == 1


def test_known_publication_time_is_not_erased(db):
    row, _ = upsert_article(db, normalized())
    upsert_article(db, normalized(publishedAt=None))
    db.commit()
    db.refresh(row)
    assert row.published_at is not None


def test_different_urls_are_different_articles(db):
    upsert_article(db, normalized(id=None, url="https://a.example.com/1"))
    upsert_article(db, normalized(id=None, url="https://a.example.com/2"))
    db.commit()
    assert count(db) == 2


def test_unnormalised_article_is_refused(db):
    import dataclasses
    with pytest.raises(ValueError):
        upsert_article(db, dataclasses.replace(normalized(), content_hash="short"))


def test_concurrent_insert_loser_updates_the_winner_row(db, monkeypatch):
    """Another session commits the article between our lookup and insert."""
    winner_session = Session(db.get_bind())
    winner, _ = upsert_article(winner_session, normalized(title="Winner"))
    winner_session.commit()
    winner_id = winner.id
    winner_session.close()

    # Our session keeps other pending work that must survive the conflict.
    other, _ = upsert_article(db, normalized(id="other", url="https://other.example.com/1"))

    real_find, calls = news_crud._find_article, []

    def stale_first_lookup(*args):
        calls.append(1)
        return None if len(calls) == 1 else real_find(*args)

    monkeypatch.setattr(news_crud, "_find_article", stale_first_lookup)
    row, created = upsert_article(db, normalized(title="Loser"))
    db.commit()
    assert not created and row.id == winner_id and row.title == "Loser" and len(calls) == 2
    assert count(db) == 2 and db.get(NewsArticle, other.id) is not None


def test_conflict_that_cannot_be_resolved_is_raised(db, monkeypatch):
    from sqlalchemy.exc import IntegrityError
    upsert_article(db, normalized())
    db.commit()
    monkeypatch.setattr(news_crud, "_find_article", lambda *args: None)
    with pytest.raises(IntegrityError):
        upsert_article(db, normalized())


def test_threads_inserting_the_same_article_make_one_row(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}", connect_args={"timeout": 30})
    NewsArticle.metadata.create_all(engine, tables=[NewsArticle.__table__, NewsAnalysis.__table__])
    barrier, errors = threading.Barrier(4), []

    def worker():
        try:
            with Session(engine) as session:
                barrier.wait()
                upsert_article(session, normalized())
                session.commit()
        except Exception as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    with Session(engine) as session:
        assert errors == [] and count(session) == 1
    engine.dispose()


# -----------------------------------------
# EXISTING save_news_analysis BEHAVIOUR (unchanged)
# -----------------------------------------

def test_save_news_analysis_still_updates_one_row_per_article_and_target(db):
    row, _ = upsert_article(db, normalized())
    first = save_news_analysis(db, article_id=row.id, target="Congress", target_mentioned=True,
                               sentiment="Negative", sentiment_confidence=0.7)
    second = save_news_analysis(db, article_id=row.id, target="CONGRESS", target_mentioned=True,
                                sentiment="Positive", sentiment_confidence=0.6)
    db.commit()
    assert first.id == second.id and second.target == "congress" and second.sentiment == "Positive"
    assert db.execute(select(func.count()).select_from(NewsAnalysis)).scalar() == 1
    for bad in ("Harish", "", "KCR vs Revanth"):
        with pytest.raises(ValueError):
            save_news_analysis(db, article_id=row.id, target=bad, target_mentioned=False)


# -----------------------------------------
# ANALYSIS
# -----------------------------------------

def fake_sentiment(label="Negative", confidence=0.83):
    calls = []

    def run(text):
        calls.append(text)
        return {"sentiment": label, "confidence": confidence}
    return run, calls


def test_english_article_is_analysed_with_existing_services():
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article("KCR criticises Congress", "BRS chief KCR attacked the government.",
                                 "en", "kcr", sentiment_fn=sentiment)
    assert result.target == "kcr" and result.target_mentioned is True
    assert (result.sentiment, result.sentiment_confidence) == ("Negative", 0.83)
    assert result.sentiment_model == nas.SENTIMENT_MODEL
    assert result.stance in nas.STANCE_LABELS and result.stance_method == "keyword_rules_comment_tuned_v1"
    assert 0 <= result.stance_confidence <= 1
    assert calls == ["KCR criticises Congress . BRS chief KCR attacked the government."]


def test_stance_uses_the_existing_rules_unchanged():
    from app.services.stance_service import analyze_stance
    title, description = "People praise Revanth Reddy", "Great work by Revanth Reddy for Telangana."
    result = nas.analyze_article(title, description, "en", "Revanth Reddy", sentiment_fn=fake_sentiment()[0])
    expected = analyze_stance(nas.article_text(title, description), target="revanth reddy")
    assert (result.stance, result.stance_confidence) == (expected["stance"], expected["confidence"])


@pytest.mark.parametrize("language, reason", [("te", nas.NOT_ANALYZED_LANGUAGE),
                                              ("hi", nas.NOT_ANALYZED_LANGUAGE),
                                              (None, nas.NOT_ANALYZED_UNKNOWN_LANGUAGE),
                                              ("not a code", nas.NOT_ANALYZED_UNKNOWN_LANGUAGE)])
def test_unsupported_languages_are_not_analysed(language, reason):
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article("కేసీఆర్ వార్తలు", "KCR news", language, "KCR", sentiment_fn=sentiment)
    assert calls == []                                  # the model is never run
    assert result.target_mentioned is True               # mention is still recorded
    assert result.sentiment is None and result.sentiment_confidence is None
    assert result.stance is None and result.stance_confidence is None
    assert result.sentiment_model is None and result.stance_method is None
    assert result.stance_reason == reason


def test_unknown_model_output_is_not_analysed_not_guessed():
    result = nas.analyze_article("KCR speech", None, "en", "KCR",
                                 sentiment_fn=lambda text: {"sentiment": "LABEL_7", "confidence": 0.99})
    assert result.sentiment is None and result.sentiment_confidence is None and result.sentiment_model is None
    out_of_range = nas.analyze_article("KCR speech", None, "en", "KCR",
                                       sentiment_fn=lambda text: {"sentiment": "Positive", "confidence": 7})
    assert out_of_range.sentiment == "Positive" and out_of_range.sentiment_confidence is None


def test_no_invented_scores_when_stance_rules_give_nothing():
    result = nas.analyze_article("KCR speech", None, "en", "KCR", sentiment_fn=fake_sentiment()[0],
                                 stance_fn=lambda text, target: {"stance": "Maybe", "confidence": 0.5})
    assert (result.stance, result.stance_confidence, result.stance_method) == (None, None, None)


def test_target_not_mentioned_is_recorded():
    result = nas.analyze_article("Hyderabad rains flood roads", "Traffic slow in the city.", "en",
                                 "KCR", sentiment_fn=fake_sentiment("Neutral", 0.9)[0])
    assert result.target_mentioned is False


@pytest.mark.parametrize("target", ["", "Harish", "KCR vs Revanth"])
def test_bad_targets_are_refused(target):
    with pytest.raises(ValueError):
        nas.analyze_article("KCR", None, "en", target, sentiment_fn=fake_sentiment()[0])


def test_analysis_result_saves_through_existing_crud(db):
    row, _ = upsert_article(db, normalized())
    result = nas.analyze_article(row.title, row.description, row.language, "KCR",
                                 sentiment_fn=fake_sentiment()[0])
    saved = save_news_analysis(db, article_id=row.id, **result.as_save_kwargs())
    db.commit()
    assert saved.target == "kcr" and saved.stance_method == "keyword_rules_comment_tuned_v1"
    not_analyzed = nas.analyze_article(row.title, row.description, "te", "KCR")
    saved = save_news_analysis(db, article_id=row.id, **not_analyzed.as_save_kwargs())
    db.commit()
    assert saved.sentiment is None and saved.stance is None  # passes the database CHECKs


def test_scope_text_never_claims_public_opinion():
    for text in (nas.ANALYSIS_SCOPE, nas.__doc__):
        lowered = text.lower()
        assert "not public opinion" in lowered
    assert "probability" not in nas.ANALYSIS_SCOPE.lower()


def test_sentiment_model_is_not_loaded_at_import():
    import subprocess
    import sys
    code = ("import sys, app.services.news_analysis_service, app.services.gnews_client, "
            "app.services.news_normalizer, app.news_schemas; "
            "print('transformers' in sys.modules, 'app.services.sentiment_service' in sys.modules)")
    result = subprocess.run([sys.executable, "-c", code], cwd=str(BACKEND), capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-1500:]
    assert result.stdout.strip().splitlines()[-1] == "False False"


# -----------------------------------------
# SCHEMAS
# -----------------------------------------

def test_fetch_request_validation():
    request = NewsFetchRequest(target="  KCR ")
    assert request.target == "KCR" and request.max_results == 10 and request.language == "en"
    for bad in ({"target": " "}, {"target": "x" * 101}, {"target": "KCR", "max_results": 11},
                {"target": "KCR", "max_results": 0}, {"target": "KCR", "language": "te"},
                {"target": "KCR", "apikey": "x"}):
        with pytest.raises(ValidationError):
            NewsFetchRequest(**bad)


def test_articles_query_requires_aware_times():
    NewsArticlesQuery(target="KCR", published_from=datetime(2026, 1, 1, tzinfo=timezone.utc))
    with pytest.raises(ValidationError):
        NewsArticlesQuery(target="KCR", published_from=datetime(2026, 1, 1))
    with pytest.raises(ValidationError):
        NewsArticlesQuery(target="KCR", page_size=51)


def test_analysis_out_documents_scores_and_allows_not_analysed():
    out = NewsAnalysisOut(target="kcr", target_mentioned=True, sentiment=None, sentiment_confidence=None,
                          stance=None, stance_rule_score=None, analyzed_at=datetime.now(timezone.utc))
    assert out.sentiment is None
    description = NewsAnalysisOut.model_fields["stance_rule_score"].description
    assert "NOT a probability" in description
    with pytest.raises(ValidationError):
        NewsAnalysisOut(target="kcr", target_mentioned=True, sentiment="Happy", sentiment_confidence=0.5,
                        stance=None, stance_rule_score=None, analyzed_at=datetime.now(timezone.utc))


# -----------------------------------------
# ISOLATION FROM THE RUNNING API
# -----------------------------------------

def test_new_news_modules_are_not_on_the_startup_path():
    # news_router.py is the (unregistered) News router itself: main.py must not
    # reference it, and no other router may import any News module.
    routers = [p for p in sorted((BACKEND / "app" / "routers").glob("*.py")) if p.name != "news_router.py"]
    for path in [BACKEND / "main.py"] + routers:
        text = path.read_text(encoding="utf-8")
        for name in ("gnews_client", "news_normalizer", "news_analysis_service", "news_schemas",
                     "news_crud", "news_models", "news_service", "news_router"):
            assert name not in text, f"{path.name} imports {name}"


def test_env_example_has_only_a_placeholder_key():
    text = (BACKEND / ".env.example").read_text(encoding="utf-8")
    line = next(l for l in text.splitlines() if l.startswith("GNEWS_API_KEY="))
    assert line == "GNEWS_API_KEY=your-gnews-api-key"


# -----------------------------------------
# SCRIPT SAFEGUARD: the reported language is not trusted alone
# -----------------------------------------

TELUGU_TITLE = "కేసీఆర్ బహిరంగ సభలో ప్రసంగం"      # "KCR speaks at a public meeting"


def _not_analysed(result, reason):
    assert result.sentiment is None and result.sentiment_confidence is None
    assert result.stance is None and result.stance_confidence is None
    assert result.sentiment_model is None and result.stance_method is None
    assert result.stance_reason == reason


def test_script_check_counts_letters_and_marks_by_script():
    # త ె ల ం గ ా ణ: 4 letters + 3 vowel signs / anusvara (marks), all Telugu
    assert nas.script_check("తెలంగాణ") == nas.ScriptCheck(latin=0, non_latin=7, main_non_latin_script="Telugu")
    assert nas.script_check("KCR, 2026: ₹500!") == nas.ScriptCheck(latin=3, non_latin=0, main_non_latin_script=None)
    assert nas.script_check("") == nas.ScriptCheck(0, 0, None)
    assert nas.script_check(None) == nas.ScriptCheck(0, 0, None)


@pytest.mark.parametrize("text", [
    "Café owners in Hyderabad",                      # precomposed é
    "Café owners in Hyderabad",                # e + combining accent (script-neutral)
    "ＫＣＲ speaks in 𝐇𝐲𝐝𝐞𝐫𝐚𝐛𝐚𝐝",                    # fullwidth and mathematical Latin
    "Telanganaʼs chief minister",               # modifier-letter apostrophe
])
def test_latin_variants_count_as_latin(text):
    check = nas.script_check(text)
    assert check.non_latin == 0 and check.reason is None


def test_telugu_text_reported_as_english_is_not_analysed():
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article(TELUGU_TITLE, None, "en", "KCR", sentiment_fn=sentiment)
    assert calls == []                                        # the English model never sees it
    _not_analysed(result, nas.NOT_ANALYZED_SCRIPT.format(script="Telugu"))
    assert "Telugu script" in result.stance_reason and len(result.stance_reason) <= nas.MAX_REASON_CHARS


def test_telugu_title_with_english_description_is_not_analysed():
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article(TELUGU_TITLE, "KCR addressed supporters.", "en", "KCR", sentiment_fn=sentiment)
    assert calls == [] and result.target_mentioned is True    # mention still recorded
    _not_analysed(result, nas.NOT_ANALYZED_SCRIPT.format(script="Telugu"))


def test_plain_english_is_analysed():
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article("KCR criticises Congress", "BRS chief KCR attacked the government.",
                                 "en", "KCR", sentiment_fn=sentiment)
    assert len(calls) == 1 and result.sentiment == "Negative" and result.stance_method == nas.STANCE_METHOD


def test_mixed_script_threshold_is_exact_and_explainable():
    # 9 Latin + 1 Telugu letter: exactly 10 % non-Latin -> analysed
    at_limit = "abcdefghi త"
    assert nas.script_check(at_limit).non_latin_share == pytest.approx(0.10)
    assert nas.script_check(at_limit).reason is None
    # 8 Latin + 2 Telugu letters: 20 % -> not analysed
    over = "abcdefgh తత"
    assert nas.script_check(over).reason == nas.NOT_ANALYZED_SCRIPT.format(script="Telugu")


def test_english_headline_quoting_one_short_telugu_word_is_analysed():
    sentiment, calls = fake_sentiment()
    title = "KCR ends his long speech to supporters in Hyderabad with the slogan జై"   # one Telugu word: 2 of 58 script characters
    assert 0 < nas.script_check(title).non_latin_share <= nas.MAX_NON_LATIN_SHARE
    result = nas.analyze_article(title, None, "en", "KCR", sentiment_fn=sentiment)
    assert len(calls) == 1 and result.sentiment == "Negative"


def test_english_headline_with_a_telugu_phrase_is_not_analysed():
    sentiment, calls = fake_sentiment()
    title = "KCR says జై తెలంగాణ at rally"
    assert nas.script_check(title).non_latin_share > nas.MAX_NON_LATIN_SHARE
    result = nas.analyze_article(title, None, "en", "KCR", sentiment_fn=sentiment)
    assert calls == []
    _not_analysed(result, nas.NOT_ANALYZED_SCRIPT.format(script="Telugu"))


@pytest.mark.parametrize("title, script", [
    ("केसीआर ने रैली को संबोधित किया", "Devanagari"),
    ("КЧР выступил на митинге", "Cyrillic"),
    ("كي سي آر يتحدث في تجمع", "Arabic"),
    ("KCR 在集会上发表讲话", "CJK"),
    ("கேசிஆர் பேரணியில் உரை", "Tamil"),
])
def test_other_non_latin_scripts_reported_as_english_are_not_analysed(title, script):
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article(title, None, "en", "KCR", sentiment_fn=sentiment)
    assert calls == []
    _not_analysed(result, nas.NOT_ANALYZED_SCRIPT.format(script=script))


def test_text_without_any_latin_letters_is_not_analysed():
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article("2026 — ₹500 / 10%", None, "en", "KCR", sentiment_fn=sentiment)
    assert calls == []
    _not_analysed(result, nas.NOT_ANALYZED_NO_LATIN_TEXT)


@pytest.mark.parametrize("title", ["KCR speaks at rally", TELUGU_TITLE])
def test_missing_language_stays_unknown_and_is_not_analysed(title):
    # analyze_article itself never assumes English for a missing language
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article(title, None, None, "KCR", sentiment_fn=sentiment)
    assert calls == []
    _not_analysed(result, nas.NOT_ANALYZED_UNKNOWN_LANGUAGE)


def test_reported_non_english_language_keeps_its_own_reason_even_in_latin_script():
    result = nas.analyze_article("KCR parle à Hyderabad", None, "fr", "KCR", sentiment_fn=fake_sentiment()[0])
    _not_analysed(result, nas.NOT_ANALYZED_LANGUAGE)


def test_romanised_telugu_in_latin_script_is_a_documented_limitation():
    """Script cannot tell romanised Telugu from English: it is still analysed (documented)."""
    sentiment, calls = fake_sentiment()
    result = nas.analyze_article("KCR sabha lo prasangam chesaru", None, "en", "KCR", sentiment_fn=sentiment)
    assert len(calls) == 1 and result.sentiment is not None
