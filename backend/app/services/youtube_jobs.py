"""
In-memory background jobs for YouTube comment analysis.

One worker thread in the API process runs the jobs one at a time, in
submission order. It needs no extra services, but job state lives only
in this process:

* JOB STATE AND RESULTS ARE LOST WHEN THE API RESTARTS. Comments and
  analyses committed before the restart stay in the database (they are
  committed every 100 comments) and are reused when the video is
  submitted again; only the YouTube download is repeated.
* Run exactly ONE Uvicorn worker process and no --reload (as already
  required by the News cooldown): every process would have its own
  jobs, and a job ID from one would be unknown to another.

Rules:

* At most QUEUE_LIMIT jobs wait at a time; more raise QueueFull (the
  router answers 429 with Retry-After).
* A job that is already queued or running for the same video and
  target (analysis_key) is returned again instead of a new one.
* Up to MAX_JOBS jobs are kept. A finished job (completed, failed or
  interrupted) is removed RETENTION after it finished, or earlier,
  oldest first, when room is needed. Queued and running jobs are never
  removed.
* AnalysisLocks: two analyses with the same key never run at the same
  time, whether they come from a job or from the synchronous
  POST /youtube/fetch-comments. The later one waits.
* Each job's runner opens its own database session (run_with_session)
  and always closes it.
* Errors shown to clients are fixed texts: a YouTube failure gives the
  public message of its YouTubeServiceError, anything else a generic
  message. Exception text and stack traces only go to the server log.
* shutdown(): queued jobs become "interrupted"; the running job stops
  before its next comment (or before the comments download, if the stop
  came while the video details loaded), its uncommitted chunk is rolled
  back and its session closed. Calling it again changes nothing.
* A job never stays "running" after its worker is done with it: even a
  BaseException that is not an Exception gives it a final "failed"
  state (generic message). SystemExit or KeyboardInterrupt then ends
  that worker thread; a new worker starts at once if jobs are still
  queued (otherwise at the next submission, duplicate or not). There is
  never more than one worker taking jobs.
"""

import logging
import threading
import uuid
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from app.services.youtube_analysis import (
    AnalysisInterrupted,
    AnalysisProgress
)

from app.services.youtube_errors import (
    YouTubeAuthFailed,
    YouTubeCommentsDisabled,
    YouTubeConnectionFailed,
    YouTubeCommentsForbidden,
    YouTubeNotConfigured,
    YouTubeQuotaExceeded,
    YouTubeRateLimited,
    YouTubeServiceError,
    YouTubeTimeout,
    YouTubeUnavailable,
    YouTubeUpstreamError,
    YouTubeVideoNotFound
)


logger = logging.getLogger("poliverse.youtube_jobs")

QUEUE_LIMIT = 10
MAX_JOBS = 50
RETENTION = timedelta(minutes=30)
QUEUE_FULL_RETRY_AFTER_SECONDS = 30
STOP_POLL_SECONDS = 0.5          # how often a waiting job checks for shutdown
SHUTDOWN_WAIT_SECONDS = 10       # how long shutdown waits for the running job

QUEUED = "queued"
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
INTERRUPTED = "interrupted"
ACTIVE = (QUEUED, RUNNING)

STAGE_WAITING = "waiting"        # for another analysis of the same video and target

INTERRUPTED_RUNNING = {
    "code": "interrupted",
    "message": ("The server stopped while this analysis was running. Comments "
                "saved so far are kept; submit the video again to finish."),
}
INTERRUPTED_QUEUED = {
    "code": "interrupted",
    "message": "The server stopped before this analysis started. Please submit the video again.",
}
INTERNAL_ERROR = {
    "code": "internal_error",
    "message": "The analysis failed because of an unexpected server error. Please try again.",
}

# Most specific class first.
YOUTUBE_ERROR_CODES = (
    (YouTubeNotConfigured, "youtube_not_configured"),
    (YouTubeAuthFailed, "youtube_auth_failed"),
    (YouTubeQuotaExceeded, "quota_exceeded"),
    (YouTubeRateLimited, "rate_limited"),
    (YouTubeCommentsDisabled, "comments_disabled"),
    (YouTubeCommentsForbidden, "comments_forbidden"),
    (YouTubeVideoNotFound, "video_not_found"),
    (YouTubeUnavailable, "youtube_unavailable"),
    (YouTubeTimeout, "youtube_timeout"),
    (YouTubeConnectionFailed, "youtube_connection_failed"),
    # Any other YouTube error (unexpected status or reason): the generic
    # code, the same as the base class below.
    (YouTubeUpstreamError, "youtube_error"),
    (YouTubeServiceError, "youtube_error"),
)


def youtube_error_body(error: YouTubeServiceError) -> dict:
    """Code and fixed public message of a YouTube failure."""
    code = next(code for cls, code in YOUTUBE_ERROR_CODES if isinstance(error, cls))
    return {"code": code, "message": error.public_message}


class QueueFull(Exception):
    """QUEUE_LIMIT jobs are already waiting."""


class JobsUnavailable(Exception):
    """The manager is shutting down and accepts no jobs."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value):
    return None if value is None else value.strftime("%Y-%m-%dT%H:%M:%SZ")


def run_with_session(session_factory, work):
    """work(db) with a new session that is always closed. On any
    exception (including AnalysisInterrupted) the uncommitted work is
    rolled back first; a failing rollback is logged and does not hide
    the original exception."""
    db = session_factory()
    try:
        return work(db)
    except BaseException:
        try:
            db.rollback()
        except Exception:
            logger.warning("Rollback after a failed analysis job also failed", exc_info=True)
        raise
    finally:
        db.close()


# =========================================================
# ANALYSIS LOCKS
# =========================================================

class AnalysisLocks:
    """One holder per analysis key at a time; others wait."""

    def __init__(self):
        self._condition = threading.Condition()
        self._busy = set()

    def is_busy(self, key) -> bool:
        with self._condition:
            return key in self._busy

    def acquire(self, key, should_stop=None, poll_seconds=STOP_POLL_SECONDS) -> bool:
        """Wait until key is free and take it. With should_stop, give up
        (return False) as soon as it returns True while waiting."""
        with self._condition:
            while key in self._busy:
                if should_stop is not None and should_stop():
                    return False
                self._condition.wait(poll_seconds if should_stop is not None else None)
            self._busy.add(key)
            return True

    def release(self, key):
        with self._condition:
            self._busy.discard(key)
            self._condition.notify_all()

    def wake(self):
        """Make waiting acquire() calls check should_stop now."""
        with self._condition:
            self._condition.notify_all()

    @contextmanager
    def hold(self, key):
        self.acquire(key)
        try:
            yield
        finally:
            self.release(key)


# =========================================================
# JOBS
# =========================================================

class _Job:

    def __init__(self, job_id, video_id, target, key, runner, now):
        self.id = job_id
        self.video_id = video_id
        self.target = target
        self.key = key
        self.runner = runner
        self.status = QUEUED
        self.stage = None
        self.video_title = None
        self.total = None
        self.processed = 0
        self.saved = 0
        self.created_at = now
        self.started_at = None
        self.finished_at = None
        self.error = None
        self.result = None


class _JobProgress(AnalysisProgress):
    """Progress of one job; every update takes the manager's lock and
    counts only ever increase."""

    def __init__(self, manager, job):
        self._manager = manager
        self._job = job

    def stage(self, name):
        with self._manager._lock:
            self._job.stage = name

    def video(self, youtube_video_id, title):
        with self._manager._lock:
            self._job.video_title = title

    def total(self, count):
        with self._manager._lock:
            self._job.total = count

    def processed(self, count):
        with self._manager._lock:
            self._job.processed = max(self._job.processed, count)

    def saved(self, count):
        with self._manager._lock:
            self._job.saved = max(self._job.saved, count)
            self._job.processed = max(self._job.processed, count)

    def should_stop(self):
        return self._manager._stop_event.is_set()


class JobManager:
    """Registry, queue and worker thread. Thread-safe.

    autostart=False keeps the worker thread off: run_next() then runs
    the next queued job in the calling thread (deterministic tests).
    """

    def __init__(self, *, queue_limit=QUEUE_LIMIT, max_jobs=MAX_JOBS, retention=RETENTION,
                 clock=utc_now, autostart=True, stop_poll_seconds=STOP_POLL_SECONDS):
        self.queue_limit = queue_limit
        self.max_jobs = max_jobs
        self.retention = retention
        self.locks = AnalysisLocks()
        self._clock = clock
        self._autostart = autostart
        self._stop_poll_seconds = stop_poll_seconds
        self._lock = threading.Condition()
        self._jobs = {}                  # job id -> _Job, oldest first
        self._queue = deque()
        self._stop_event = threading.Event()
        self._stopping = False
        self._thread = None

    # ---------------- worker lifecycle ----------------

    def start(self):
        """Start the worker thread (idempotent)."""
        with self._lock:
            if self._stopping:
                raise JobsUnavailable()
            if self._thread is None or not self._thread.is_alive():
                self._start_thread_locked()

    def _start_thread_locked(self):
        self._thread = threading.Thread(
            target=self._worker_loop, name="youtube-analysis-worker", daemon=True)
        self._thread.start()

    def shutdown(self, wait_seconds=SHUTDOWN_WAIT_SECONDS) -> bool:
        """Stop accepting jobs, interrupt queued ones, stop the running
        one at its next comment. Returns True if the worker has ended."""
        with self._lock:
            self._stopping = True
            self._stop_event.set()
            now = self._clock()
            while self._queue:
                self._finish_locked(self._queue.popleft(), INTERRUPTED, INTERRUPTED_QUEUED, None, now)
            self._lock.notify_all()
            thread = self._thread
        self.locks.wake()
        if thread is not None and thread is not threading.current_thread():
            thread.join(wait_seconds)
            if thread.is_alive():
                logger.warning("The YouTube analysis worker did not stop within %s s", wait_seconds)
                return False
        return True

    @property
    def stopping(self) -> bool:
        return self._stop_event.is_set()

    # ---------------- client operations ----------------

    def submit(self, *, video_id, target, key, runner):
        """Queue runner(progress) for video_id/target. Returns
        (status snapshot, created); created is False when an active job
        with the same key was returned instead."""
        with self._lock:
            if self._stopping:
                raise JobsUnavailable()
            now = self._clock()
            self._evict_locked(now, make_room=True)
            duplicate = next((job for job in self._jobs.values()
                              if job.key == key and job.status in ACTIVE), None)
            if duplicate is not None:
                snapshot, created = self._snapshot_locked(duplicate), False
            else:
                if len(self._queue) >= self.queue_limit or len(self._jobs) >= self.max_jobs:
                    raise QueueFull()
                job = _Job(uuid.uuid4().hex, video_id, target, key, runner, now)
                self._jobs[job.id] = job
                self._queue.append(job)
                self._lock.notify_all()
                snapshot, created = self._snapshot_locked(job), True
        # Also for a duplicate: a queued job must never be left without a
        # worker. start() does nothing while a worker is running.
        if self._autostart:
            try:
                self.start()
            except JobsUnavailable:
                pass                    # shut down meanwhile: the job is already interrupted
        return snapshot, created

    def status(self, job_id):
        """Status snapshot, or None for an unknown or removed job."""
        with self._lock:
            self._evict_locked(self._clock())
            job = self._jobs.get(job_id)
            return None if job is None else self._snapshot_locked(job)

    def result(self, job_id):
        """(status, result) with result only for a completed job, or
        None for an unknown or removed job."""
        with self._lock:
            self._evict_locked(self._clock())
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return job.status, (job.result if job.status == COMPLETED else None)

    def run_next(self):
        """Run the next queued job in the calling thread; its ID, or
        None when nothing is queued (or after shutdown)."""
        with self._lock:
            if self._stopping or not self._queue:
                return None
            job = self._queue.popleft()
            self._start_locked(job)
        self._run(job)
        return job.id

    # ---------------- internals ----------------

    def _worker_loop(self):
        while True:
            with self._lock:
                while not self._queue and not self._stopping:
                    self._lock.wait()
                if self._stopping:
                    return
                job = self._queue.popleft()
                self._start_locked(job)
            try:
                self._run(job)
            except (KeyboardInterrupt, SystemExit) as stop:
                # The job is already recorded as failed. End this thread
                # cleanly. It takes no more jobs from here on: under the
                # lock it stops being the worker, and jobs still queued
                # get a new worker at once.
                logger.warning("The YouTube analysis worker stopped after %s", type(stop).__name__)
                with self._lock:
                    if self._thread is threading.current_thread():
                        self._thread = None
                        if self._queue and not self._stopping:
                            self._start_thread_locked()
                return

    def _start_locked(self, job):
        job.status = RUNNING
        job.started_at = self._clock()
        if self.locks.is_busy(job.key):
            job.stage = STAGE_WAITING

    def _run(self, job):
        """Run one job to a final state. Raises only KeyboardInterrupt
        or SystemExit, and only after the job's final state is recorded."""
        progress = _JobProgress(self, job)
        stop_thread = None
        try:
            if not self.locks.acquire(job.key, should_stop=self._stop_event.is_set,
                                      poll_seconds=self._stop_poll_seconds):
                raise AnalysisInterrupted()
            try:
                result = job.runner(progress)
            finally:
                self.locks.release(job.key)
        except AnalysisInterrupted:
            outcome = (INTERRUPTED, INTERRUPTED_RUNNING, None)
        except YouTubeServiceError as error:
            outcome = (FAILED, youtube_error_body(error), None)
        except Exception as error:
            # Server log only; clients get the fixed INTERNAL_ERROR text.
            logger.error("YouTube analysis job %s failed with %s", job.id,
                         type(error).__name__, exc_info=True)
            outcome = (FAILED, INTERNAL_ERROR, None)
        except BaseException as error:
            # Not an Exception (e.g. SystemExit, or a library's own
            # BaseException subclass). The lock and the session are
            # already released (finally blocks above); the job still
            # gets a final state instead of staying "running".
            logger.error("YouTube analysis job %s was stopped by %s", job.id,
                         type(error).__name__, exc_info=True)
            outcome = (FAILED, INTERNAL_ERROR, None)
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                # A request to stop the thread or the program is not
                # swallowed: it ends the worker thread after this job is
                # recorded. The next submission starts a new worker.
                stop_thread = error
        else:
            outcome = (COMPLETED, None, result)
        with self._lock:
            self._finish_locked(job, *outcome, self._clock())
        if stop_thread is not None:
            raise stop_thread

    def _finish_locked(self, job, status, error, result, now):
        job.status = status
        job.stage = None
        job.error = None if error is None else dict(error)
        job.result = result
        job.finished_at = now
        job.runner = None

    def _evict_locked(self, now, make_room=False):
        finished = [job for job in self._jobs.values() if job.status not in ACTIVE]
        for job in finished:
            if now - job.finished_at >= self.retention:
                del self._jobs[job.id]
        if not make_room:
            return
        # Room for the job being submitted: remove the oldest finished jobs.
        excess = len(self._jobs) - (self.max_jobs - 1)
        if excess > 0:
            remaining = sorted((job for job in self._jobs.values() if job.status not in ACTIVE),
                               key=lambda job: job.finished_at)
            for job in remaining[:excess]:
                del self._jobs[job.id]

    def _snapshot_locked(self, job):
        position = None
        if job.status == QUEUED:
            position = next(index for index, queued in enumerate(self._queue, start=1) if queued is job)
        return {
            "job_id": job.id,
            "status": job.status,
            "stage": job.stage,
            "video_id": job.video_id,
            "target": job.target,
            "video": (None if job.video_title is None
                      else {"youtube_video_id": job.video_id, "title": job.video_title}),
            "total_comments": job.total,
            "processed_comments": job.processed,
            "saved_comments": job.saved,
            "queue_position": position,
            "created_at": iso(job.created_at),
            "started_at": iso(job.started_at),
            "finished_at": iso(job.finished_at),
            "error": None if job.error is None else dict(job.error),
        }


# The API's manager: started and shut down by main.py's lifespan.
job_manager = JobManager()


def get_job_manager() -> JobManager:
    """FastAPI dependency (tests override it)."""
    return job_manager
