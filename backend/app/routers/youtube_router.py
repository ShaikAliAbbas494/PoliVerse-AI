from dataclasses import replace
from functools import partial

from fastapi import APIRouter, HTTPException, Depends, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from app.schemas import YouTubeURL
from app.utils.youtube_utils import extract_video_id
from app.services.youtube_service import (
    get_video_comments,
    get_video_details
)
from app.services.youtube_errors import (
    YouTubeServiceError,
    YouTubeVideoNotFound
)
from app.services.sentiment_service import (
    analyze_sentiment
)
from app.services.stance_service import (
    analyze_stance
)
from app.services.target_matcher import (
    is_ambiguous_target
)
from app.services.youtube_analysis import (
    AnalysisDependencies,
    analysis_key,
    run_comment_analysis
)
from app.services.youtube_jobs import (
    QUEUE_FULL_RETRY_AFTER_SECONDS,
    JobManager,
    JobsUnavailable,
    QueueFull,
    get_job_manager,
    run_with_session
)
from app.database import SessionLocal, get_db

router = APIRouter(
    prefix="/youtube",
    tags=["YouTube"]
)

# Comments (with their analyses) committed per transaction.
COMMIT_CHUNK_SIZE = 100


# =========================================================
# ANALYSIS DEPENDENCIES
# =========================================================
# The analysis itself is app/services/youtube_analysis.py, shared by
# the synchronous endpoint and the background jobs. The functions are
# read from this module when an analysis starts, so both use the same
# YouTube service, models and chunk size.

def analysis_dependencies() -> AnalysisDependencies:
    return AnalysisDependencies(
        get_video_details=get_video_details,
        get_video_comments=get_video_comments,
        analyze_sentiment=analyze_sentiment,
        analyze_stance=analyze_stance,
        commit_chunk_size=COMMIT_CHUNK_SIZE
    )


def get_job_session_factory():
    """Sessions for background jobs (FastAPI dependency; tests
    override it). A job never uses the request's session."""
    return SessionLocal


# =========================================================
# REQUEST VALIDATION
# =========================================================
# Shared by POST /youtube/fetch-comments and POST /youtube/jobs.
# Returns (target, video_id) or raises the same 400 errors as before.

def validate_analysis_request(request: YouTubeURL):

    # =====================================================
    # 1. VALIDATE TARGET
    # =====================================================

    target = request.target.strip()

    if not target:
        raise HTTPException(
            status_code=400,
            detail="Target leader or party is required"
        )

    # Reject inputs such as "BRS KCR", "KCR vs Revanth" or
    # "Harish Rao BRS": they name several known targets, or a
    # known target plus unrelated words, so the analysis
    # target would be unclear.
    if is_ambiguous_target(target):
        raise HTTPException(
            status_code=400,
            detail=(
                "Enter one leader or party, for example "
                "KCR, BRS, Revanth Reddy, BJP or Congress"
            )
        )


    # =====================================================
    # 2. EXTRACT VIDEO ID
    # =====================================================

    video_id = extract_video_id(request.url)

    if not video_id:
        raise HTTPException(
            status_code=400,
            detail="Invalid YouTube URL"
        )

    return target, video_id


# =========================================================
# YOUTUBE CALLS
# =========================================================
# Known YouTube failures (app/services/youtube_errors.py) become an
# HTTP error with a fixed, safe message. Only YouTubeServiceError is
# caught: any other exception is a bug and stays a 500. The
# HTTPException is raised after the except block, so it carries no
# exception context.
# Used by the synchronous endpoint; background jobs report the same
# fixed messages in their status instead (app/services/youtube_jobs.py).

def call_youtube(service_function, video_id):
    try:
        return service_function(video_id)
    except YouTubeServiceError as error:
        failure = error
    raise HTTPException(
        status_code=failure.status_code,
        detail=failure.public_message,
        headers=failure.headers
    )


# =========================================================
# API: SYNCHRONOUS ANALYSIS
# =========================================================
# Unchanged contract: the request waits for the whole analysis and
# returns its result. If the same video and target are being analysed
# by a job or another request, this request first waits for it to
# finish (then mostly reuses its stored analyses).

@router.post("/fetch-comments")
def fetch_comments(
    request: YouTubeURL,
    db: Session = Depends(get_db),
    jobs: JobManager = Depends(get_job_manager)
):

    target, video_id = validate_analysis_request(request)

    # YouTube failures become HTTP errors exactly as before.
    deps = analysis_dependencies()
    deps = replace(
        deps,
        get_video_details=partial(call_youtube, deps.get_video_details),
        get_video_comments=partial(call_youtube, deps.get_video_comments)
    )

    with jobs.locks.hold(analysis_key(video_id, target)):
        try:
            return run_comment_analysis(db, video_id, target, deps)
        except YouTubeVideoNotFound:
            # Only raised by the analysis when YouTube returned no video
            # (YouTube's own failures are HTTPExceptions by now).
            pass

    raise HTTPException(
        status_code=404,
        detail="Video not found"
    )


# =========================================================
# API: BACKGROUND JOBS
# =========================================================
# POST /youtube/jobs validates the input and queues the analysis; the
# YouTube calls and the analysis run in the worker
# (app/services/youtube_jobs.py). Job state is kept in memory only and
# is lost when the API restarts; committed analyses are kept.

JOB_NOT_FOUND = "Job not found. It may have expired or the server restarted."


@router.post("/jobs", status_code=202)
def submit_analysis_job(
    request: YouTubeURL,
    response: Response,
    jobs: JobManager = Depends(get_job_manager),
    session_factory=Depends(get_job_session_factory)
):

    target, video_id = validate_analysis_request(request)

    def runner(progress):
        return run_with_session(
            session_factory,
            lambda db: run_comment_analysis(
                db,
                video_id,
                target,
                analysis_dependencies(),
                progress
            )
        )

    refusal = None
    try:
        job, created = jobs.submit(
            video_id=video_id,
            target=target,
            key=analysis_key(video_id, target),
            runner=runner
        )
    except QueueFull:
        refusal = HTTPException(
            status_code=429,
            detail="Too many analyses are waiting. Please try again in a minute.",
            headers={"Retry-After": str(QUEUE_FULL_RETRY_AFTER_SECONDS)}
        )
    except JobsUnavailable:
        refusal = HTTPException(
            status_code=503,
            detail="The server is shutting down. Please try again shortly."
        )
    if refusal is not None:
        raise refusal

    response.headers["Location"] = f"/youtube/jobs/{job['job_id']}"
    if not created:
        response.status_code = 200
    return {**job, "duplicate": not created}


@router.get("/jobs/{job_id}")
def get_analysis_job(
    job_id: str,
    jobs: JobManager = Depends(get_job_manager)
):
    job = jobs.status(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=JOB_NOT_FOUND)
    return job


@router.get("/jobs/{job_id}/result")
def get_analysis_job_result(
    job_id: str,
    jobs: JobManager = Depends(get_job_manager)
):
    found = jobs.result(job_id)
    if found is None:
        raise HTTPException(status_code=404, detail=JOB_NOT_FOUND)
    status, result = found
    if result is None:
        return JSONResponse(
            status_code=409,
            content={"detail": "The analysis is not completed.", "status": status}
        )
    return result
