"""
Offline tests for YouTube data persistence (Phase 2):

* parse_youtube_timestamp (app/utils/youtube_utils.py): publishedAt as
  a naive UTC datetime, invalid values as None;
* videos.published_at (app/crud.py create_video): stored for new
  videos, fills a NULL on re-analysis, never overwrites;
* chunked commits in POST /youtube/fetch-comments
  (app/routers/youtube_router.py): flush per row, commit every
  COMMIT_CHUNK_SIZE comments; identical responses and rows;
* rollback of the current chunk on failure;
* SAVEPOINT conflict handling for videos and comments (app/crud.py).

In-memory SQLite with working SAVEPOINTs, foreign keys on, and the
application's session settings (autoflush off). The engine has ONE
shared connection (StaticPool), so anything left uncommitted by a
request would be visible to the row counts afterwards: the rollback
tests rely on that. Real concurrency needs PostgreSQL and is not run
here (see the report); races are reproduced by making the existence
check miss a row that another "request" already committed, which makes
the database raise a real IntegrityError.
"""

import contextlib
import json
import sys
from datetime import datetime

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from app import crud, models
from app.utils.youtube_utils import parse_youtube_timestamp

from .test_youtube_fetch_comments import (
    ANALYSIS, PUBLISHED, ROUTER_MODULE, URL, VIDEO_ID, Fakes, app_sessionmaker, counts,
    make_sqlite_engine, sqlite_storable, stubbed_router_app,
)

PUBLISHED_UTC = datetime(2026, 12, 10, 8, 30, 0)


# -----------------------------------------
# HELPERS
# -----------------------------------------

@contextlib.contextmanager
def harness(comments=None, video=None):
    """The real router against stubbed services, with a commit counter."""
    fakes = Fakes()
    if comments is not None:
        fakes.comments = comments
    fakes.comments = sqlite_storable(fakes.comments)
    if video is not None:
        fakes.video = video
    engine = make_sqlite_engine()
    commits = []
    event.listen(engine, "commit", lambda connection: commits.append(1))
    try:
        with stubbed_router_app(fakes, app_sessionmaker(engine)) as h:
            h.engine = engine
            h.commits = commits
            h.router = sys.modules[ROUTER_MODULE]
            yield h
    finally:
        engine.dispose()


def synthetic_comments(ids):
    """Comments with the given IDs; texts cycle through ANALYSIS, so some
    mention KCR and some do not. Repeating an ID repeats the comment."""
    texts = list(ANALYSIS)
    return [{"comment_id": cid, "author": f"user-{cid}", "comment": texts[int(cid.split("-")[1]) % len(texts)],
             "likes": int(cid.split("-")[1]), "published_at": PUBLISHED} for cid in ids]


def ids(n, start=1):
    return [f"c-{i}" for i in range(start, start + n)]


@pytest.fixture
def db():
    engine = make_sqlite_engine()
    Session = app_sessionmaker(engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def other_request_commits(session_factory, *rows):
    """Rows committed by a separate session, as a concurrent request would."""
    with session_factory() as other:
        other.add_all(rows)
        other.commit()


def inserted_by_another_request(db, table, **values):
    """A row that 'another request' stored after this one's existence
    check, written with Core (bypassing the ORM identity map) on this
    session's connection. SQLite here has a single connection, so a
    second writer cannot run while this transaction is open; the unique
    conflict and the savepoint behaviour are the same."""
    db.execute(table.insert().values(**values))


def miss_once(monkeypatch, name):
    """Make crud.<name> return None on its first call only: the existence
    check 'misses' a row committed concurrently by another request."""
    real = getattr(crud, name)
    calls = []

    def patched(*args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else real(*args, **kwargs)

    monkeypatch.setattr(crud, name, patched)
    return calls


# -----------------------------------------
# parse_youtube_timestamp
# -----------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("2026-12-10T08:30:00Z", PUBLISHED_UTC),
    ("2026-12-10T08:30:00.123456Z", datetime(2026, 12, 10, 8, 30, 0, 123456)),
    ("2026-12-10T14:00:00+05:30", PUBLISHED_UTC),
    ("2026-12-10T01:30:00-07:00", PUBLISHED_UTC),
    ("2026-12-31T23:30:00-01:00", datetime(2027, 1, 1, 0, 30, 0)),       # day and year roll over
    ("2027-01-01T03:00:00+05:30", datetime(2026, 12, 31, 21, 30, 0)),    # back over midnight
    ("2024-02-29T12:00:00Z", datetime(2024, 2, 29, 12, 0, 0)),           # leap day
])
def test_parse_valid_timestamps_to_naive_utc(text, expected):
    parsed = parse_youtube_timestamp(text)
    assert parsed == expected
    assert parsed.tzinfo is None


@pytest.mark.parametrize("value", [
    None, "", "   ", 12345, 1.5, b"2026-12-10T08:30:00Z", datetime(2026, 12, 10, 8, 30),
    "2026-12-10T08:30:00",              # no time zone: ambiguous
    "2026-12-10",                       # date only
    "2026-12-10 08:30:00Z",             # space instead of T
    "2026-12-10T08:30:00z",             # lower-case zone letter
    " 2026-12-10T08:30:00Z",            # surrounding spaces
    "2026-02-30T00:00:00Z",             # impossible date
    "2026-12-10T25:00:00Z",             # impossible hour
    "2026-12-10T08:30:00+25:00",        # impossible offset
    "0001-01-01T00:00:00+05:00",        # before year 1 in UTC (overflow)
    "9999-12-31T23:59:59-05:00",        # after year 9999 in UTC (overflow)
    "not a date", "2026-12-10T08:30:00Z extra",
])
def test_parse_missing_or_invalid_values_give_none(value):
    assert parse_youtube_timestamp(value) is None


# -----------------------------------------
# create_video: published_at (D2)
# -----------------------------------------

def test_new_video_stores_published_at(db):
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=PUBLISHED_UTC)
    assert video.published_at == PUBLISHED_UTC
    db.rollback()                                                   # committed: survives a rollback
    assert crud.get_video_by_youtube_id(db, VIDEO_ID).published_at == PUBLISHED_UTC


def test_new_video_without_date_stores_null(db):
    video_id = crud.create_video(db, VIDEO_ID, "Debate", "Channel").id
    db.rollback()                                                   # committed: survives a rollback
    db.expunge_all()                                                # forget the in-memory object
    reloaded = db.get(models.Video, video_id)                       # loaded again from the database
    assert reloaded is not None and reloaded.published_at is None
    assert db.execute(text("SELECT published_at FROM videos WHERE id = :id"),
                      {"id": video_id}).scalar_one() is None        # the stored column is NULL


def test_existing_null_date_is_filled_on_reanalysis(db):
    crud.create_video(db, VIDEO_ID, "Debate", "Channel")
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=PUBLISHED_UTC)
    assert video.published_at == PUBLISHED_UTC
    db.rollback()
    assert crud.get_video_by_youtube_id(db, VIDEO_ID).published_at == PUBLISHED_UTC   # committed


def test_existing_date_is_never_overwritten_or_cleared(db):
    crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=PUBLISHED_UTC)
    later = datetime(2030, 1, 1)
    assert crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=later).published_at == PUBLISHED_UTC
    assert crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=None).published_at == PUBLISHED_UTC
    assert db.query(models.Video).count() == 1


def test_unchanged_existing_video_is_not_committed(db):
    crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=PUBLISHED_UTC)
    commits = []
    event.listen(db.get_bind(), "commit", lambda connection: commits.append(1))
    crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=PUBLISHED_UTC)
    crud.create_video(db, VIDEO_ID, "Other title", "Other channel")
    assert commits == []                                            # as before: no write, no commit


def test_create_functions_still_commit_by_default(db):
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel")
    comment = crud.create_comment(db, video.id, "c-1", "user", "text")
    crud.create_sentiment(db, comment.id, "Positive", 0.9, stance="Support", stance_confidence=0.85,
                          stance_target="KCR")
    db.rollback()                                                   # all three were committed
    assert db.query(models.Video).count() == 1
    assert db.query(models.Comment).count() == 1
    assert db.query(models.Sentiment).count() == 1


def test_commit_false_only_flushes(db):
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel")
    comment = crud.create_comment(db, video.id, "c-1", "user", "text", commit=False)
    assert isinstance(comment.id, int)                              # flushed: ID assigned
    assert crud.get_comment_by_comment_id(db, "c-1") is comment     # visible with autoflush off
    sentiment = crud.create_sentiment(db, comment.id, "Positive", 0.9, stance_target="KCR", commit=False)
    assert isinstance(sentiment.id, int)
    assert crud.get_sentiment_by_comment_and_target(db, comment.id, "KCR") is sentiment
    db.rollback()                                                   # not committed: both gone
    assert db.query(models.Comment).count() == 0
    assert db.query(models.Sentiment).count() == 0
    assert db.query(models.Video).count() == 1


# -----------------------------------------
# SAVEPOINT CONFLICT HANDLING
# -----------------------------------------

def test_video_insert_conflict_reuses_the_concurrently_stored_row(db, monkeypatch):
    other_request_commits(lambda: app_sessionmaker(db.get_bind())(),
                          models.Video(youtube_video_id=VIDEO_ID, title="Debate", channel_name="Channel"))
    calls = miss_once(monkeypatch, "get_video_by_youtube_id")
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel", published_at=PUBLISHED_UTC)
    assert len(calls) == 2                                          # missed, conflicted, re-queried
    assert db.query(models.Video).count() == 1                      # no duplicate
    assert video.published_at == PUBLISHED_UTC                      # its NULL date was filled


def test_comment_conflict_keeps_the_rest_of_the_uncommitted_chunk(db, monkeypatch):
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel")
    first = crud.create_comment(db, video.id, "c-1", "user", "text 1", commit=False)   # pending work
    inserted_by_another_request(db, models.Comment.__table__, video_id=video.id, comment_id="c-2",
                                comment_text="theirs")
    calls = miss_once(monkeypatch, "get_comment_by_comment_id")
    second = crud.create_comment(db, video.id, "c-2", "user", "mine", commit=False)
    assert len(calls) == 2                                          # missed, conflicted, re-queried
    assert second.comment_text == "theirs"                          # the stored row is used
    assert first in db and crud.get_comment_by_comment_id(db, "c-1") is first   # outer work kept
    db.commit()
    assert sorted(c.comment_id for c in db.query(models.Comment)) == ["c-1", "c-2"]


def test_unrelated_integrity_errors_are_not_hidden(db):
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel")
    kept = crud.create_comment(db, video.id, "c-1", "user", "text", commit=False)
    with pytest.raises(IntegrityError):
        crud.create_comment(db, 999999, "c-2", "user", "text", commit=False)   # broken foreign key
    with pytest.raises(IntegrityError):
        crud.create_video(db, "other-video", None, "Channel")                  # NOT NULL title
    # Only the savepoints were rolled back: the earlier pending comment survives.
    db.commit()
    assert [c.comment_id for c in db.query(models.Comment)] == ["c-1"]
    assert kept.id is not None


def test_earlier_pending_error_is_not_mistaken_for_a_conflict(db, monkeypatch):
    video = crud.create_video(db, VIDEO_ID, "Debate", "Channel")
    inserted_by_another_request(db, models.Comment.__table__, video_id=video.id, comment_id="c-2",
                                comment_text="theirs")
    db.add(models.Comment(video_id=999999, comment_id="broken", comment_text="x"))   # pending, invalid
    calls = miss_once(monkeypatch, "get_comment_by_comment_id")
    # c-2 exists, so a re-query WOULD find it; the invalid pending row must
    # still fail as itself, before the savepoint, instead of being swallowed.
    with pytest.raises(IntegrityError) as caught:
        crud.create_comment(db, video.id, "c-2", "user", "mine", commit=False)
    assert "FOREIGN KEY" in str(caught.value.orig)                  # the pending row's own error
    assert len(calls) == 1                                          # never reached the re-query


# -----------------------------------------
# ENDPOINT: published_at, RESPONSE UNCHANGED (D5)
# -----------------------------------------

def stored_video(h):
    with h.Session() as session:
        return session.query(models.Video).one()


def test_endpoint_stores_video_published_at_without_changing_the_response(monkeypatch):
    video = {"video_id": VIDEO_ID, "title": "Assembly debate", "channel_name": "Civic Channel",
             "published_at": PUBLISHED_UTC}
    with harness(video=video) as h:
        body = h.post({"url": URL, "target": "KCR"})["json"]
        assert set(body["video"]) == {"id", "youtube_video_id", "title", "channel_name"}   # unchanged
        assert stored_video(h).published_at == PUBLISHED_UTC


def test_endpoint_fills_null_date_later_and_never_overwrites(monkeypatch):
    with harness() as h:                                            # Fakes.video has no published_at
        h.post({"url": URL, "target": "KCR"})
        assert stored_video(h).published_at is None
        h.fakes.video = {**h.fakes.video, "published_at": PUBLISHED_UTC}
        h.post({"url": URL, "target": "KCR"})
        assert stored_video(h).published_at == PUBLISHED_UTC
        h.fakes.video = {**h.fakes.video, "published_at": datetime(2030, 1, 1)}
        h.post({"url": URL, "target": "BJP"})
        h.fakes.video = {**h.fakes.video, "published_at": None}
        h.post({"url": URL, "target": "KCR"})
        assert stored_video(h).published_at == PUBLISHED_UTC


# -----------------------------------------
# ENDPOINT: CHUNKED COMMITS (D3)
# -----------------------------------------

@pytest.mark.parametrize("n, expected_commits", [
    (0, 2),            # video + final
    (6, 2),            # video + final (one partial chunk)
    (100, 2),          # video + chunk at 100 (final commit: nothing left, no transaction)
    (250, 4),          # video + 100 + 200 + final
])
def test_commit_count_per_chunk(n, expected_commits):
    with harness(comments=synthetic_comments(ids(n))) as h:
        assert h.router.COMMIT_CHUNK_SIZE == 100
        response = h.post({"url": URL, "target": "KCR"})
        assert response["status"] == 200
        assert len(h.commits) == expected_commits                   # was 1 + 2 per new comment
        assert counts(h.Session) == (1, n, n)


def test_repeat_request_commits_without_writing():
    with harness(comments=synthetic_comments(ids(250))) as h:
        h.post({"url": URL, "target": "KCR"})
        before = len(h.commits)
        body = h.post({"url": URL, "target": "KCR"})["json"]
        assert body["existing_comments"] == 250 and body["new_comments_analyzed"] == 0
        assert counts(h.Session) == (1, 250, 250)
        assert len(h.commits) - before == 3                         # 2 chunk boundaries + final; no inserts


SCENARIO_IDS = (ids(120)                      # first chunk boundary crossed
                + ["c-5", "c-5"]              # adjacent duplicates of an earlier comment
                + ids(90, start=121)
                + ["c-130", "c-1"])           # duplicates across a chunk boundary


def run_scenario(chunk_size):
    """Responses and stored rows for: new video, repeat, another target,
    with overlapping comment IDs. Returned as JSON-comparable data."""
    with harness(comments=synthetic_comments(SCENARIO_IDS)) as h:
        h.router.COMMIT_CHUNK_SIZE = chunk_size
        bodies = [h.post({"url": URL, "target": target})["json"] for target in ("KCR", "KCR", "BJP")]
        with h.Session() as session:
            rows = sorted(
                (c.comment_id, c.video_id, c.likes, s.stance_target, s.prediction, s.stance, s.stance_confidence)
                for c, s in session.query(models.Comment, models.Sentiment)
                .join(models.Sentiment, models.Sentiment.comment_id == models.Comment.id))
        return json.dumps(bodies, sort_keys=True, default=str), rows, counts(h.Session)


def test_responses_and_rows_identical_for_any_chunk_size():
    # chunk size 1 commits after every comment, like the original code
    baseline = run_scenario(1)
    for chunk_size in (2, 7, 100, 10_000):
        assert run_scenario(chunk_size) == baseline, chunk_size


def test_overlapping_comment_ids_are_counted_as_before():
    unique = len(set(SCENARIO_IDS))
    with harness(comments=synthetic_comments(SCENARIO_IDS)) as h:
        body = h.post({"url": URL, "target": "KCR"})["json"]
        assert counts(h.Session) == (1, unique, unique)             # no duplicate rows
    assert body["total_comments"] == len(SCENARIO_IDS) == unique + 4
    assert body["new_comments_analyzed"] == unique                  # each comment analysed once
    assert body["existing_comments"] == 4                           # repeats reuse the flushed analysis
    assert len(body["comments"]) == len(SCENARIO_IDS)               # every occurrence still listed


def test_empty_comment_list_still_works():
    with harness(comments=[]) as h:
        body = h.post({"url": URL, "target": "KCR"})["json"]
        assert body["total_comments"] == 0 and body["comments"] == []
        assert counts(h.Session) == (1, 0, 0)


# -----------------------------------------
# ENDPOINT: ROLLBACK OF THE CURRENT CHUNK
# -----------------------------------------

def fail_on_call(h, number):
    real = h.fakes.analyze_sentiment
    calls = []

    def failing(text):
        calls.append(text)
        if len(calls) == number:
            raise RuntimeError("model crashed")
        return real(text)

    h.router.analyze_sentiment = failing


def test_failure_rolls_back_only_the_current_chunk_and_the_next_request_resumes():
    with harness(comments=synthetic_comments(ids(250))) as h:
        fail_on_call(h, 150)                                        # inside the second chunk
        with pytest.raises(RuntimeError, match="model crashed"):
            h.post({"url": URL, "target": "KCR"})
        # One shared connection: uncommitted rows would show up here.
        assert counts(h.Session) == (1, 100, 100)
        h.router.analyze_sentiment = h.fakes.analyze_sentiment
        body = h.post({"url": URL, "target": "KCR"})["json"]
        assert body["existing_comments"] == 100 and body["new_comments_analyzed"] == 150
        assert counts(h.Session) == (1, 250, 250)


def test_failure_in_the_first_chunk_keeps_only_the_video():
    with harness(comments=synthetic_comments(ids(50))) as h:
        fail_on_call(h, 10)
        with pytest.raises(RuntimeError):
            h.post({"url": URL, "target": "KCR"})
        assert counts(h.Session) == (1, 0, 0)                       # video committed first, as before


# -----------------------------------------
# ENDPOINT: CONCURRENT INSERTS (simulated)
# -----------------------------------------

def test_endpoint_video_conflict_is_reused(monkeypatch):
    with harness() as h:
        other_request_commits(h.Session, models.Video(youtube_video_id=VIDEO_ID, title="Assembly debate",
                                                      channel_name="Civic Channel"))
        stored_id = stored_video(h).id
        calls = miss_once(monkeypatch, "get_video_by_youtube_id")
        response = h.post({"url": URL, "target": "KCR"})
        assert response["status"] == 200, response["json"]
        # Exactly two lookups: the initial check (made to miss) and the
        # re-query after the INSERT hit the unique constraint. Without the
        # conflict path there would be only one call.
        assert len(calls) == 2
        assert response["json"]["video"]["id"] == stored_id         # the other request's row is used
        assert counts(h.Session) == (1, 6, 6)                       # no duplicate video


def test_endpoint_comment_conflict_mid_chunk_is_reused(monkeypatch):
    with harness() as h:
        h.post({"url": URL, "target": "BJP"})                       # stores video + 6 comments
        with h.Session() as session:
            session.query(models.Sentiment).delete()                # analyses gone, comments stay
            session.query(models.Comment).filter(models.Comment.comment_id == "yt-3").delete()
            session.commit()
        # Another request stores yt-3 while this one is between its check and its insert.
        other_request_commits(h.Session, models.Comment(video_id=stored_video(h).id, comment_id="yt-3",
                                                        comment_text="Watched K Chandrashekar Rao speech today"))
        calls = []
        real = crud.get_comment_by_comment_id

        def miss_yt3_once(db, comment_id):
            if comment_id == "yt-3" and not calls:
                calls.append(1)
                return None
            return real(db, comment_id)

        monkeypatch.setattr(crud, "get_comment_by_comment_id", miss_yt3_once)
        response = h.post({"url": URL, "target": "KCR"})
        assert response["status"] == 200, response["json"]
        assert calls == [1]                                         # the conflict really happened
        assert response["json"]["new_comments_analyzed"] == 6
        assert counts(h.Session) == (1, 6, 6)                       # no duplicate comment
