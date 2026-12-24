"""
Executable API tests for POST /youtube/fetch-comments
(app/routers/youtube_router.py).

Fully offline:
* The YouTube service and the sentiment model are replaced by stub
  modules in sys.modules for the duration of each test (importing the
  real ones would build a Google API client and load a transformer
  model). The router is imported fresh against the stubs and removed
  again afterwards, so other tests are unaffected.
* The stance function is replaced by a deterministic stub; the real
  target matcher, preprocessing and target summary run unchanged.
* Most tests use an in-memory SQLite with the YouTube tables only.
* published_at: the real service passes YouTube's publishedAt text
  through unchanged (app/services/youtube_service.py), e.g.
  "2026-12-10T08:30:00Z", and the router stores that text in
  comments.published_at (TIMESTAMP WITHOUT TIME ZONE). SQLAlchemy's
  SQLite DateTime accepts only datetime objects, so the SQLite fixture
  converts the text into the value PostgreSQL stores for it (see
  sqlite_storable). The real text is sent end to end on PostgreSQL by
  the tests at the end of this file, which run only against the
  guarded disposable database (same rules as test_news_postgres.py).
* Requests go through the real FastAPI app via the ASGI helper of
  test_news_api (httpx is not installed).
"""

import contextlib
import importlib
import os
import re
import sys
import types
from datetime import datetime

import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db

from .test_news_api import call

ROUTER_MODULE = "app.routers.youtube_router"
VIDEO_ID = "abcdefghijk"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"

# Exactly what the YouTube Data API returns in snippet.publishedAt
# (RFC 3339, UTC, "Z" suffix) and get_video_comments passes on.
PUBLISHED = "2026-12-10T08:30:00Z"
YOUTUBE_PUBLISHED_FORMAT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
# What PostgreSQL stores for PUBLISHED in a TIMESTAMP WITHOUT TIME ZONE
# column: the UTC wall-clock time, without a zone.
PUBLISHED_STORED = datetime(2026, 12, 10, 8, 30, 0)


def sqlite_storable(comments):
    """SQLite only: the stored value PostgreSQL derives from the text
    (UTC wall clock, naive), because SQLite cannot take the text."""
    converted = []
    for comment in comments:
        value = comment["published_at"]
        assert isinstance(value, str) and YOUTUBE_PUBLISHED_FORMAT.match(value), value
        stored = datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        converted.append({**comment, "published_at": stored})
    return converted

# comment text -> (sentiment, stance). The real matcher decides relevance.
ANALYSIS = {
    "KCR did great work for Telangana": ("Positive", "Support"),
    "KCR failed the farmers badly": ("Negative", "Oppose"),
    "Watched K Chandrashekar Rao speech today": ("Neutral", "Neutral"),
    "Nice video, thanks for uploading": ("Positive", "No Political Stance"),
    "KTR spoke well at the meeting": ("Neutral", "No Political Stance"),
    "BJP rally was crowded": ("Negative", "No Political Stance"),
}
MENTIONS_KCR = {
    "KCR did great work for Telangana",
    "KCR failed the farmers badly",
    "Watched K Chandrashekar Rao speech today",
}


def youtube_comments():
    return [
        {"comment_id": f"yt-{n}", "author": f"user{n}", "comment": text,
         "likes": n, "published_at": PUBLISHED}
        for n, text in enumerate(ANALYSIS, start=1)
    ]


class Fakes:
    """Records every call to the stubbed services."""

    def __init__(self):
        self.details_calls = []
        self.comments_calls = []
        self.sentiment_calls = []
        self.stance_calls = []
        self.video = {"video_id": VIDEO_ID, "title": "Assembly debate", "channel_name": "Civic Channel"}
        self.comments = youtube_comments()
        self.details_error = None       # exception raised by get_video_details, if set
        self.comments_error = None      # exception raised by get_video_comments, if set

    def get_video_details(self, video_id):
        self.details_calls.append(video_id)
        if self.details_error is not None:
            raise self.details_error
        return self.video

    def get_video_comments(self, video_id, max_comments=3000):
        self.comments_calls.append(video_id)
        if self.comments_error is not None:
            raise self.comments_error
        return list(self.comments)

    def analyze_sentiment(self, text):
        self.sentiment_calls.append(text)
        return {"sentiment": ANALYSIS.get(text, ("Neutral", None))[0], "confidence": 0.875}

    def analyze_stance(self, text, target=None):
        self.stance_calls.append((text, target))
        stance = ANALYSIS.get(text, (None, "No Political Stance"))[1]
        return {"stance": stance, "confidence": 1.0 if stance == "No Political Stance" else 0.85}


@contextlib.contextmanager
def stubbed_router_app(fakes, Session):
    """FastAPI app with the real router imported against the stubs and
    get_db bound to Session. Restores sys.modules afterwards."""
    youtube_stub = types.ModuleType("app.services.youtube_service")
    youtube_stub.get_video_details = fakes.get_video_details
    youtube_stub.get_video_comments = fakes.get_video_comments
    sentiment_stub = types.ModuleType("app.services.sentiment_service")
    sentiment_stub.analyze_sentiment = fakes.analyze_sentiment

    import app.routers as routers_package
    names = ("app.services.youtube_service", "app.services.sentiment_service", ROUTER_MODULE)
    saved_modules = {name: sys.modules.get(name) for name in names}
    saved_attr = getattr(routers_package, "youtube_router", None)

    try:
        sys.modules["app.services.youtube_service"] = youtube_stub
        sys.modules["app.services.sentiment_service"] = sentiment_stub
        sys.modules.pop(ROUTER_MODULE, None)
        router_module = importlib.import_module(ROUTER_MODULE)
        assert router_module.get_video_details == fakes.get_video_details     # stubs in use
        assert router_module.analyze_sentiment == fakes.analyze_sentiment
        router_module.analyze_stance = fakes.analyze_stance

        app = FastAPI()
        app.include_router(router_module.router)

        def override_db():
            db = Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_db
        yield types.SimpleNamespace(app=app, fakes=fakes, Session=Session,
                                    post=lambda body: call(app, "POST", "/youtube/fetch-comments", body=body))
    finally:
        for name, module in saved_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        if saved_attr is None:
            if hasattr(routers_package, "youtube_router"):
                delattr(routers_package, "youtube_router")
        else:
            routers_package.youtube_router = saved_attr


YOUTUBE_TABLES = [models.Video.__table__, models.Comment.__table__,
                  models.YouTubeJob.__table__, models.Sentiment.__table__]


def make_sqlite_engine():
    """In-memory SQLite with working SAVEPOINTs (crud.py uses them) and
    foreign keys on. pysqlite's own transaction handling breaks
    SAVEPOINT, so it is switched off and BEGIN is emitted explicitly
    (same recipe as test_news_api.make_engine)."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys = ON")

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    models.Base.metadata.create_all(engine, tables=YOUTUBE_TABLES)
    return engine


def app_sessionmaker(engine):
    """Same session settings as app/database.py (autoflush off)."""
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def api():
    fakes = Fakes()
    fakes.comments = sqlite_storable(fakes.comments)       # SQLite cannot store the text form
    engine = make_sqlite_engine()
    try:
        with stubbed_router_app(fakes, app_sessionmaker(engine)) as harness:
            harness.engine = engine
            yield harness
    finally:
        engine.dispose()


def counts(Session):
    with Session() as db:
        return (db.query(models.Video).count(), db.query(models.Comment).count(),
                db.query(models.Sentiment).count())


# -----------------------------------------
# SUCCESS: RESPONSE CONTRACT AND COUNTS
# -----------------------------------------

def test_fetch_comments_response_contract_and_counts(api):
    response = api.post({"url": URL, "target": " KCR "})
    assert response["status"] == 200, response["json"]
    body = response["json"]

    # Backward-compatible top-level fields (present before this change)
    assert body["message"] == ("Video, comments, preprocessing, sentiment and target-aware "
                               "stance analysis completed successfully")
    assert body["target"] == "KCR"                                   # stripped
    assert body["video"]["youtube_video_id"] == VIDEO_ID
    assert body["video"]["title"] == "Assembly debate"
    assert body["video"]["channel_name"] == "Civic Channel"
    assert isinstance(body["video"]["id"], int)
    assert body["total_comments"] == 6
    assert body["new_comments_analyzed"] == 6
    assert body["existing_comments"] == 0

    # Per-comment: old fields unchanged, plus target_relevant from the real matcher
    old_keys = {"comment_id", "author", "comment", "cleaned_text", "language", "is_emoji_only", "likes",
                "published_at", "sentiment", "confidence", "stance_target", "stance", "stance_confidence"}
    assert len(body["comments"]) == 6
    for item in body["comments"]:
        assert old_keys | {"target_relevant"} == set(item), set(item) ^ (old_keys | {"target_relevant"})
        expected_sentiment, expected_stance = ANALYSIS[item["comment"]]
        assert item["target_relevant"] is (item["comment"] in MENTIONS_KCR), item["comment"]
        assert item["sentiment"] == expected_sentiment
        assert item["stance"] == expected_stance
        assert item["stance_target"] == "KCR"
        assert item["confidence"] == pytest.approx(0.875)
        assert item["published_at"].startswith("2026-12-10T08:30:00")
    assert [c["comment_id"] for c in body["comments"]] == [f"yt-{n}" for n in range(1, 7)]
    # KTR is a different person: not counted as a KCR mention
    assert next(c for c in body["comments"] if c["comment"].startswith("KTR"))["target_relevant"] is False

    # Relevance totals
    assert body["target_relevant_comments"] == 3
    assert body["target_irrelevant_comments"] == 3

    # Legacy target_sentiment / target_stance blocks
    assert body["target_sentiment"] == {"target": "KCR", "total_analyzed": 3,
                                        "positive": 1, "neutral": 1, "negative": 1}
    assert body["target_stance"] == {"target": "KCR", "total_analyzed": 3, "support": 1, "oppose": 1,
                                     "neutral": 1, "uncertain": 0,
                                     "no_political_stance": 3}       # = comments NOT mentioning the target

    # target_summary: the consistent per-video metrics
    summary = body["target_summary"]
    assert body["target_summary_unavailable_reason"] is None
    assert summary["target"] == "KCR" and summary["resolved_target"] == "kcr"
    assert summary["scope"] == "video" and summary["unit"] == "comments"
    assert summary["comments_analyzed"] == 6
    assert summary["target_mentions"] == 3
    assert summary["sentiment"] == {"positive": 1, "neutral": 1, "negative": 1, "not_analyzed": 0}
    assert summary["stance"] == {"support": 1, "oppose": 1, "neutral": 1, "uncertain": 0,
                                 "no_political_stance": 0, "not_analyzed": 0}
    assert sum(summary["sentiment"].values()) == summary["target_mentions"]
    assert sum(summary["stance"].values()) == summary["target_mentions"]
    assert set(summary["definitions"]) == {"comments_analyzed", "target_mentions", "sentiment", "stance"}

    # Services called exactly as expected; everything stored
    assert api.fakes.details_calls == [VIDEO_ID] and api.fakes.comments_calls == [VIDEO_ID]
    assert len(api.fakes.sentiment_calls) == 6
    assert all(target == "KCR" for _, target in api.fakes.stance_calls)
    assert counts(api.Session) == (1, 6, 6)


def test_second_request_reuses_stored_analysis(api):
    first = api.post({"url": URL, "target": "KCR"})["json"]
    second = api.post({"url": URL, "target": "KCR"})
    assert second["status"] == 200
    body = second["json"]
    assert body["new_comments_analyzed"] == 0 and body["existing_comments"] == 6
    assert len(api.fakes.sentiment_calls) == 6 and len(api.fakes.stance_calls) == 6   # no re-analysis
    assert counts(api.Session) == (1, 6, 6)                                            # nothing duplicated
    for key in ("target_relevant_comments", "target_sentiment", "target_stance", "target_summary"):
        assert body[key] == first[key], key
    assert body["video"]["id"] == first["video"]["id"]


def test_other_target_on_the_same_video_gets_its_own_analysis(api):
    api.post({"url": URL, "target": "KCR"})
    body = api.post({"url": URL, "target": "BJP"})["json"]
    assert body["new_comments_analyzed"] == 6 and body["existing_comments"] == 0
    assert body["target_relevant_comments"] == 1
    assert body["target_summary"]["resolved_target"] == "bjp"
    assert body["target_summary"]["target_mentions"] == 1
    assert body["target_summary"]["sentiment"]["negative"] == 1
    assert counts(api.Session) == (1, 6, 12)                   # comments shared, analyses per target


def test_unsupported_target_has_no_summary_but_keeps_legacy_fields(api):
    response = api.post({"url": URL, "target": "Chandrababu Naidu"})
    assert response["status"] == 200, response["json"]
    body = response["json"]
    assert body["target_summary"] is None
    assert body["target_summary_unavailable_reason"].startswith("Unsupported target")
    assert body["target_relevant_comments"] == 0
    assert body["target_stance"]["no_political_stance"] == 6
    assert all(item["target_relevant"] is False for item in body["comments"])


def test_video_without_comments(api):
    api.fakes.comments = []
    body = api.post({"url": URL, "target": "KCR"})["json"]
    assert body["total_comments"] == 0 and body["comments"] == []
    assert body["target_relevant_comments"] == 0 and body["target_irrelevant_comments"] == 0
    assert body["target_summary"]["comments_analyzed"] == 0
    assert body["target_summary"]["target_mentions"] == 0
    assert counts(api.Session) == (1, 0, 0)


# -----------------------------------------
# ERROR PATHS (nothing is fetched or stored)
# -----------------------------------------

@pytest.mark.parametrize("body, status, detail", [
    ({"url": URL, "target": "   "}, 400, "Target leader or party is required"),
    ({"url": URL, "target": "KCR vs Revanth"}, 400,
     "Enter one leader or party, for example KCR, BRS, Revanth Reddy, BJP or Congress"),
    ({"url": "https://example.com/watch?x=1", "target": "KCR"}, 400, "Invalid YouTube URL"),
])
def test_invalid_requests_are_refused_before_calling_youtube(api, body, status, detail):
    response = api.post(body)
    assert response["status"] == status
    assert response["json"] == {"detail": detail}
    assert api.fakes.details_calls == [] and api.fakes.comments_calls == []
    assert counts(api.Session) == (0, 0, 0)


def test_missing_fields_are_rejected_by_validation(api):
    response = api.post({"url": URL})
    assert response["status"] == 422
    assert isinstance(response["json"]["detail"], list)          # FastAPI's list, not text
    assert api.fakes.details_calls == []


def test_unknown_video_answers_404_and_stores_nothing(api):
    api.fakes.video = None
    response = api.post({"url": URL, "target": "KCR"})
    assert response["status"] == 404
    assert response["json"] == {"detail": "Video not found"}
    assert api.fakes.details_calls == [VIDEO_ID]
    assert api.fakes.comments_calls == []
    assert counts(api.Session) == (0, 0, 0)


# -----------------------------------------
# YOUTUBE FAILURES (app/services/youtube_errors.py)
# -----------------------------------------
# The service raises YouTubeServiceError subclasses; the router answers
# with their status, fixed message and Retry-After, and stores nothing.

def youtube_failure_cases():
    from app.services import youtube_errors as e
    return [
        # (error class, HTTP status, detail, Retry-After)
        (e.YouTubeNotConfigured, 503,
         "YouTube analysis is not configured on the server. Please contact the administrator.", None),
        (e.YouTubeAuthFailed, 503,
         "The server's YouTube API key was rejected. Please contact the administrator.", None),
        (e.YouTubeQuotaExceeded, 503,
         "The daily YouTube API quota has been used up. Please try again after it resets "
         "(midnight Pacific Time).", None),
        (e.YouTubeRateLimited, 503,
         "YouTube is limiting requests right now. Please try again in a minute.", "60"),
        (e.YouTubeCommentsDisabled, 422,
         "Comments are disabled for this video, so it cannot be analysed.", None),
        (e.YouTubeCommentsForbidden, 422,
         "YouTube did not allow access to this video's comments. The video may be private or restricted.",
         None),
        (e.YouTubeVideoNotFound, 404, "Video not found", None),
        (e.YouTubeUnavailable, 503,
         "YouTube is temporarily unavailable. Please try again in a few minutes.", "60"),
        (e.YouTubeTimeout, 504, "YouTube did not respond in time. Please try again.", None),
        (e.YouTubeConnectionFailed, 503, "The server could not reach YouTube. Please try again later.", None),
        (e.YouTubeUpstreamError, 502, "YouTube returned an unexpected error. Please try again later.", None),
    ]


FAILURE_CASES = youtube_failure_cases()
FAILURE_IDS = [case[0].__name__ for case in FAILURE_CASES]


def assert_failure_response(response, status, detail, retry_after):
    assert response["status"] == status, response["json"]
    assert response["json"] == {"detail": detail}                  # exactly the fixed text
    assert response["headers"].get("retry-after") == retry_after
    assert response["headers"]["content-type"] == "application/json"


@pytest.mark.parametrize("error_class, status, detail, retry_after", FAILURE_CASES, ids=FAILURE_IDS)
def test_youtube_failure_while_fetching_video_details(api, error_class, status, detail, retry_after):
    api.fakes.details_error = error_class(upstream_status=403, reasons=["someReason"])
    response = api.post({"url": URL, "target": "KCR"})
    assert_failure_response(response, status, detail, retry_after)
    assert api.fakes.details_calls == [VIDEO_ID]
    assert api.fakes.comments_calls == []                          # stopped at the first failure
    assert api.fakes.sentiment_calls == [] and api.fakes.stance_calls == []
    assert counts(api.Session) == (0, 0, 0)


@pytest.mark.parametrize("error_class, status, detail, retry_after", FAILURE_CASES, ids=FAILURE_IDS)
def test_youtube_failure_while_fetching_comments_stores_nothing(api, error_class, status, detail, retry_after):
    api.fakes.comments_error = error_class(upstream_status=403, reasons=["someReason"])
    response = api.post({"url": URL, "target": "KCR"})
    assert_failure_response(response, status, detail, retry_after)
    assert api.fakes.details_calls == [VIDEO_ID] and api.fakes.comments_calls == [VIDEO_ID]
    assert api.fakes.sentiment_calls == [] and api.fakes.stance_calls == []
    # Comments are fetched before the video is saved: not even the video row exists.
    assert counts(api.Session) == (0, 0, 0)


def test_comment_failure_keeps_earlier_stored_analysis_untouched(api):
    from app.services.youtube_errors import YouTubeQuotaExceeded
    first = api.post({"url": URL, "target": "KCR"})
    assert first["status"] == 200
    api.fakes.comments_error = YouTubeQuotaExceeded()
    second = api.post({"url": URL, "target": "BJP"})
    assert second["status"] == 503
    assert counts(api.Session) == (1, 6, 6)                        # nothing added, nothing removed
    api.fakes.comments_error = None
    third = api.post({"url": URL, "target": "KCR"})                # recovers; reuses the stored rows
    assert third["status"] == 200
    assert third["json"]["existing_comments"] == 6
    assert third["json"]["video"]["id"] == first["json"]["video"]["id"]


def test_failure_responses_expose_no_upstream_details(api):
    from app.services.youtube_errors import YouTubeAuthFailed, YouTubeUpstreamError
    secret = "TEST-ONLY-FAKE-YOUTUBE-KEY-0001"         # not a real key
    for error in (YouTubeAuthFailed(upstream_status=400, reasons=["API_KEY_INVALID", secret]),
                  YouTubeUpstreamError(upstream_status=400, reasons=["badRequest"])):
        api.fakes.comments_error = error
        response = api.post({"url": URL, "target": "KCR"})
        raw = response["body"].decode()
        for leaked in (secret, "API_KEY_INVALID", "badRequest", "googleapis", "key=", "400"):
            assert leaked not in raw, leaked
        assert set(response["json"]) == {"detail"}


def test_unexpected_errors_are_not_turned_into_youtube_errors(api):
    # A bug (anything that is not a YouTubeServiceError) is not caught by
    # the router: Starlette answers 500 and the exception propagates.
    api.fakes.comments_error = RuntimeError("programming bug")
    with pytest.raises(RuntimeError, match="programming bug"):
        api.post({"url": URL, "target": "KCR"})
    assert counts(api.Session) == (0, 0, 0)


def test_router_http_error_has_no_exception_context(api):
    from fastapi import HTTPException
    from app.services.youtube_errors import YouTubeQuotaExceeded
    router_module = sys.modules[ROUTER_MODULE]

    def failing(video_id):
        raise YouTubeQuotaExceeded(upstream_status=403, reasons=["quotaExceeded"])

    with pytest.raises(HTTPException) as caught:
        router_module.call_youtube(failing, VIDEO_ID)
    assert caught.value.status_code == 503
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None                        # raised outside the except block


def test_router_passes_successful_results_through_unchanged(api):
    router_module = sys.modules[ROUTER_MODULE]
    sentinel = object()
    assert router_module.call_youtube(lambda video_id: sentinel, VIDEO_ID) is sentinel


def test_stubs_are_removed_after_each_test(api):
    # During the test the router is bound to the stubs ...
    assert sys.modules["app.services.sentiment_service"].analyze_sentiment == api.fakes.analyze_sentiment


def test_no_stub_leaks_into_other_tests():
    # ... and afterwards no stub module or stub-bound router remains.
    for name in ("app.services.youtube_service", "app.services.sentiment_service", ROUTER_MODULE):
        module = sys.modules.get(name)
        assert module is None or getattr(module, "__file__", None), name


# -----------------------------------------
# published_at: THE REAL SERVICE FORMAT
# -----------------------------------------

def load_real_youtube_service(fake_client):
    """Execute the real app/services/youtube_service.py with googleapiclient's
    build() and python-dotenv replaced (no Google client, no .env read).
    Loaded under a private name: sys.modules["app.services.youtube_service"]
    is not touched."""
    import importlib.util
    from pathlib import Path

    discovery = types.ModuleType("googleapiclient.discovery")
    discovery.build = lambda *args, **kwargs: fake_client
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = lambda *args, **kwargs: False
    path = Path(__file__).resolve().parent.parent / "app" / "services" / "youtube_service.py"
    spec = importlib.util.spec_from_file_location("_youtube_service_under_test", path)
    module = importlib.util.module_from_spec(spec)
    saved = {name: sys.modules.get(name) for name in ("googleapiclient.discovery", "dotenv")}
    try:
        sys.modules["googleapiclient.discovery"] = discovery
        sys.modules["dotenv"] = dotenv
        spec.loader.exec_module(module)
    finally:
        for name, original in saved.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    return module


class FakeYouTubeClient:
    """Shape of googleapiclient's youtube v3 resource; returns decoded JSON."""

    def __init__(self, page):
        self.page = page

    def commentThreads(self):
        return self

    def list(self, **params):
        return self

    def execute(self, num_retries=0):
        return self.page


def test_real_service_passes_youtube_published_at_text_through_unchanged(monkeypatch):
    # The real service checks the key before building its (here fake) client.
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key-not-real")
    page = {"items": [{"snippet": {"topLevelComment": {"id": "yt-1", "snippet": {
        "authorDisplayName": "user1", "textDisplay": "KCR did great work for Telangana",
        "likeCount": 3, "publishedAt": PUBLISHED}}}}]}
    service = load_real_youtube_service(FakeYouTubeClient(page))
    comments = service.get_video_comments(VIDEO_ID)
    assert comments == [{"comment_id": "yt-1", "author": "user1",
                         "comment": "KCR did great work for Telangana", "likes": 3,
                         "published_at": PUBLISHED}]
    assert isinstance(comments[0]["published_at"], str)
    # The endpoint fixture produces exactly this shape and value
    assert set(youtube_comments()[0]) == set(comments[0])
    assert all(YOUTUBE_PUBLISHED_FORMAT.match(c["published_at"]) for c in youtube_comments())


def test_sqlite_cannot_store_the_text_form_hence_the_sqlite_conversion():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine, tables=[models.Video.__table__, models.Comment.__table__])
    with sessionmaker(bind=engine)() as db:
        db.add(models.Comment(comment_id="x", comment_text="t", published_at=PUBLISHED))
        with pytest.raises(Exception, match="SQLite DateTime type only accepts Python datetime"):
            db.flush()
    engine.dispose()
    assert sqlite_storable([{"published_at": PUBLISHED}]) == [{"published_at": PUBLISHED_STORED}]


# -----------------------------------------
# published_at END TO END ON POSTGRESQL
# (guarded disposable database only; skipped otherwise)
# -----------------------------------------

from .test_migrations_postgres import LIVE_SCHEMA_POSTGRES  # noqa: E402
from .test_news_postgres import database, pg_schema  # noqa: E402,F401  (guarded fixtures)

PG_URL = os.getenv("MIGRATION_TEST_DATABASE_URL")
PG_CONFIRM = os.getenv("MIGRATION_TEST_CONFIRM")
needs_postgres = pytest.mark.skipif(
    not (PG_URL and PG_CONFIRM),
    reason="needs the disposable PostgreSQL database poliverse_phase1_test "
           "(MIGRATION_TEST_DATABASE_URL + MIGRATION_TEST_CONFIRM)",
)

# Real YouTube values; the last one is just before midnight UTC, so any
# conversion to the session time zone (IST = UTC+05:30) would change the day.
PG_PUBLISHED = {
    "yt-1": "2026-12-10T08:30:00Z",
    "yt-2": "2026-12-31T23:59:59Z",
    "yt-3": "2027-01-01T00:00:00Z",
}


@needs_postgres
@pytest.mark.parametrize("session_time_zone", ["UTC", "Asia/Kolkata"])
def test_real_published_at_text_is_stored_as_utc_wall_clock_on_postgresql(pg_schema, session_time_zone):
    make, name, database, admin = pg_schema
    engine = make(session_time_zone)
    with engine.begin() as connection:
        for statement in LIVE_SCHEMA_POSTGRES:                  # the production YouTube DDL
            connection.execute(text(statement))
        assert connection.execute(text("SHOW TimeZone")).scalar() == session_time_zone
        column_type = connection.execute(text(
            "SELECT data_type FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'comments' AND column_name = 'published_at'")).scalar()
    assert column_type == "timestamp without time zone"

    fakes = Fakes()
    fakes.comments = [{**comment, "published_at": PG_PUBLISHED[comment["comment_id"]]}
                      for comment in fakes.comments if comment["comment_id"] in PG_PUBLISHED]
    with stubbed_router_app(fakes, sessionmaker(bind=engine)) as harness:
        first = harness.post({"url": URL, "target": "KCR"})
        second = harness.post({"url": URL, "target": "KCR"})          # existing comments path

    for response in (first, second):
        assert response["status"] == 200, response["json"]
        echoed = {c["comment_id"]: c["published_at"] for c in response["json"]["comments"]}
        assert echoed == PG_PUBLISHED                                  # returned unchanged
    assert first["json"]["new_comments_analyzed"] == 3
    assert second["json"]["existing_comments"] == 3

    with engine.connect() as connection:
        stored = dict(connection.execute(text(
            "SELECT comment_id, published_at FROM comments ORDER BY comment_id")).all())
    assert stored == {
        "yt-1": datetime(2026, 12, 10, 8, 30, 0),
        "yt-2": datetime(2026, 12, 31, 23, 59, 59),                   # no shift to IST
        "yt-3": datetime(2027, 1, 1, 0, 0, 0),
    }
    assert all(value.tzinfo is None for value in stored.values())
    assert stored["yt-1"] == PUBLISHED_STORED == sqlite_storable([{"published_at": PUBLISHED}])[0]["published_at"]
