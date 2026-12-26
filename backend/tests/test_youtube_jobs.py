"""
Offline tests for background YouTube analysis jobs (Phase 3):

* app/services/youtube_jobs.py: AnalysisLocks, JobManager (queue,
  duplicates, limits, status transitions, progress, errors, eviction,
  shutdown, worker thread), run_with_session;
* the job endpoints in app/routers/youtube_router.py
  (POST /youtube/jobs, GET /youtube/jobs/{id}, GET /youtube/jobs/{id}/result);
* coordination with the synchronous POST /youtube/fetch-comments;
* the shared analysis (app/services/youtube_analysis.py): job results
  equal the synchronous responses.

Deterministic: most tests use JobManager(autostart=False) and run the
queued job in the test thread with run_next(). Tests that need the real
worker thread synchronise with threading.Event and bounded waits (no
fixed sleeps decide an outcome). Same in-memory SQLite as the Phase 2
tests (one shared connection): the database is only read while no
analysis is running.
"""

import contextlib
import json
import logging
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event

from app import models
from app.services import youtube_errors as E
from app.services.youtube_analysis import (
    AnalysisDependencies, AnalysisInterrupted, AnalysisProgress, analysis_key, run_comment_analysis,
)
from app.services.youtube_jobs import (
    ACTIVE, COMPLETED, FAILED, INTERNAL_ERROR, INTERRUPTED, INTERRUPTED_QUEUED,
    INTERRUPTED_RUNNING, MAX_JOBS, QUEUE_FULL_RETRY_AFTER_SECONDS, QUEUE_LIMIT, QUEUED,
    RETENTION, RUNNING, STAGE_WAITING, AnalysisLocks, JobManager, JobsUnavailable,
    QueueFull, run_with_session, youtube_error_body,
)

from .test_news_api import call
from .test_youtube_fetch_comments import (
    ROUTER_MODULE, URL, VIDEO_ID, YOUTUBE_TABLES, Fakes, app_sessionmaker, counts, make_sqlite_engine,
    sqlite_storable, stubbed_router_app,
)
from .test_youtube_persistence import ids, synthetic_comments

WAIT = 10                     # upper bound for every wait on another thread (seconds)

SNAPSHOT_KEYS = {
    "job_id", "status", "stage", "video_id", "target", "video", "total_comments",
    "processed_comments", "saved_comments", "queue_position", "created_at", "started_at",
    "finished_at", "error",
}


def wait_until(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.005)


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **delta):
        self.now += timedelta(**delta)


def manual_manager(**kwargs):
    kwargs.setdefault("autostart", False)
    kwargs.setdefault("stop_poll_seconds", 0.01)
    return JobManager(**kwargs)


def returning(value):
    return lambda progress: value


def submit(manager, key="k", runner=None, video_id=VIDEO_ID, target="KCR"):
    return manager.submit(video_id=video_id, target=target, key=key, runner=runner or returning({"ok": True}))


# =========================================================
# ANALYSIS LOCKS
# =========================================================

def test_lock_is_exclusive_per_key_and_released():
    locks = AnalysisLocks()
    assert locks.acquire("a")
    assert locks.is_busy("a") and not locks.is_busy("b")
    assert locks.acquire("b")                                   # other keys are independent
    locks.release("a")
    assert not locks.is_busy("a")


def test_second_holder_waits_until_release():
    locks = AnalysisLocks()
    locks.acquire("a")
    entered = threading.Event()

    def second():
        with locks.hold("a"):
            entered.set()

    thread = threading.Thread(target=second)
    thread.start()
    assert not entered.wait(0.2)                                # still held by the first
    locks.release("a")
    assert entered.wait(WAIT)
    thread.join(WAIT)
    assert not locks.is_busy("a")


def test_waiting_gives_up_when_stop_is_requested():
    locks = AnalysisLocks()
    locks.acquire("a")
    stop = threading.Event()
    outcome = []
    thread = threading.Thread(target=lambda: outcome.append(locks.acquire("a", should_stop=stop.is_set,
                                                                          poll_seconds=0.01)))
    thread.start()
    stop.set()
    thread.join(WAIT)
    assert outcome == [False]
    assert locks.is_busy("a")                                   # still the first holder's


def test_hold_releases_on_exception():
    locks = AnalysisLocks()
    with pytest.raises(RuntimeError):
        with locks.hold("a"):
            raise RuntimeError("boom")
    assert not locks.is_busy("a")


def test_analysis_key_uses_the_resolved_target():
    assert analysis_key("v", "KCR") == analysis_key("v", "K.C.R") == analysis_key("v", " kcr ")
    assert analysis_key("v", "KCR") != analysis_key("v", "BJP")
    assert analysis_key("v", "KCR") != analysis_key("w", "KCR")
    assert analysis_key("v", "Some Leader") == analysis_key("v", "some leader")    # unsupported: text
    assert analysis_key("v", "Some Leader") != analysis_key("v", "Other Leader")


# =========================================================
# JOB MANAGER: SUBMISSION, DUPLICATES, QUEUE LIMIT
# =========================================================

def test_submit_queues_a_job_with_a_complete_snapshot():
    manager = manual_manager(clock=FakeClock())
    job, created = submit(manager)
    assert created is True
    assert set(job) == SNAPSHOT_KEYS
    assert len(job["job_id"]) == 32 and int(job["job_id"], 16) >= 0           # uuid4 hex
    assert job["status"] == QUEUED and job["queue_position"] == 1
    assert job["processed_comments"] == 0 and job["saved_comments"] == 0
    assert job["total_comments"] is None and job["error"] is None
    assert job["created_at"] == "2026-12-24T10:00:00Z" and job["started_at"] is None


def test_queue_positions_follow_submission_order():
    manager = manual_manager()
    first, _ = submit(manager, key="a")
    second, _ = submit(manager, key="b")
    assert manager.status(second["job_id"])["queue_position"] == 2
    manager.run_next()
    assert manager.status(first["job_id"])["queue_position"] is None
    assert manager.status(second["job_id"])["queue_position"] == 1


def test_duplicate_of_a_queued_job_returns_the_same_job():
    manager = manual_manager()
    job, _ = submit(manager, key="a")
    again, created = submit(manager, key="a")
    assert created is False and again["job_id"] == job["job_id"]


def test_duplicate_of_a_running_job_returns_the_same_job():
    manager = manual_manager()
    seen = {}

    def runner(progress):
        seen["again"] = submit(manager, key="a")
        return {}

    job, _ = submit(manager, key="a", runner=runner)
    manager.run_next()
    again, created = seen["again"]
    assert created is False and again["job_id"] == job["job_id"] and again["status"] == RUNNING


@pytest.mark.parametrize("finish", ["completed", "failed", "interrupted"])
def test_finished_jobs_are_not_duplicates(finish):
    def runner(progress):
        if finish == "failed":
            raise E.YouTubeTimeout()
        if finish == "interrupted":
            raise AnalysisInterrupted()
        return {}

    manager = manual_manager()
    job, _ = submit(manager, key="a", runner=runner)
    manager.run_next()
    assert manager.status(job["job_id"])["status"] == finish
    again, created = submit(manager, key="a")
    assert created is True and again["job_id"] != job["job_id"]


def test_queue_limit_is_ten_and_full_queue_refuses_new_jobs():
    assert QUEUE_LIMIT == 10
    manager = manual_manager()
    jobs = [submit(manager, key=n)[0] for n in range(QUEUE_LIMIT)]
    with pytest.raises(QueueFull):
        submit(manager, key="one-too-many")
    again, created = submit(manager, key=3)                     # a duplicate is still answered
    assert created is False and again["job_id"] == jobs[3]["job_id"]
    manager.run_next()                                          # frees one place
    assert submit(manager, key="now-fits")[1] is True


def test_the_running_job_does_not_count_against_the_queue_limit():
    manager = manual_manager()
    seen = {}

    def runner(progress):
        seen["created"] = [submit(manager, key=n)[1] for n in range(QUEUE_LIMIT)]
        with pytest.raises(QueueFull):
            submit(manager, key="extra")
        return {}

    submit(manager, key="running", runner=runner)
    manager.run_next()
    assert seen["created"] == [True] * QUEUE_LIMIT


# =========================================================
# JOB MANAGER: STATUS TRANSITIONS, PROGRESS, RESULTS
# =========================================================

def test_status_transitions_queued_running_completed():
    clock = FakeClock()
    manager = manual_manager(clock=clock)
    observed = {}

    def runner(progress):
        clock.advance(seconds=5)
        observed["running"] = manager.status(job["job_id"])
        progress.stage("analyzing")
        observed["stage"] = manager.status(job["job_id"])["stage"]
        clock.advance(seconds=5)
        return {"answer": 42}

    job, _ = submit(manager, runner=runner)
    assert manager.result(job["job_id"]) == (QUEUED, None)
    assert manager.run_next() == job["job_id"]
    assert observed["running"]["status"] == RUNNING
    assert observed["running"]["started_at"] == "2026-12-24T10:00:00Z"
    assert observed["stage"] == "analyzing"
    done = manager.status(job["job_id"])
    assert done["status"] == COMPLETED and done["stage"] is None and done["error"] is None
    assert done["finished_at"] == "2026-12-24T10:00:10Z"
    assert manager.result(job["job_id"]) == (COMPLETED, {"answer": 42})
    assert manager.run_next() is None                           # nothing left


def test_progress_is_monotonic_and_saved_never_exceeds_processed():
    manager = manual_manager()
    snapshots = []

    def runner(progress):
        progress.total(300)
        progress.video(VIDEO_ID, "Assembly debate")
        for value in (5, 3, 120, 100):                          # out of order on purpose
            progress.processed(value)
            snapshots.append(manager.status(job["job_id"]))
        progress.saved(100)
        progress.saved(50)
        snapshots.append(manager.status(job["job_id"]))
        progress.saved(200)                                     # saved implies processed
        snapshots.append(manager.status(job["job_id"]))
        return {}

    job, _ = submit(manager, runner=runner)
    manager.run_next()
    assert [s["processed_comments"] for s in snapshots] == [5, 5, 120, 120, 120, 200]
    assert [s["saved_comments"] for s in snapshots] == [0, 0, 0, 0, 100, 200]
    assert all(s["saved_comments"] <= s["processed_comments"] for s in snapshots)
    assert snapshots[0]["total_comments"] == 300
    assert snapshots[0]["video"] == {"youtube_video_id": VIDEO_ID, "title": "Assembly debate"}


def test_result_is_only_given_for_completed_jobs():
    manager = manual_manager()
    job, _ = submit(manager, runner=lambda progress: (_ for _ in ()).throw(E.YouTubeTimeout()))
    manager.run_next()
    assert manager.result(job["job_id"]) == (FAILED, None)
    assert manager.result("unknown") is None and manager.status("unknown") is None


# =========================================================
# JOB MANAGER: SAFE ERRORS
# =========================================================

YOUTUBE_ERRORS = [
    (E.YouTubeNotConfigured(), "youtube_not_configured"),
    (E.YouTubeAuthFailed(upstream_status=400, reasons=["keyInvalid"]), "youtube_auth_failed"),
    (E.YouTubeQuotaExceeded(upstream_status=403, reasons=["quotaExceeded"]), "quota_exceeded"),
    (E.YouTubeRateLimited(upstream_status=429), "rate_limited"),
    (E.YouTubeCommentsDisabled(upstream_status=403), "comments_disabled"),
    (E.YouTubeCommentsForbidden(upstream_status=403), "comments_forbidden"),
    (E.YouTubeVideoNotFound(upstream_status=404), "video_not_found"),
    (E.YouTubeUnavailable(upstream_status=503), "youtube_unavailable"),
    (E.YouTubeTimeout(transport_error="TimeoutError"), "youtube_timeout"),
    (E.YouTubeConnectionFailed(transport_error="OSError"), "youtube_connection_failed"),
    (E.YouTubeUpstreamError(upstream_status=500), "youtube_error"),
    (E.YouTubeServiceError(upstream_status=500), "youtube_error"),
]


def test_every_youtube_error_class_has_its_own_entry():
    # A new subclass must be added to YOUTUBE_ERROR_CODES explicitly,
    # rather than silently falling back to the base class's code.
    import inspect
    from app.services.youtube_jobs import YOUTUBE_ERROR_CODES
    classes = {cls for _, cls in inspect.getmembers(E, inspect.isclass)
               if issubclass(cls, E.YouTubeServiceError) and cls.__module__ == E.__name__}
    listed = [cls for cls, _ in YOUTUBE_ERROR_CODES]
    assert set(listed) == classes
    assert listed[-1] is E.YouTubeServiceError                 # the fallback comes last
    for position, cls in enumerate(listed):                    # no entry hidden by an earlier one
        assert not any(issubclass(cls, earlier) for earlier in listed[:position])


@pytest.mark.parametrize("error, code", YOUTUBE_ERRORS, ids=[c for _, c in YOUTUBE_ERRORS])
def test_youtube_failures_give_their_fixed_public_message(error, code):
    def runner(progress):
        raise error

    manager = manual_manager()
    job, _ = submit(manager, runner=runner)
    manager.run_next()
    status = manager.status(job["job_id"])
    assert status["status"] == FAILED
    assert status["error"] == {"code": code, "message": type(error).public_message}
    assert youtube_error_body(error) == status["error"]


def test_unexpected_errors_expose_no_exception_text(caplog):
    secret = "key=TEST-ONLY-SECRET-VALUE password=hunter2 /internal/path.py"

    def runner(progress):
        raise RuntimeError(secret)

    manager = manual_manager()
    job, _ = submit(manager, runner=runner)
    with caplog.at_level(logging.ERROR, logger="poliverse.youtube_jobs"):
        manager.run_next()
    status = manager.status(job["job_id"])
    assert status["status"] == FAILED and status["error"] == INTERNAL_ERROR
    dumped = json.dumps(status)
    for fragment in ("TEST-ONLY-SECRET", "hunter2", "internal/path", "RuntimeError", "Traceback"):
        assert fragment not in dumped
    # The server log names the failure (the traceback stays server-side).
    assert any(f"job {job['job_id']} failed with RuntimeError" in r.getMessage() for r in caplog.records)


def test_interrupted_analysis_is_reported_as_interrupted():
    def runner(progress):
        raise AnalysisInterrupted()

    manager = manual_manager()
    job, _ = submit(manager, runner=runner)
    manager.run_next()
    assert manager.status(job["job_id"])["error"] == INTERRUPTED_RUNNING
    assert manager.status(job["job_id"])["status"] == INTERRUPTED


def test_a_failed_job_does_not_stop_later_jobs():
    manager = manual_manager()
    failing, _ = submit(manager, key="a", runner=lambda p: 1 / 0)
    later, _ = submit(manager, key="b")
    manager.run_next()
    manager.run_next()
    assert manager.status(failing["job_id"])["status"] == FAILED
    assert manager.status(later["job_id"])["status"] == COMPLETED


# =========================================================
# JOB MANAGER: RETENTION AND EVICTION
# =========================================================

def test_retention_defaults():
    assert MAX_JOBS == 50 and RETENTION == timedelta(minutes=30)


def test_finished_jobs_expire_thirty_minutes_after_finishing():
    clock = FakeClock()
    manager = manual_manager(clock=clock)
    job, _ = submit(manager)
    clock.advance(minutes=10)                                   # queued time does not count
    manager.run_next()
    clock.advance(minutes=29, seconds=59)
    assert manager.status(job["job_id"]) is not None
    clock.advance(seconds=1)
    assert manager.status(job["job_id"]) is None
    assert manager.result(job["job_id"]) is None


def test_queued_and_running_jobs_never_expire():
    clock = FakeClock()
    manager = manual_manager(clock=clock)
    seen = {}

    def runner(progress):
        clock.advance(hours=5)
        seen["running"] = manager.status(job["job_id"])
        seen["queued"] = manager.status(queued["job_id"])
        return {}

    job, _ = submit(manager, key="a", runner=runner)
    queued, _ = submit(manager, key="b")
    manager.run_next()
    assert seen["running"]["status"] == RUNNING
    assert seen["queued"]["status"] == QUEUED


def test_oldest_finished_jobs_are_evicted_first_when_full():
    clock = FakeClock()
    manager = manual_manager(clock=clock, max_jobs=4)
    finished = []
    for n in range(3):
        finished.append(submit(manager, key=f"done-{n}")[0]["job_id"])
        manager.run_next()
        clock.advance(minutes=1)
    queued, _ = submit(manager, key="queued")                   # 4 jobs: at the limit
    newest, _ = submit(manager, key="new")                      # needs room: oldest finished goes
    assert manager.status(finished[0]) is None
    assert manager.status(finished[1]) is not None and manager.status(finished[2]) is not None
    assert manager.status(queued["job_id"])["status"] == QUEUED
    assert manager.status(newest["job_id"])["status"] == QUEUED


def test_active_jobs_are_never_evicted_to_make_room():
    manager = manual_manager(max_jobs=3)
    seen = {}

    def runner(progress):
        submit(manager, key="q1")
        submit(manager, key="q2")
        with pytest.raises(QueueFull):                          # 1 running + 2 queued = full
            submit(manager, key="q3")
        seen["running"] = manager.status(job["job_id"])["status"]
        return {}

    job, _ = submit(manager, key="running", runner=runner)
    manager.run_next()
    assert seen["running"] == RUNNING


# =========================================================
# JOB MANAGER: SHUTDOWN AND THE WORKER THREAD
# =========================================================

def test_shutdown_marks_queued_jobs_interrupted_and_refuses_new_ones():
    clock = FakeClock()
    manager = manual_manager(clock=clock)
    first, _ = submit(manager, key="a")
    second, _ = submit(manager, key="b")
    assert manager.shutdown() is True
    for job in (first, second):
        status = manager.status(job["job_id"])
        assert status["status"] == INTERRUPTED and status["error"] == INTERRUPTED_QUEUED
        assert status["finished_at"] == "2026-12-24T10:00:00Z" and status["queue_position"] is None
    with pytest.raises(JobsUnavailable):
        submit(manager, key="c")
    with pytest.raises(JobsUnavailable):
        manager.start()
    assert manager.run_next() is None


def test_worker_thread_runs_jobs_in_order_and_stops_on_shutdown():
    manager = JobManager(stop_poll_seconds=0.01)                # autostart: real worker thread
    order = []
    jobs = [submit(manager, key=n, runner=lambda p, n=n: order.append(n) or {"n": n})[0] for n in range(3)]
    wait_until(lambda: all(manager.status(j["job_id"])["status"] == COMPLETED for j in jobs))
    assert order == [0, 1, 2]
    worker = manager._thread
    assert worker.name == "youtube-analysis-worker" and worker.daemon
    assert manager.shutdown(wait_seconds=WAIT) is True
    assert not worker.is_alive()


def test_start_is_idempotent():
    manager = JobManager(stop_poll_seconds=0.01)
    manager.start()
    worker = manager._thread
    manager.start()
    assert manager._thread is worker
    manager.shutdown(wait_seconds=WAIT)


def test_shutdown_stops_a_job_waiting_for_its_analysis_lock():
    manager = JobManager(stop_poll_seconds=0.01)
    manager.locks.acquire("busy")                               # e.g. a synchronous request
    job, _ = submit(manager, key="busy")
    wait_until(lambda: manager.status(job["job_id"])["stage"] == STAGE_WAITING)
    assert manager.shutdown(wait_seconds=WAIT) is True
    assert manager.status(job["job_id"])["status"] == INTERRUPTED
    assert manager.locks.is_busy("busy")                        # the other holder keeps it


# =========================================================
# run_with_session
# =========================================================

class TrackedSessions:
    """Session factory that records every session and its fate."""

    def __init__(self, Session):
        self.Session = Session
        self.opened = []
        self.closed = []
        self.rolled_back = []

    def __call__(self):
        session = self.Session()
        self.opened.append(session)
        close, rollback = session.close, session.rollback
        session.close = lambda: (self.closed.append(session), close())[1]
        session.rollback = lambda: (self.rolled_back.append(session), rollback())[1]
        return session

    def all_closed(self):
        return len(self.opened) == len(self.closed) and set(map(id, self.opened)) == set(map(id, self.closed))


class FakeSession:
    def __init__(self, rollback_error=None):
        self.events = []
        self.rollback_error = rollback_error

    def rollback(self):
        self.events.append("rollback")
        if self.rollback_error:
            raise self.rollback_error

    def close(self):
        self.events.append("close")


def test_run_with_session_closes_after_success():
    session = FakeSession()
    assert run_with_session(lambda: session, lambda db: ("done", db is session)) == ("done", True)
    assert session.events == ["close"]


@pytest.mark.parametrize("error", [RuntimeError("x"), AnalysisInterrupted(), E.YouTubeTimeout()])
def test_run_with_session_rolls_back_and_closes_on_any_error(error):
    session = FakeSession()

    def work(db):
        raise error

    with pytest.raises(type(error)):
        run_with_session(lambda: session, work)
    assert session.events == ["rollback", "close"]


def test_a_failing_rollback_does_not_hide_the_original_error(caplog):
    session = FakeSession(rollback_error=ConnectionError("connection lost"))
    with pytest.raises(ValueError, match="original"):
        run_with_session(lambda: session, lambda db: (_ for _ in ()).throw(ValueError("original")))
    assert session.events == ["rollback", "close"]


# =========================================================
# ENDPOINTS
# =========================================================

def make_file_engine(path):
    """File SQLite: every session gets its OWN connection, as on
    PostgreSQL (the in-memory engine shares one). Same SAVEPOINT recipe
    and foreign keys as make_sqlite_engine."""
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": WAIT})

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys = ON")

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    models.Base.metadata.create_all(engine, tables=YOUTUBE_TABLES)
    return engine


@contextlib.contextmanager
def job_harness(comments=None, manager=None, db_path=None):
    """The real router (stubbed services, SQLite) with its own job
    manager and a tracked session factory for jobs. Like
    test_youtube_persistence.harness, optionally on a file database."""
    fakes = Fakes()
    if comments is not None:
        fakes.comments = comments
    fakes.comments = sqlite_storable(fakes.comments)
    engine = make_file_engine(db_path) if db_path else make_sqlite_engine()
    commits = []
    event.listen(engine, "commit", lambda connection: commits.append(1))
    try:
        with stubbed_router_app(fakes, app_sessionmaker(engine)) as h:
            h.engine = engine
            h.commits = commits
            h.router = sys.modules[ROUTER_MODULE]
            h.manager = manager or manual_manager()
            h.sessions = TrackedSessions(h.Session)
            h.app.dependency_overrides[h.router.get_job_manager] = lambda: h.manager
            h.app.dependency_overrides[h.router.get_job_session_factory] = lambda: h.sessions
            h.submit = lambda body: call(h.app, "POST", "/youtube/jobs", body=body)
            h.status = lambda job_id: call(h.app, "GET", f"/youtube/jobs/{job_id}")
            h.result = lambda job_id: call(h.app, "GET", f"/youtube/jobs/{job_id}/result")
            try:
                yield h
            finally:
                h.manager.shutdown(wait_seconds=WAIT)
    finally:
        engine.dispose()


def video_url(n):
    return f"https://www.youtube.com/watch?v=v{n:010d}"


def test_submission_returns_202_quickly_without_youtube_or_database():
    with job_harness() as h:
        response = h.submit({"url": URL, "target": "KCR"})
        assert response["status"] == 202
        body = response["json"]
        assert set(body) == SNAPSHOT_KEYS | {"duplicate"}
        assert body["status"] == QUEUED and body["duplicate"] is False and body["queue_position"] == 1
        assert body["video_id"] == VIDEO_ID and body["target"] == "KCR"
        assert response["headers"]["location"] == f"/youtube/jobs/{body['job_id']}"
        assert h.fakes.details_calls == [] and h.fakes.comments_calls == []      # all in the worker
        assert h.sessions.opened == []                                           # no job session yet
        assert counts(h.Session) == (0, 0, 0)


@pytest.mark.parametrize("body, detail", [
    ({"url": URL, "target": "   "}, "Target leader or party is required"),
    ({"url": URL, "target": "KCR vs Revanth"}, "Enter one leader or party, for example "
                                                "KCR, BRS, Revanth Reddy, BJP or Congress"),
    ({"url": "https://example.com/not-youtube", "target": "KCR"}, "Invalid YouTube URL"),
])
def test_invalid_submissions_are_rejected_like_the_synchronous_endpoint(body, detail):
    with job_harness() as h:
        job_response = h.submit(body)
        sync_response = h.post(body)
        assert job_response["status"] == sync_response["status"] == 400
        assert job_response["json"] == sync_response["json"] == {"detail": detail}
        assert h.manager.run_next() is None                                      # no job created


def test_job_runs_and_its_result_equals_the_synchronous_response():
    with job_harness() as h:
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        assert h.result(job_id)["status"] == 409
        h.manager.run_next()
        status = h.status(job_id)["json"]
        assert status["status"] == COMPLETED and status["error"] is None
        assert (status["total_comments"], status["processed_comments"], status["saved_comments"]) == (6, 6, 6)
        assert status["video"] == {"youtube_video_id": VIDEO_ID, "title": "Assembly debate"}
        job_result = h.result(job_id)
        assert job_result["status"] == 200
        job_body = job_result["json"]
    with job_harness() as h:
        sync_body = h.post({"url": URL, "target": "KCR"})["json"]
    assert job_body == sync_body                                # same shared analysis, same response


def test_job_and_synchronous_requests_reuse_each_others_analyses():
    with job_harness(comments=synthetic_comments(ids(250))) as h:
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        first = h.result(job_id)["json"]
        again = h.post({"url": URL, "target": "KCR"})["json"]
        assert first["new_comments_analyzed"] == 250 and again["existing_comments"] == 250
        assert first["comments"] == again["comments"]
        assert counts(h.Session) == (1, 250, 250)


def test_unknown_jobs_give_404_and_unfinished_results_409():
    with job_harness() as h:
        for response in (h.status("0" * 32), h.result("0" * 32), h.status("not-a-job")):
            assert response["status"] == 404
            assert response["json"] == {"detail": "Job not found. It may have expired or the server restarted."}
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        unfinished = h.result(job_id)
        assert unfinished["status"] == 409
        assert unfinished["json"] == {"detail": "The analysis is not completed.", "status": QUEUED}


def test_duplicate_submissions_return_the_active_job():
    with job_harness() as h:
        first = h.submit({"url": URL, "target": "KCR"})["json"]
        same = h.submit({"url": URL, "target": "KCR"})
        alias = h.submit({"url": URL, "target": "K.C.R"})                         # same resolved target
        other_target = h.submit({"url": URL, "target": "BJP"})
        assert same["status"] == alias["status"] == 200
        assert same["json"]["duplicate"] is True and same["json"]["job_id"] == first["job_id"]
        assert alias["json"]["job_id"] == first["job_id"] and alias["json"]["target"] == "KCR"
        assert other_target["status"] == 202 and other_target["json"]["job_id"] != first["job_id"]
        h.manager.run_next()
        h.manager.run_next()
        assert h.manager.run_next() is None                                      # exactly two jobs ran
        assert counts(h.Session) == (1, 6, 12)


def test_full_queue_answers_429_with_retry_after():
    with job_harness() as h:
        for n in range(QUEUE_LIMIT):
            assert h.submit({"url": video_url(n), "target": "KCR"})["status"] == 202
        refused = h.submit({"url": video_url(99), "target": "KCR"})
        assert refused["status"] == 429
        assert refused["headers"]["retry-after"] == str(QUEUE_FULL_RETRY_AFTER_SECONDS) == "30"
        assert refused["json"] == {"detail": "Too many analyses are waiting. Please try again in a minute."}
        assert h.submit({"url": video_url(3), "target": "KCR"})["status"] == 200   # duplicate still answered


def test_submission_after_shutdown_answers_503():
    with job_harness() as h:
        h.manager.shutdown()
        response = h.submit({"url": URL, "target": "KCR"})
        assert response["status"] == 503
        assert response["json"] == {"detail": "The server is shutting down. Please try again shortly."}


def test_youtube_failure_in_a_job_is_reported_safely_and_stores_nothing():
    with job_harness() as h:
        h.fakes.comments_error = E.YouTubeCommentsDisabled(upstream_status=403, reasons=["commentsDisabled"])
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        status = h.status(job_id)["json"]
        assert status["status"] == FAILED
        assert status["error"] == {"code": "comments_disabled",
                                   "message": E.YouTubeCommentsDisabled.public_message}
        assert h.result(job_id)["json"] == {"detail": "The analysis is not completed.", "status": FAILED}
        assert counts(h.Session) == (0, 0, 0)
        assert h.sessions.all_closed() and len(h.sessions.opened) == 1


def test_video_not_returned_by_youtube_fails_the_job_like_the_404():
    with job_harness() as h:
        h.fakes.video = None
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        assert h.status(job_id)["json"]["error"] == {"code": "video_not_found", "message": "Video not found"}
        assert h.post({"url": URL, "target": "KCR"})["json"] == {"detail": "Video not found"}


def test_progress_tracks_comments_and_saved_counts_only_committed_chunks():
    with job_harness(comments=synthetic_comments(ids(250))) as h:
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        snapshots = []
        real = h.fakes.analyze_sentiment

        def observing(text):
            # Called for comment n before it is processed: n - 1 are done.
            snapshots.append((h.manager.status(job_id), len(h.commits)))
            return real(text)

        h.router.analyze_sentiment = observing
        h.manager.run_next()
        assert len(snapshots) == 250
        video_commits = snapshots[0][1]                         # the video is committed first
        for n, (status, commits) in enumerate(snapshots, start=1):
            assert status["status"] == RUNNING and status["stage"] == "analyzing"
            assert status["total_comments"] == 250
            assert status["processed_comments"] == n - 1
            assert status["saved_comments"] == 100 * (commits - video_commits)      # = committed chunks
            assert status["saved_comments"] == 100 * ((n - 1) // 100)
        final = h.status(job_id)["json"]
        assert (final["processed_comments"], final["saved_comments"]) == (250, 250)


def test_failed_job_reports_saved_comments_matching_committed_rows():
    with job_harness(comments=synthetic_comments(ids(250))) as h:
        calls = []
        real = h.fakes.analyze_sentiment

        def failing(text):
            calls.append(1)
            if len(calls) == 150:
                raise RuntimeError("model crashed: token=TEST-ONLY-SECRET")
            return real(text)

        h.router.analyze_sentiment = failing
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        status = h.status(job_id)["json"]
        assert status["status"] == FAILED and status["error"] == INTERNAL_ERROR
        assert "TEST-ONLY-SECRET" not in json.dumps(status) and "crashed" not in json.dumps(status)
        assert (status["processed_comments"], status["saved_comments"]) == (149, 100)
        assert counts(h.Session) == (1, 100, 100)               # = saved_comments: chunk 2 rolled back
        assert h.sessions.all_closed() and len(h.sessions.rolled_back) == 1


def test_every_job_uses_its_own_session_and_closes_it():
    with job_harness() as h:
        request_sessions = []
        original = h.app.dependency_overrides[h.router.get_db]

        def tracked_request_db():
            for session in original():
                request_sessions.append(session)
                yield session

        h.app.dependency_overrides[h.router.get_db] = tracked_request_db
        for target in ("KCR", "BJP"):
            h.submit({"url": URL, "target": target})
        h.manager.run_next()
        h.manager.run_next()
        assert len(h.sessions.opened) == 2 and h.sessions.all_closed()
        assert len({id(s) for s in h.sessions.opened}) == 2     # a new session per job
        assert request_sessions == []                            # submission needs no request session


def test_restart_loses_jobs_but_resubmission_reuses_committed_analyses():
    with job_harness(comments=synthetic_comments(ids(250))) as h:
        calls = []
        real = h.fakes.analyze_sentiment

        def failing(text):
            calls.append(1)
            if len(calls) == 150:
                raise RuntimeError("model crashed")
            return real(text)

        h.router.analyze_sentiment = failing
        old_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        # "Restart": a new, empty manager.
        h.manager = manual_manager()
        h.router.analyze_sentiment = real
        assert h.status(old_id)["status"] == 404
        new_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        body = h.result(new_id)["json"]
        assert body["existing_comments"] == 100 and body["new_comments_analyzed"] == 150
        assert counts(h.Session) == (1, 250, 250)


# =========================================================
# ENDPOINTS WITH THE REAL WORKER THREAD
# =========================================================

class Gate:
    """Blocks the n-th sentiment call until released."""

    def __init__(self, h, at_call):
        self.reached = threading.Event()
        self.release = threading.Event()
        self.calls = 0
        real = h.fakes.analyze_sentiment

        def gated(text):
            self.calls += 1
            if self.calls == at_call:
                self.reached.set()
                assert self.release.wait(WAIT), "gate never released"
            return real(text)

        h.router.analyze_sentiment = gated


def in_thread(function):
    outcome = {}
    thread = threading.Thread(target=lambda: outcome.setdefault("value", function()))
    thread.start()
    return thread, outcome


def test_shutdown_stops_the_running_job_at_a_comment_boundary():
    manager = JobManager(stop_poll_seconds=0.01)
    with job_harness(comments=synthetic_comments(ids(250)), manager=manager) as h:
        gate = Gate(h, at_call=150)
        running = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        queued = h.submit({"url": URL, "target": "BJP"})["json"]["job_id"]
        assert gate.reached.wait(WAIT)                          # job 1 is inside comment 150
        stopper, stopped = in_thread(lambda: manager.shutdown(wait_seconds=WAIT))
        wait_until(lambda: manager.stopping)
        assert h.status(queued)["json"]["status"] == INTERRUPTED
        gate.release.set()                                      # comment 150 finishes, then it stops
        stopper.join(WAIT)
        assert stopped["value"] is True
        status = h.status(running)["json"]
        assert status["status"] == INTERRUPTED and status["error"] == INTERRUPTED_RUNNING
        assert (status["processed_comments"], status["saved_comments"]) == (150, 100)
        assert gate.calls == 150                                # comment 151 was never started
        assert h.status(queued)["json"]["error"] == INTERRUPTED_QUEUED
        assert h.sessions.all_closed() and len(h.sessions.opened) == 1
        assert len(h.sessions.rolled_back) == 1
        assert counts(h.Session) == (1, 100, 100)               # uncommitted chunk 2 rolled back
        assert not manager.locks.is_busy(analysis_key(VIDEO_ID, "KCR"))


def test_synchronous_request_waits_for_a_running_job_on_the_same_video_and_target():
    manager = JobManager(stop_poll_seconds=0.01)
    with job_harness(manager=manager) as h:
        gate = Gate(h, at_call=3)
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        assert gate.reached.wait(WAIT)                          # the job holds the analysis lock
        details_before = len(h.fakes.details_calls)
        sync_thread, sync = in_thread(lambda: h.post({"url": URL, "target": "K.C.R"}))
        sync_thread.join(0.3)
        assert sync_thread.is_alive()                           # waiting, not analysing:
        assert len(h.fakes.details_calls) == details_before     # it has not even called YouTube
        gate.release.set()
        sync_thread.join(WAIT)
        wait_until(lambda: h.status(job_id)["json"]["status"] == COMPLETED)
        body = sync["value"]["json"]
        assert sync["value"]["status"] == 200
        assert body["target"] == "K.C.R" and body["total_comments"] == 6


def test_synchronous_request_for_the_same_target_reuses_the_jobs_analyses():
    manager = JobManager(stop_poll_seconds=0.01)
    with job_harness(manager=manager) as h:
        gate = Gate(h, at_call=3)
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        assert gate.reached.wait(WAIT)
        sync_thread, sync = in_thread(lambda: h.post({"url": URL, "target": "KCR"}))
        sync_thread.join(0.3)
        assert sync_thread.is_alive()
        gate.release.set()
        sync_thread.join(WAIT)
        wait_until(lambda: h.status(job_id)["json"]["status"] == COMPLETED)
        body = sync["value"]["json"]
        assert body["existing_comments"] == 6 and body["new_comments_analyzed"] == 0
        assert counts(h.Session) == (1, 6, 6)                   # no duplicate analyses


def test_job_waits_for_a_running_synchronous_request_on_the_same_video_and_target(tmp_path):
    # File database: the request's session (closed by get_db just after
    # the lock is released) and the job's session use separate
    # connections, as on PostgreSQL.
    manager = JobManager(stop_poll_seconds=0.01)
    with job_harness(manager=manager, db_path=tmp_path / "jobs.db") as h:
        gate = Gate(h, at_call=3)
        sync_thread, sync = in_thread(lambda: h.post({"url": URL, "target": "KCR"}))
        assert gate.reached.wait(WAIT)                          # the request holds the lock
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        wait_until(lambda: h.status(job_id)["json"]["stage"] == STAGE_WAITING)
        assert h.status(job_id)["json"]["status"] == RUNNING
        gate.release.set()
        sync_thread.join(WAIT)
        wait_until(lambda: h.status(job_id)["json"]["status"] == COMPLETED)
        assert sync["value"]["json"]["new_comments_analyzed"] == 6
        result = h.result(job_id)["json"]
        assert result["existing_comments"] == 6 and result["new_comments_analyzed"] == 0
        assert counts(h.Session) == (1, 6, 6)


def test_different_targets_do_not_wait_for_each_other():
    manager = JobManager(stop_poll_seconds=0.01)
    with job_harness(manager=manager) as h:
        gate = Gate(h, at_call=3)
        h.submit({"url": URL, "target": "KCR"})
        assert gate.reached.wait(WAIT)
        assert manager.locks.is_busy(analysis_key(VIDEO_ID, "KCR"))
        assert not manager.locks.is_busy(analysis_key(VIDEO_ID, "BJP"))
        gate.release.set()


def test_worker_processes_submitted_jobs_end_to_end():
    manager = JobManager(stop_poll_seconds=0.01)
    with job_harness(manager=manager) as h:
        job_ids = [h.submit({"url": URL, "target": t})["json"]["job_id"] for t in ("KCR", "BJP")]
        wait_until(lambda: all(h.status(j)["json"]["status"] in (COMPLETED, FAILED) for j in job_ids))
        assert [h.status(j)["json"]["status"] for j in job_ids] == [COMPLETED, COMPLETED]
        assert [h.result(j)["json"]["target"] for j in job_ids] == ["KCR", "BJP"]
        assert h.sessions.all_closed() and len(h.sessions.opened) == 2


# =========================================================
# AUDIT REGRESSIONS: STOP BETWEEN THE YOUTUBE CALLS
# =========================================================

class StopAfter(AnalysisProgress):
    def __init__(self):
        self.stop = False

    def should_stop(self):
        return self.stop


def test_stop_requested_during_the_details_request_skips_the_comments_download():
    progress = StopAfter()
    comments_calls = []

    def details(video_id):
        progress.stop = True                                    # shutdown while details load
        return {"video_id": video_id, "title": "Assembly debate", "channel_name": "Civic Channel"}

    deps = AnalysisDependencies(
        get_video_details=details,
        get_video_comments=lambda video_id: comments_calls.append(video_id) or [],
        analyze_sentiment=lambda text: pytest.fail("no analysis expected"),
        analyze_stance=lambda text, target=None: pytest.fail("no analysis expected"),
        commit_chunk_size=100,
    )
    with pytest.raises(AnalysisInterrupted):
        run_comment_analysis(None, VIDEO_ID, "KCR", deps, progress)      # no database used
    assert comments_calls == []


def test_shutdown_during_the_details_request_interrupts_the_job_before_the_comments_download():
    with job_harness() as h:
        real = h.fakes.get_video_details

        def details_then_shutdown(video_id):
            video = real(video_id)
            assert h.manager.shutdown(wait_seconds=WAIT) is True        # requested meanwhile
            return video

        h.router.get_video_details = details_then_shutdown
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        status = h.status(job_id)["json"]
        assert status["status"] == INTERRUPTED and status["error"] == INTERRUPTED_RUNNING
        assert h.fakes.details_calls == [VIDEO_ID]
        assert h.fakes.comments_calls == []                    # the download never started
        assert counts(h.Session) == (0, 0, 0)
        assert h.sessions.all_closed() and len(h.sessions.rolled_back) == 1
        assert not h.manager.locks.is_busy(analysis_key(VIDEO_ID, "KCR"))


def test_the_synchronous_endpoint_is_never_stopped_between_the_youtube_calls():
    with job_harness() as h:
        h.manager.shutdown()                                    # jobs stopped; requests unaffected
        response = h.post({"url": URL, "target": "KCR"})
        assert response["status"] == 200
        assert h.fakes.comments_calls == [VIDEO_ID]


# =========================================================
# AUDIT REGRESSIONS: BaseException IN A JOB
# =========================================================

class LibraryAbort(BaseException):
    """A BaseException that is not an Exception (as some libraries raise)."""


SECRET = "key=TEST-ONLY-SECRET-VALUE"


def test_base_exception_gives_a_final_state_and_releases_lock_and_session(caplog):
    manager = manual_manager()
    session = FakeSession()

    def runner(progress):
        return run_with_session(lambda: session, lambda db: (_ for _ in ()).throw(LibraryAbort(SECRET)))

    job, _ = submit(manager, key="k", runner=runner)
    later, _ = submit(manager, key="later")
    with caplog.at_level(logging.ERROR, logger="poliverse.youtube_jobs"):
        assert manager.run_next() == job["job_id"]             # not raised: the worker carries on
    status = manager.status(job["job_id"])
    assert status["status"] == FAILED and status["error"] == INTERNAL_ERROR
    assert status["stage"] is None and status["finished_at"] is not None
    assert SECRET not in json.dumps(status) and "LibraryAbort" not in json.dumps(status)
    assert session.events == ["rollback", "close"]
    assert not manager.locks.is_busy("k")
    assert any(f"job {job['job_id']} was stopped by LibraryAbort" in r.getMessage() for r in caplog.records)
    manager.run_next()
    assert manager.status(later["job_id"])["status"] == COMPLETED


def test_base_exception_mid_analysis_keeps_only_committed_chunks():
    with job_harness(comments=synthetic_comments(ids(250))) as h:
        calls = []
        real = h.fakes.analyze_sentiment

        def aborting(text):
            calls.append(1)
            if len(calls) == 150:
                raise LibraryAbort(SECRET)
            return real(text)

        h.router.analyze_sentiment = aborting
        job_id = h.submit({"url": URL, "target": "KCR"})["json"]["job_id"]
        h.manager.run_next()
        status = h.status(job_id)["json"]
        assert status["status"] == FAILED and status["error"] == INTERNAL_ERROR
        assert SECRET not in json.dumps(status)
        assert (status["processed_comments"], status["saved_comments"]) == (149, 100)
        assert counts(h.Session) == (1, 100, 100)
        assert h.sessions.all_closed() and len(h.sessions.rolled_back) == 1
        assert not h.manager.locks.is_busy(analysis_key(VIDEO_ID, "KCR"))
        assert h.result(job_id)["status"] == 409


@pytest.mark.parametrize("stop", [SystemExit(3), KeyboardInterrupt()], ids=["SystemExit", "KeyboardInterrupt"])
def test_thread_stop_requests_are_recorded_first_then_raised(stop):
    manager = manual_manager()

    def runner(progress):
        raise stop

    job, _ = submit(manager, key="k", runner=runner)
    with pytest.raises(type(stop)):
        manager.run_next()
    status = manager.status(job["job_id"])
    assert status["status"] == FAILED and status["error"] == INTERNAL_ERROR
    assert not manager.locks.is_busy("k")


@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
def test_worker_ended_by_system_exit_is_replaced_by_the_next_submission(caplog):
    manager = JobManager(stop_poll_seconds=0.01)
    try:
        first, _ = submit(manager, key="a", runner=lambda progress: (_ for _ in ()).throw(SystemExit(0)))
        old_worker = manager._thread
        wait_until(lambda: manager.status(first["job_id"])["status"] == FAILED)
        old_worker.join(WAIT)
        assert not old_worker.is_alive()                        # SystemExit ended that thread
        assert manager._thread is None                          # nothing queued: no new worker yet
        assert any("worker stopped after SystemExit" in r.getMessage() for r in caplog.records)
        second, _ = submit(manager, key="b")
        wait_until(lambda: manager.status(second["job_id"])["status"] == COMPLETED)
        assert manager._thread is not old_worker
    finally:
        assert manager.shutdown(wait_seconds=WAIT) is True


def live_workers(ignore=()):
    """Worker threads alive now, other than those in ignore (for
    example workers of other tests' managers)."""
    return [t for t in threading.enumerate()
            if t.name == "youtube-analysis-worker" and t.is_alive() and t not in ignore]


@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
def test_jobs_queued_behind_a_system_exit_run_without_a_new_submission():
    others = set(live_workers())
    manager = JobManager(stop_poll_seconds=0.01)
    started, release, order = threading.Event(), threading.Event(), []

    def exiting(progress):
        started.set()
        assert release.wait(WAIT)
        raise SystemExit(0)

    def recording(name):
        def runner(progress):
            order.append(name)
            return {}
        return runner

    try:
        first, _ = submit(manager, key="a", runner=exiting)
        assert started.wait(WAIT)
        old_worker = manager._thread
        second, _ = submit(manager, key="b", runner=recording("b"))
        third, _ = submit(manager, key="c", runner=recording("c"))
        release.set()                                           # no submission after this point
        wait_until(lambda: manager.status(third["job_id"])["status"] == COMPLETED)
        assert manager.status(first["job_id"])["status"] == FAILED
        assert manager.status(second["job_id"])["status"] == COMPLETED
        assert order == ["b", "c"]                              # queue order kept
        old_worker.join(WAIT)
        assert not old_worker.is_alive()
        assert manager._thread is not old_worker and manager._thread.is_alive()
        assert live_workers(others) == [manager._thread]        # exactly one worker
    finally:
        assert manager.shutdown(wait_seconds=WAIT) is True


def test_duplicate_submission_starts_a_missing_worker():
    others = set(live_workers())
    manager = JobManager(stop_poll_seconds=0.01)
    real_start = manager.start
    manager.start = lambda: None                                # the worker is missing
    try:
        queued, created = submit(manager, key="k")
        assert created is True and manager._thread is None
        manager.start = real_start
        duplicate, created = submit(manager, key="k")           # same key: a duplicate
        assert created is False and duplicate["job_id"] == queued["job_id"]
        wait_until(lambda: manager.status(queued["job_id"])["status"] == COMPLETED)
        assert len(manager._jobs) == 1                          # no second job was created
        worker = manager._thread
        for _ in range(3):                                      # more duplicates: no more workers
            submit(manager, key="k")
        assert manager._thread is worker and live_workers(others) == [worker]
    finally:
        manager.start = real_start
        assert manager.shutdown(wait_seconds=WAIT) is True


def test_duplicate_submission_while_running_keeps_one_worker():
    others = set(live_workers())
    manager = JobManager(stop_poll_seconds=0.01)
    started, release = threading.Event(), threading.Event()

    def blocking(progress):
        started.set()
        assert release.wait(WAIT)
        return {}

    try:
        job, _ = submit(manager, key="k", runner=blocking)
        assert started.wait(WAIT)
        worker = manager._thread
        duplicate, created = submit(manager, key="k")
        assert created is False and duplicate["job_id"] == job["job_id"]
        assert manager._thread is worker and live_workers(others) == [worker]
        release.set()
        wait_until(lambda: manager.status(job["job_id"])["status"] == COMPLETED)
    finally:
        release.set()
        assert manager.shutdown(wait_seconds=WAIT) is True


# =========================================================
# AUDIT REGRESSIONS: REPEATED AND EXPIRED SHUTDOWN
# =========================================================

def stoppable(started):
    """Runner that works until a stop is requested, like the analysis."""
    def runner(progress):
        started.set()
        wait_until(progress.should_stop)
        raise AnalysisInterrupted()
    return runner


def test_repeated_shutdown_is_safe_and_changes_nothing():
    clock = FakeClock()
    manager = JobManager(clock=clock, stop_poll_seconds=0.01)
    done, _ = submit(manager, key="done")
    wait_until(lambda: manager.status(done["job_id"])["status"] == COMPLETED)
    started = threading.Event()
    running, _ = submit(manager, key="running", runner=stoppable(started))
    assert started.wait(WAIT)
    queued, _ = submit(manager, key="queued")
    worker = manager._thread
    ids_ = [done["job_id"], running["job_id"], queued["job_id"]]

    assert manager.shutdown(wait_seconds=WAIT) is True
    after_first = [manager.status(job_id) for job_id in ids_]
    assert [s["status"] for s in after_first] == [COMPLETED, INTERRUPTED, INTERRUPTED]
    assert after_first[1]["error"] == INTERRUPTED_RUNNING and after_first[2]["error"] == INTERRUPTED_QUEUED

    clock.advance(minutes=5)                                     # later calls must not re-stamp jobs
    for _ in range(3):
        assert manager.shutdown(wait_seconds=WAIT) is True
    assert [manager.status(job_id) for job_id in ids_] == after_first
    assert manager._thread is worker and not worker.is_alive()
    assert not any(manager.locks.is_busy(key) for key in ("done", "running", "queued"))
    with pytest.raises(JobsUnavailable):
        submit(manager, key="new")
    with pytest.raises(JobsUnavailable):
        manager.start()
    assert manager.run_next() is None


def test_concurrent_shutdown_calls_agree():
    manager = JobManager(stop_poll_seconds=0.01)
    started = threading.Event()
    job, _ = submit(manager, key="running", runner=stoppable(started))
    assert started.wait(WAIT)
    results = []
    threads = [threading.Thread(target=lambda: results.append(manager.shutdown(wait_seconds=WAIT)))
               for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)
    assert results == [True, True, True]
    assert manager.status(job["job_id"])["status"] == INTERRUPTED


def test_expired_shutdown_wait_reports_false_and_the_job_still_ends_cleanly():
    manager = JobManager(stop_poll_seconds=0.01)
    started, release = threading.Event(), threading.Event()

    def runner(progress):                                        # like a YouTube call in progress
        started.set()
        assert release.wait(WAIT)
        if progress.should_stop():
            raise AnalysisInterrupted()
        return {}

    job, _ = submit(manager, key="slow", runner=runner)
    assert started.wait(WAIT)
    assert manager.shutdown(wait_seconds=0.05) is False         # the worker is still busy
    assert manager.status(job["job_id"])["status"] == RUNNING   # and really is running
    release.set()
    wait_until(lambda: manager.status(job["job_id"])["status"] == INTERRUPTED)
    assert manager.shutdown(wait_seconds=WAIT) is True          # now the worker has ended
    assert not manager.locks.is_busy("slow")


# =========================================================
# APPLICATION WIRING
# =========================================================

def test_status_values_and_active_states():
    assert ACTIVE == (QUEUED, RUNNING)
    assert AnalysisProgress().should_stop() is False


def test_router_exposes_the_job_routes():
    with job_harness() as h:
        routes = {(route.path, tuple(sorted(route.methods))) for route in h.router.router.routes}
        assert ("/youtube/fetch-comments", ("POST",)) in routes
        assert ("/youtube/jobs", ("POST",)) in routes
        assert ("/youtube/jobs/{job_id}", ("GET",)) in routes
        assert ("/youtube/jobs/{job_id}/result", ("GET",)) in routes
