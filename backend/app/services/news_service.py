"""
News orchestration for the /news endpoints (app/routers/news_router.py).

Kept apart from YouTube analytics: it reads and writes ONLY
news_articles and news_analyses, and its counts are counts of
ARTICLES, never mixed with comment counts.

Database safety
* Tables are never created here. Before any News query the tables
  are looked up (news_tables_ready); when they are missing the caller
  gets NewsServiceError("news_storage_unavailable") -> HTTP 503. The
  schema comes only from alembic/versions/0002_news_tables.py.

Connections
* fetch_news never holds a database connection, transaction or
  snapshot while waiting for GNews or running the sentiment model:
  the read-only readiness check is ended (rollback) and the session's
  connection returned to the pool (close) before the provider call.
  Storage then runs in a new, short transaction on the same session,
  which is committed, or rolled back on any error, and closed again.

Provider safety
* One GNews search per fetch (the client retries only on 429 and
  5xx), restricted to title + description, at most MAX_FETCH_RESULTS
  (10) articles.
* FetchCooldown: a thread-safe, per-target cooldown. A target can be
  fetched again only after NEWS_FETCH_COOLDOWN_SECONDS (default 900).
  While a fetch for a target is running, other fetches for the same
  target are refused at once (no queueing, no second provider call).
  The cooldown spaces out requests per target; the daily limits are
  the quota gate and the request budget below. A provider Retry-After
  longer than the cooldown is honoured.
  The state is in memory, per API process.
* ProviderQuotaGate: after GNews CONFIRMS its daily quota is used up,
  no target calls it until the reset (per API process).
* DailyRequestBudget: PoliVerse's own count of provider attempts per
  UTC day (NEWS_DAILY_REQUEST_BUDGET, default 50), retries included,
  so the process stops before the provider quota. Per API process and
  reset by a restart: not a durable or provider-wide limit.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import and_, func, inspect, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.news_crud import canonical_target, save_news_analysis, upsert_article
from app.news_models import NewsAnalysis, NewsArticle
from app.news_schemas import (
    MAX_FETCH_RESULTS,
    NewsAnalysisOut,
    NewsArticleOut,
    NewsArticlesPage,
    NewsFetchResponse,
    NewsSummaryOut,
)
from app.services.gnews_client import GNewsClient, GNewsError, bounded_retry_after
from app.services.news_analysis_service import ANALYSIS_SCOPE, analyze_article
from app.services.news_normalizer import ArticleRejected, normalize_gnews_article

logger = logging.getLogger("poliverse.news")

NEWS_TABLES = ("news_articles", "news_analyses")

COOLDOWN_ENV = "NEWS_FETCH_COOLDOWN_SECONDS"
DEFAULT_COOLDOWN_SECONDS = 900.0   # 15 minutes per target
MAX_COOLDOWN_SECONDS = 86400.0

BUDGET_ENV = "NEWS_DAILY_REQUEST_BUDGET"
DEFAULT_DAILY_REQUEST_BUDGET = 50   # half the GNews Free plan's 100 requests per day
MAX_DAILY_REQUEST_BUDGET = 100000
BUDGET_EXHAUSTED_MESSAGE = ("This server's daily news request budget is used up. "
                            "It resets at 00:00 UTC.")
BUDGET_DISABLED_MESSAGE = "News fetching is switched off on this server (daily request budget 0)."

# GNews query per canonical target (target_matcher keys). Quoted
# phrases; parties are tied to Telangana to avoid unrelated results.
# Mentions are still checked afterwards by the shared alias matcher.
SEARCH_QUERIES = {
    "kcr": '"KCR" OR "Chandrasekhar Rao"',
    "revanth reddy": '"Revanth Reddy"',
    "brs": '"BRS" AND Telangana',
    "congress": 'Congress AND Telangana',
    "bjp": 'BJP AND Telangana',
}

STORAGE_UNAVAILABLE_MESSAGE = (
    "News storage is not available: the News tables have not been created. "
    "They are created only by the approved database migration "
    "(alembic/versions/0002_news_tables.py, see docs/database.md); "
    "they are never created automatically."
)

SUMMARY_DEFINITIONS = {
    "articles": "Stored articles analysed for this target (within the date range, if given).",
    "articles_mentioning_target": "Articles whose title or description mentions the target.",
    "analyzed_mentioning_target": (
        "Articles that mention the target and have a sentiment or stance label: "
        "the base of the sentiment and stance counts."
    ),
    "not_analyzed": "Articles without sentiment and stance (e.g. not English). Never counted as Neutral.",
    "sentiment": "Sentiment of the article title and description (RoBERTa model), not public opinion.",
    "stance": "Keyword-rule stance toward the target; stance_rule_score is a rule weight, not a probability.",
}

SENTIMENT_KEYS = ("Positive", "Neutral", "Negative")
STANCE_KEYS = ("Support", "Oppose", "Neutral", "Uncertain", "No Political Stance")


# -----------------------------------------
# ERRORS
# -----------------------------------------

class NewsServiceError(Exception):
    """
    A safe error for the router. kind is a NewsError.error value;
    the message never contains URLs, keys or provider output.
    """

    def __init__(self, kind: str, message: str, *, retry_after_seconds: Optional[float] = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        # Always finite and bounded (or None): safe for JSON and headers.
        self.retry_after_seconds = bounded_retry_after(retry_after_seconds)


# GNewsError.kind -> (NewsError.error, message)
_PROVIDER_ERRORS = {
    "config": ("not_configured", "News is not configured on the server (GNEWS_API_KEY is not set)."),
    "auth": ("provider_auth", "The news provider refused the request (invalid API key or unverified account)."),
    "quota_exhausted": ("rate_limited", "The news provider's daily quota is used up. It resets at 00:00 UTC."),
    "forbidden": ("provider_auth", "The news provider refused the request without giving a reason. "
                                   "Check the news account and plan."),
    "rate_limited": ("rate_limited", "The news provider's request-rate limit was reached. Try again shortly."),
    "upstream": ("provider_unavailable", "The news provider is temporarily unavailable."),
    "timeout": ("provider_unavailable", "The news provider did not respond in time."),
    "network": ("provider_unavailable", "The news provider could not be reached."),
    "invalid_response": ("invalid_provider_response", "The news provider returned data that could not be read safely."),
    "invalid_request": ("invalid_request", "The news search could not be built for this target."),
}


def provider_error(error: GNewsError) -> NewsServiceError:
    kind, message = _PROVIDER_ERRORS.get(
        error.kind, ("provider_unavailable", "The news provider failed."))
    retry = error.retry_after if kind == "rate_limited" else None
    return NewsServiceError(kind, message, retry_after_seconds=retry)


def resolve_news_target(target: str) -> str:
    try:
        key = canonical_target(target)
    except ValueError:
        raise NewsServiceError(
            "invalid_request",
            "Unknown or ambiguous target. Use one of: KCR, Revanth Reddy, BRS, Congress, BJP.",
        ) from None
    if key not in SEARCH_QUERIES:  # a supported target without a news query
        raise NewsServiceError("invalid_request", "News is not available for this target.")
    return key


# -----------------------------------------
# DATABASE READINESS (never creates anything)
# -----------------------------------------

def news_tables_ready(db: Session) -> bool:
    try:
        inspector = inspect(db.connection())
        return all(inspector.has_table(name) for name in NEWS_TABLES)
    except (OperationalError, ProgrammingError):
        db.rollback()
        return False


def require_news_tables(db: Session) -> None:
    if not news_tables_ready(db):
        raise NewsServiceError("news_storage_unavailable", STORAGE_UNAVAILABLE_MESSAGE)


def release_connection(db: Session) -> None:
    """
    End the session's transaction (rollback: nothing was written) and
    return its connection to the pool. The session stays usable: the
    next statement starts a new transaction on a fresh checkout.
    """
    try:
        db.rollback()
    finally:
        db.close()


def _storage_failure(db: Session, error: Exception) -> NewsServiceError:
    """A database error during a News query (e.g. tables dropped meanwhile)."""
    db.rollback()
    logger.warning("News database error: %s", type(error).__name__)
    if not news_tables_ready(db):
        return NewsServiceError("news_storage_unavailable", STORAGE_UNAVAILABLE_MESSAGE)
    return NewsServiceError("news_storage_unavailable", "News storage could not be read. Try again later.")


# -----------------------------------------
# PER-TARGET COOLDOWN (thread-safe)
# -----------------------------------------

def cooldown_seconds_from_env(environ=None) -> float:
    raw = (environ if environ is not None else os.environ).get(COOLDOWN_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_COOLDOWN_SECONDS
    try:
        value = float(raw)
    except ValueError:
        value = -1.0
    if not (0.0 <= value <= MAX_COOLDOWN_SECONDS):  # also rejects NaN and infinity
        logger.warning("%s is invalid; using the default of %.0f seconds.", COOLDOWN_ENV, DEFAULT_COOLDOWN_SECONDS)
        return DEFAULT_COOLDOWN_SECONDS
    return value


class CooldownActive(Exception):
    def __init__(self, retry_after_seconds: float, in_progress: bool):
        super().__init__("cooldown")
        self.retry_after_seconds = retry_after_seconds
        self.in_progress = in_progress


class FetchCooldown:
    """
    reserve(key) -> token, or raises CooldownActive.
    finish(key, token, provider_called=..., retry_after=...) after the attempt.

    * Only one fetch per target at a time.
    * After an attempt that may have reached the provider (success or
      failure), the target waits `seconds` (or the provider's
      Retry-After, if longer).
    * An attempt that never reached the provider (missing key, bad
      request) releases the reservation without a cooldown.
    """

    def __init__(self, seconds: float = DEFAULT_COOLDOWN_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        if not (0.0 <= float(seconds) <= MAX_COOLDOWN_SECONDS):
            raise ValueError(f"cooldown must be within 0..{MAX_COOLDOWN_SECONDS:.0f} seconds")
        self.seconds = float(seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._in_flight: dict[str, object] = {}
        self._ready_at: dict[str, float] = {}

    def reserve(self, key: str) -> object:
        with self._lock:
            now = self._clock()
            if key in self._in_flight:
                raise CooldownActive(max(self.seconds, 1.0), in_progress=True)
            ready_at = self._ready_at.get(key, 0.0)
            if now < ready_at:
                raise CooldownActive(ready_at - now, in_progress=False)
            token = object()
            self._in_flight[key] = token
            return token

    def finish(self, key: str, token: object, *, provider_called: bool,
               retry_after: Optional[float] = None) -> None:
        with self._lock:
            if self._in_flight.get(key) is not token:
                return
            del self._in_flight[key]
            if provider_called:
                wait = self.seconds
                retry_after = bounded_retry_after(retry_after)
                if retry_after is not None and retry_after > wait:
                    wait = min(retry_after, MAX_COOLDOWN_SECONDS)
                self._ready_at[key] = self._clock() + wait

    def remaining(self, key: str) -> float:
        with self._lock:
            return max(0.0, self._ready_at.get(key, 0.0) - self._clock())


class ProviderQuotaGate:
    """
    Process-local, provider-wide stop after a CONFIRMED daily-quota
    exhaustion (GNews 403 "daily quota ... used up"). While closed, no
    target calls the provider; every fetch is answered 429 rate_limited
    with the time left. Ordinary 429 request-rate limits do NOT close
    it (they keep the per-target cooldown).

    * Stores only a deadline on the injectable monotonic clock: never the
      API key or provider text.
    * Waits are clamped to MAX_COOLDOWN_SECONDS (24 h); a later block can
      only extend the deadline, never shorten it.
    * check() is the admission point. fetch_news calls it immediately
      before EVERY transport attempt, retries included (GNewsClient's
      before_attempt hook), with no sleep or I/O between check() and the
      attempt. So no attempt is admitted after close() has returned.
      An attempt admitted just before close() (at most one per target,
      because of the per-target reservation) is already on its way and
      may still reach the provider: that is the remaining window.
    * Process-local: other worker processes keep their own gate.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._closed_until = 0.0

    def close(self, seconds: Optional[float]) -> float:
        """Close for `seconds` (bounded; default cooldown if unknown). Returns the wait applied."""
        wait = bounded_retry_after(seconds)
        if wait is None or wait < 1.0:
            wait = DEFAULT_COOLDOWN_SECONDS
        wait = min(wait, MAX_COOLDOWN_SECONDS)
        with self._lock:
            self._closed_until = max(self._closed_until, self._clock() + wait)
        return wait

    def remaining(self) -> float:
        with self._lock:
            return max(0.0, self._closed_until - self._clock())

    def check(self) -> None:
        """Raise NewsServiceError(rate_limited) while closed; never calls the provider."""
        left = self.remaining()
        if left > 0:
            raise NewsServiceError("rate_limited", _PROVIDER_ERRORS["quota_exhausted"][1],
                                   retry_after_seconds=left)


class DailyRequestBudget:
    """
    Process-local cap on GNews request ATTEMPTS per UTC calendar day.

    Distinct from the other two limits:
    * FetchCooldown: per target, time-based.
    * ProviderQuotaGate: closes only after GNews CONFIRMS its quota is
      used up (403), for every target.
    * DailyRequestBudget (this): PoliVerse's own conservative count,
      so the process stops BEFORE the provider quota is reached.

    * acquire() is called right before every transport attempt, retries
      included (fetch_news's admission hook, after the quota gate). The
      check and the increment happen under one lock, so concurrent
      fetches in this process can never admit more than `limit`
      attempts per UTC day.
    * The day is the UTC date of the injectable clock (naive datetimes
      are taken as UTC). The count resets when the UTC date moves
      FORWARD; a clock that jumps back never resets it.
    * limit 0 disables provider requests altogether (503 not_configured).
    * NOT durable and NOT provider-wide: the count lives in this process
      only. Restarting the API resets it to 0, and every worker process
      (or other program using the same key) has its own count. It does
      not replace the provider's own daily quota.
    """

    def __init__(self, limit: int = DEFAULT_DAILY_REQUEST_BUDGET,
                 utc_now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        if isinstance(limit, bool) or not isinstance(limit, int) or not (0 <= limit <= MAX_DAILY_REQUEST_BUDGET):
            raise ValueError(f"the daily request budget must be an integer within 0..{MAX_DAILY_REQUEST_BUDGET}")
        self.limit = limit
        self._utc_now = utc_now
        self._lock = threading.Lock()
        self._day: Optional[date] = None
        self._used = 0
        self._exhaustion_logged_for: Optional[date] = None

    def _now(self) -> datetime:
        now = self._utc_now()
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)

    def _roll(self, now: datetime) -> None:
        today = now.date()
        if self._day is None or today > self._day:
            self._day, self._used = today, 0

    def acquire(self) -> None:
        """Count one attempt, or raise NewsServiceError without counting."""
        if self.limit == 0:
            raise NewsServiceError("not_configured", BUDGET_DISABLED_MESSAGE)
        with self._lock:
            now = self._now()
            self._roll(now)
            if self._used >= self.limit:
                if self._exhaustion_logged_for != self._day:
                    self._exhaustion_logged_for = self._day
                    logger.warning("News daily request budget used up (%d provider attempts today, UTC); "
                                   "fetches are refused in this process until 00:00 UTC.", self.limit)
                raise NewsServiceError("rate_limited", BUDGET_EXHAUSTED_MESSAGE,
                                       retry_after_seconds=seconds_until_utc_midnight(now))
            self._used += 1

    def used(self) -> int:
        """Attempts counted today (UTC)."""
        with self._lock:
            self._roll(self._now())
            return self._used

    def remaining(self) -> int:
        with self._lock:
            self._roll(self._now())
            return max(0, self.limit - self._used)


def seconds_until_utc_midnight(now: datetime) -> float:
    """Seconds from `now` (aware or naive UTC) to the next 00:00 UTC; at least 1."""
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    return max(1.0, (midnight - now).total_seconds())


def daily_request_budget_from_env(environ=None) -> int:
    raw = (environ if environ is not None else os.environ).get(BUDGET_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_DAILY_REQUEST_BUDGET
    text = str(raw).strip()
    if text.isascii() and text.isdigit() and int(text) <= MAX_DAILY_REQUEST_BUDGET:
        return int(text)
    logger.warning("%s is invalid; using the default of %d requests per UTC day.",
                   BUDGET_ENV, DEFAULT_DAILY_REQUEST_BUDGET)
    return DEFAULT_DAILY_REQUEST_BUDGET


_cooldown: Optional[FetchCooldown] = None
_cooldown_lock = threading.Lock()
_quota_gate: Optional[ProviderQuotaGate] = None
_request_budget: Optional[DailyRequestBudget] = None


def get_fetch_cooldown() -> FetchCooldown:
    """The process-wide cooldown (configured from the environment once)."""
    global _cooldown
    with _cooldown_lock:
        if _cooldown is None:
            _cooldown = FetchCooldown(cooldown_seconds_from_env())
        return _cooldown


def get_provider_quota_gate() -> ProviderQuotaGate:
    """The process-wide daily-quota gate."""
    global _quota_gate
    with _cooldown_lock:
        if _quota_gate is None:
            _quota_gate = ProviderQuotaGate()
        return _quota_gate


def get_daily_request_budget() -> DailyRequestBudget:
    """The process-wide request budget (configured from the environment once)."""
    global _request_budget
    with _cooldown_lock:
        if _request_budget is None:
            _request_budget = DailyRequestBudget(daily_request_budget_from_env())
        return _request_budget


# -----------------------------------------
# FETCH
# -----------------------------------------

@dataclass
class FetchDependencies:
    client_factory: Callable[[], GNewsClient]
    cooldown: FetchCooldown
    sentiment_fn: Optional[Callable[[str], dict]] = None   # None: RoBERTa (lazy)
    quota_gate: ProviderQuotaGate = field(default_factory=get_provider_quota_gate)
    request_budget: DailyRequestBudget = field(default_factory=get_daily_request_budget)


def default_client_factory() -> GNewsClient:
    return GNewsClient()


def fetch_news(db: Session, *, target: str, max_results: int, language: str,
               deps: FetchDependencies) -> NewsFetchResponse:
    key = resolve_news_target(target)
    if language != "en":
        raise NewsServiceError("invalid_request", "Only English (en) is supported.")
    max_results = max(1, min(int(max_results), MAX_FETCH_RESULTS))
    try:
        require_news_tables(db)  # before reserving: a 503 never starts a cooldown
    finally:
        release_connection(db)   # no connection is held during GNews or the model

    try:
        token = deps.cooldown.reserve(key)
    except CooldownActive as active:
        message = (
            "A news fetch for this target is already running."
            if active.in_progress else
            "News for this target was fetched recently. Stored articles are available now."
        )
        raise NewsServiceError("cooldown", message,
                               retry_after_seconds=round(active.retry_after_seconds, 1)) from None

    search = {"lang": "en", "max_results": max_results, "sortby": "publishedAt",
              "search_in": ("title", "description")}
    attempts = 0
    retry_after = None

    def admit() -> None:
        """
        Right before each provider attempt, retries included: the quota gate
        (raises while the confirmed quota is used up), then the daily request
        budget (counts the attempt, or raises without counting).
        """
        nonlocal attempts
        deps.quota_gate.check()
        deps.request_budget.acquire()
        attempts += 1

    try:
        try:
            client = deps.client_factory()                     # missing key: no request
            GNewsClient.build_params(SEARCH_QUERIES[key], **search)  # bad params: no request
            # every attempt (retries too) is admitted by the quota gate first
            result = client.search(SEARCH_QUERIES[key], before_attempt=admit, **search)
        except GNewsError as error:
            retry_after = error.retry_after
            if error.kind == "quota_exhausted":                # confirmed: stop every target
                retry_after = deps.quota_gate.close(error.retry_after)
                logger.warning("GNews reported its daily quota used up; provider calls stop in this "
                               "process for %.0f s.", retry_after)
            raise provider_error(error) from None
        prepared, rejected = _prepare(key, result, deps)   # model work: no DB connection
        return _store(db, key, prepared, received=len(result.articles) + result.rejected,
                      rejected=rejected)
    finally:
        # a cooldown only if at least one attempt was admitted (so may have used quota)
        deps.cooldown.finish(key, token, provider_called=attempts > 0, retry_after=retry_after)


def _prepare(key: str, result, deps: FetchDependencies):
    """Normalise and analyse every article WITHOUT touching the database."""
    prepared, rejected = [], result.rejected
    for item in result.articles[:MAX_FETCH_RESULTS]:
        try:
            article = normalize_gnews_article(item, requested_language="en")
        except ArticleRejected:
            rejected += 1
            continue
        try:
            analysis = analyze_article(article.title, article.description, article.language, key,
                                       sentiment_fn=deps.sentiment_fn)
        except Exception as error:  # a model failure must not lose the article
            logger.warning("News analysis failed: %s", type(error).__name__)
            analysis = None
        prepared.append((article, analysis))
    return prepared, rejected


def _store(db: Session, key: str, prepared, *, received: int, rejected: int) -> NewsFetchResponse:
    """One short transaction: commit, or roll back on any error; always release."""
    created = updated = analyzed = not_analyzed = 0
    try:
        for article, analysis in prepared:
            row, is_new = upsert_article(db, article)
            created += int(is_new)
            updated += int(not is_new)
            if analysis is None:
                not_analyzed += 1
                continue
            kwargs = analysis.as_save_kwargs()
            kwargs.pop("target")
            save_news_analysis(db, article_id=row.id, target=key, **kwargs)
            if analysis.sentiment is None and analysis.stance is None:
                not_analyzed += 1
            else:
                analyzed += 1
        db.commit()
    except (OperationalError, ProgrammingError) as error:
        raise _storage_failure(db, error) from None
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    return NewsFetchResponse(target=key, received=received, rejected=rejected, created=created,
                             updated=updated, analyzed=analyzed, not_analyzed=not_analyzed,
                             scope=ANALYSIS_SCOPE)


# -----------------------------------------
# READ
# -----------------------------------------

def _filters(key: str, published_from: Optional[datetime], published_to: Optional[datetime]):
    conditions = [NewsAnalysis.target == key]
    if published_from is not None:
        conditions.append(NewsArticle.published_at >= published_from)
    if published_to is not None:
        conditions.append(NewsArticle.published_at <= published_to)
    return and_(*conditions)


def _check_range(published_from, published_to):
    if published_from and published_to and published_from > published_to:
        raise NewsServiceError("invalid_request", "published_from must not be after published_to.")


def article_out(row: NewsArticle, analysis: Optional[NewsAnalysis]) -> NewsArticleOut:
    """Explicit mapping: the analysis for THIS target (stance_confidence -> stance_rule_score)."""
    data = NewsArticleOut.model_validate(row, from_attributes=True).model_dump()
    data["analysis"] = NewsAnalysisOut.model_validate(analysis) if analysis is not None else None
    return NewsArticleOut.model_validate(data)


def list_articles(db: Session, *, target: str, published_from=None, published_to=None,
                  page: int = 1, page_size: int = 20) -> NewsArticlesPage:
    key = resolve_news_target(target)
    _check_range(published_from, published_to)
    require_news_tables(db)
    where = _filters(key, published_from, published_to)
    try:
        total = db.execute(
            select(func.count()).select_from(NewsArticle).join(NewsAnalysis).where(where)
        ).scalar_one()
        rows = db.execute(
            select(NewsArticle, NewsAnalysis)
            .join(NewsAnalysis, NewsAnalysis.article_id == NewsArticle.id)
            .where(where)
            .order_by(NewsArticle.published_at.desc().nulls_last(), NewsArticle.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    except (OperationalError, ProgrammingError) as error:
        raise _storage_failure(db, error) from None
    return NewsArticlesPage(target=key, page=page, page_size=page_size, total=total,
                            articles=[article_out(article, analysis) for article, analysis in rows])


def summarize_news(db: Session, *, target: str, published_from=None, published_to=None) -> NewsSummaryOut:
    key = resolve_news_target(target)
    _check_range(published_from, published_to)
    require_news_tables(db)
    try:
        rows = db.execute(
            select(NewsAnalysis.target_mentioned, NewsAnalysis.sentiment, NewsAnalysis.stance)
            .join(NewsArticle, NewsAnalysis.article_id == NewsArticle.id)
            .where(_filters(key, published_from, published_to))
        ).all()
    except (OperationalError, ProgrammingError) as error:
        raise _storage_failure(db, error) from None

    sentiment = {label: 0 for label in SENTIMENT_KEYS}
    stance = {label: 0 for label in STANCE_KEYS}
    mentioning = analysed_mentioning = not_analysed = 0
    for mentioned, sentiment_label, stance_label in rows:
        has_label = sentiment_label in sentiment or stance_label in stance
        if not has_label:
            not_analysed += 1
        if not mentioned:
            continue
        mentioning += 1
        if not has_label:
            continue
        analysed_mentioning += 1
        if sentiment_label in sentiment:
            sentiment[sentiment_label] += 1
        if stance_label in stance:
            stance[stance_label] += 1

    return NewsSummaryOut(target=key, articles=len(rows), articles_mentioning_target=mentioning,
                          analyzed_mentioning_target=analysed_mentioning, not_analyzed=not_analysed,
                          sentiment=sentiment, stance=stance, scope=ANALYSIS_SCOPE,
                          definitions=SUMMARY_DEFINITIONS)
