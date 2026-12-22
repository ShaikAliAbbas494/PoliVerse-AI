"""
/news endpoints. NOT registered in main.py yet. main.py no longer
creates tables (Alembic only); the router is wired in by a separate,
approved change only after migration 0002_news_tables has been applied
to the production database (docs/news-activation-runbook.md §7-§9).
Importing this module creates no tables.

POST /news/fetch is refused (403 fetch_not_allowed) unless it comes
from this computer, not through a proxy, and from a loopback browser
Origin if any (local_fetch_refusal). This is not authentication.

Handlers are plain `def`: FastAPI runs them in its threadpool, so the
blocking GNews request and the RoBERTa model never block the event loop.

Errors use the NewsError body ({"error", "message",
"retry_after_seconds"}) at the top level, never provider URLs or keys:
  400 invalid_request            unknown target, bad date range
  403 fetch_not_allowed          POST /news/fetch from another computer or via a proxy
  429 cooldown                   this target was fetched recently (Retry-After)
  429 rate_limited               the provider's rate limit or confirmed daily quota, or
                                 this server's daily request budget (Retry-After if known)
  502 provider_auth / provider_unavailable / invalid_provider_response
  503 not_configured             GNEWS_API_KEY is not set, or the request budget is 0
  503 news_storage_unavailable   the News tables do not exist (never auto-created)
"""

import ipaddress
import logging
import math
from datetime import datetime
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.news_schemas import (
    MAX_PAGE_SIZE,
    NewsArticlesPage,
    NewsError,
    NewsFetchRequest,
    NewsFetchResponse,
    NewsSummaryOut,
)
from app.services import news_service
from app.services.gnews_client import bounded_retry_after
from app.services.news_service import FetchDependencies, NewsServiceError


logger = logging.getLogger("poliverse.news")

router = APIRouter(
    prefix="/news",
    tags=["News"]
)


STATUS_CODES = {
    "invalid_request": 400,
    "fetch_not_allowed": 403,
    "cooldown": 429,
    "rate_limited": 429,
    "provider_auth": 502,
    "provider_unavailable": 502,
    "invalid_provider_response": 502,
    "not_configured": 503,
    "news_storage_unavailable": 503,
}

ERROR_RESPONSES = {
    status: {"model": NewsError}
    for status in sorted(set(STATUS_CODES.values()))
}


def error_response(error: NewsServiceError) -> JSONResponse:
    # Bounded again here: finite, 0..86400 s or None, so JSON never gets
    # NaN/Infinity and math.ceil() cannot overflow.
    retry_after = bounded_retry_after(error.retry_after_seconds)
    body = NewsError(error=error.kind, message=error.message, retry_after_seconds=retry_after)
    headers = {}
    if retry_after is not None:
        headers["Retry-After"] = str(max(1, math.ceil(retry_after)))
    return JSONResponse(status_code=STATUS_CODES.get(error.kind, 502),
                        content=body.model_dump(), headers=headers)


def get_fetch_dependencies() -> FetchDependencies:
    """Overridable in tests (app.dependency_overrides)."""
    return FetchDependencies(
        client_factory=news_service.default_client_factory,
        cooldown=news_service.get_fetch_cooldown(),
        quota_gate=news_service.get_provider_quota_gate(),
        request_budget=news_service.get_daily_request_budget(),
    )


# =========================================================
# LOCAL-ONLY FETCH GUARD
# =========================================================
# POST /news/fetch spends the GNews quota and runs the sentiment model,
# so it is accepted only from this computer. It is a minimal safeguard
# for the local academic deployment, NOT authentication:
#   1. the TCP peer must be a loopback address (127.0.0.0/8, ::1);
#   2. no proxy forwarding header may be present: a request that went
#      through a reverse proxy arrives from the proxy, which is often on
#      loopback, so the peer address would prove nothing;
#   3. a browser's Origin header, when sent, must name a loopback host:
#      this stops other web sites (including DNS-rebinding pages) from
#      making the local user's browser trigger fetches.
# Reading endpoints (/news/articles, /news/summary) and every YouTube
# endpoint are unchanged. Before any public deployment, real
# authentication (or an authenticating gateway) is required; see
# docs/news-activation-runbook.md section 17.

FORWARDING_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")
LOOPBACK_NAMES = ("localhost",)
FETCH_NOT_ALLOWED_MESSAGE = "News can be fetched only from the computer running the PoliVerse backend."


def _is_loopback_address(host) -> bool:
    try:
        address = ipaddress.ip_address(str(host).strip("[]"))
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped and mapped.is_loopback)


def _is_loopback_origin(origin: str) -> bool:
    try:
        parts = urlsplit(origin)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host:
        return False
    return host.lower() in LOOPBACK_NAMES or _is_loopback_address(host)


def local_fetch_refusal(http_request: Request) -> Optional[str]:
    """Why this request may not trigger a fetch, or None if it may."""
    client = http_request.client
    if client is None or not _is_loopback_address(client.host):
        return "client is not on this computer"
    headers = http_request.headers
    if any(name in headers for name in FORWARDING_HEADERS):
        return "request came through a proxy"
    origin = headers.get("origin")
    if origin is not None and not _is_loopback_origin(origin):
        return "browser origin is not on this computer"
    return None


# =========================================================
# FETCH FROM THE PROVIDER
# =========================================================
# POST /news/fetch  {"target": "KCR", "max_results": 10, "language": "en"}
#
# One GNews search (at most 10 articles), stored and analysed.
# Limited per target by a server-side cooldown, by the provider quota
# gate and by this process's daily request budget; accepted only from
# this computer (local_fetch_refusal).

@router.post("/fetch", response_model=NewsFetchResponse, responses=ERROR_RESPONSES)
def fetch_news(
    request: NewsFetchRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    deps: FetchDependencies = Depends(get_fetch_dependencies),
):
    refusal = local_fetch_refusal(http_request)
    if refusal:   # before any database or provider work
        logger.warning("News fetch refused: %s.", refusal)
        return error_response(NewsServiceError("fetch_not_allowed", FETCH_NOT_ALLOWED_MESSAGE))
    try:
        return news_service.fetch_news(db, target=request.target, max_results=request.max_results,
                                       language=request.language, deps=deps)
    except NewsServiceError as error:
        return error_response(error)


# =========================================================
# STORED ARTICLES
# =========================================================
# GET /news/articles?target=KCR&page=1&page_size=20
# Newest first (unknown publication time last). Each article carries
# its analysis for THIS target only.

@router.get("/articles", response_model=NewsArticlesPage, responses=ERROR_RESPONSES)
def list_news_articles(
    target: str = Query(..., min_length=1, max_length=100, description="Leader or party, e.g. KCR"),
    published_from: Optional[datetime] = Query(None, description="ISO 8601 with time zone"),
    published_to: Optional[datetime] = Query(None, description="ISO 8601 with time zone"),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
):
    try:
        _require_aware(published_from, published_to)
        return news_service.list_articles(db, target=target, published_from=published_from,
                                          published_to=published_to, page=page, page_size=page_size)
    except NewsServiceError as error:
        return error_response(error)


# =========================================================
# ARTICLE FRAMING SUMMARY
# =========================================================
# GET /news/summary?target=KCR
# Counts of ARTICLES, never combined with YouTube comment counts.

@router.get("/summary", response_model=NewsSummaryOut, responses=ERROR_RESPONSES)
def news_summary(
    target: str = Query(..., min_length=1, max_length=100, description="Leader or party, e.g. KCR"),
    published_from: Optional[datetime] = Query(None, description="ISO 8601 with time zone"),
    published_to: Optional[datetime] = Query(None, description="ISO 8601 with time zone"),
    db: Session = Depends(get_db),
):
    try:
        _require_aware(published_from, published_to)
        return news_service.summarize_news(db, target=target, published_from=published_from,
                                           published_to=published_to)
    except NewsServiceError as error:
        return error_response(error)


def _require_aware(*values):
    for value in values:
        if value is not None and value.tzinfo is None:
            raise NewsServiceError("invalid_request",
                                   "Times must include a time zone, e.g. 2026-01-01T00:00:00Z.")
