import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.database import engine  # also loads backend/.env
from app import models  # noqa: F401  (registers the YouTube ORM models)
from app.migration_status import warn_if_database_behind
from app.cors_settings import cors_allowed_origins

from app.routers.youtube_router import router as youtube_router
from app.routers.sentiment_router import router as sentiment_router
from app.routers.dataset_router import router as dataset_router
from app.routers.comparison_router import router as comparison_router
from app.services.youtube_jobs import job_manager as youtube_job_manager


# -----------------------------------------
# DATABASE SCHEMA: ALEMBIC ONLY
# -----------------------------------------
# Tables are created and changed only by Alembic migrations
# (backend/alembic, docs/database.md). Startup never creates tables:
# it only READS the migration version and logs a warning when the
# database is behind or not under Alembic. The API starts anyway.

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Blocking database read: run it off the event loop.
    status = await run_in_threadpool(warn_if_database_behind, engine)
    app.state.migration_status = status
    logger.info(
        "Database migration status: %s (current %s, head %s)",
        status.get("state"),
        ",".join(status.get("current", ())) or "none",
        ",".join(status.get("head", ())) or "unknown",
    )
    # Background YouTube analysis jobs (app/services/youtube_jobs.py):
    # one worker thread. Job state is in memory only and is lost when
    # the API stops; committed analyses stay in the database.
    youtube_job_manager.start()
    yield
    # Queued jobs become "interrupted"; the running job stops before
    # its next comment and rolls back its uncommitted chunk. Joining
    # the worker blocks, so it runs off the event loop.
    await run_in_threadpool(youtube_job_manager.shutdown)


# -----------------------------------------
# FASTAPI APPLICATION
# -----------------------------------------

app = FastAPI(
    title="PoliVerse AI",
    version="1.0.0",
    lifespan=lifespan
)


# -----------------------------------------
# CORS CONFIGURATION
# -----------------------------------------
# Default: http://localhost:3000 and http://127.0.0.1:3000 only.
# Set CORS_ALLOWED_ORIGINS in backend/.env to change the list (for
# example to add the LAN address); see app/cors_settings.py. An invalid
# entry stops the API at startup.

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# -----------------------------------------
# REGISTER ROUTERS
# -----------------------------------------

app.include_router(youtube_router)
app.include_router(sentiment_router)
app.include_router(dataset_router)
app.include_router(comparison_router)


# -----------------------------------------
# HOME
# -----------------------------------------

@app.get("/")
def home():
    return {
        "message": "Welcome to PoliVerse AI Backend",
        "version": "1.0.0"
    }


# -----------------------------------------
# SYSTEM STATUS
# -----------------------------------------

@app.get("/status")
def status():
    return {
        "project": "PoliVerse AI",
        "status": "Running",
        "version": "1.0.0"
    }


# -----------------------------------------
# DATABASE TEST
# -----------------------------------------

@app.get("/db-test")
def db_test():
    try:
        with engine.connect() as connection:
            result = connection.execute(
                text("SELECT current_database();")
            )
            db_name = result.scalar()

        return {
            "status": "Connected Successfully",
            "database": db_name
        }

    except Exception as e:
        return {
            "status": "Connection Failed",
            "error": str(e)
        }
