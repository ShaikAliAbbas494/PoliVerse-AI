"""
GNews search client (Phase 2, isolated: not used by the running API yet).

Safety properties (tested in tests/test_news_core.py, all offline):

* Fixed host and endpoint: https://gnews.io/api/v4/search. Nothing
  else is ever requested; article URLs are never fetched.
* The API key comes only from the GNEWS_API_KEY environment variable
  (or an explicit argument in tests) and is sent ONLY in the
  `X-Api-Key` request header, as GNews recommends for servers
  (docs.gnews.io/authentication). It is never put in the URL, never
  logged, never put in an exception; every message that leaves this
  module is still passed through redact().
* Request parameters follow docs.gnews.io/endpoints/search-endpoint:
  q (at most 200 characters, checked against the documented query
  syntax before any request), lang, country, max (at most 10, the
  Free-plan limit), in, from, to, sortby.
* Bounded connect and read timeouts, and a hard cap on the response
  size.
* Errors follow docs.gnews.io/error-handling:
    400 bad parameters, or a missing/malformed key  -> invalid_request / auth
    401 key matches no account                       -> auth
    403 daily quota used up (resets 00:00 UTC)      -> quota_exhausted
    403 account e-mail not verified                 -> auth
    403 with no recognisable reason (empty, HTML,   -> forbidden
        other text): never assumed to be the quota
    429 too many requests per second                -> rate_limited
    5xx temporary provider problem                  -> upstream
* Limited retries, only for HTTP 429 and 5xx, with backoff. Retry-After
  is honoured up to a cap; a longer wait is reported, not slept.
  400/401/403 (bad key, quota used up) are never retried. Timeouts and
  connection errors are NOT retried: the request may already have used
  quota.
* The provider response is validated (Pydantic). Malformed articles
  are dropped and counted; a malformed envelope is an error. The
  article body ("content") is never kept.

Uses only the standard library (http.client), no new dependency.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import os
import re
import socket
import ssl
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

logger = logging.getLogger(__name__)

GNEWS_HOST = "gnews.io"
GNEWS_SEARCH_PATH = "/api/v4/search"
API_KEY_ENV = "GNEWS_API_KEY"

DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_READ_TIMEOUT = 10.0
MAX_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2          # so at most 3 attempts in total
MAX_RETRIES_LIMIT = 3
BACKOFF_SECONDS = (1.0, 2.0, 4.0)
MAX_RETRY_AFTER = 10.0           # longer waits are reported, not slept
# Largest Retry-After ever reported or stored (24 h). Larger finite values
# are clamped to it; NaN, infinities, negatives and non-numbers count as
# "not given" (None). Keeps math.ceil(), JSON and headers safe.
MAX_REPORTED_RETRY_AFTER = 86400.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

API_KEY_HEADER = "X-Api-Key"

MAX_QUERY_LENGTH = 200
# GNews: "max ... up to 100 on paid plans, 10 on the Free plan". This
# project runs on the Free plan, so never ask for more than 10.
FREE_PLAN_MAX_RESULTS = 10
MAX_RESULTS_LIMIT = FREE_PLAN_MAX_RESULTS
QUERY_OPERATORS = ("AND", "OR", "NOT")
MAX_ERROR_BODY_CHARS = 2000      # provider error text read for classification only
SORT_OPTIONS = ("publishedAt", "relevance")
SEARCH_IN_OPTIONS = ("title", "description", "content")

_LANG = re.compile(r"^[a-z]{2}$")
_COUNTRY = re.compile(r"^[a-z]{2}$")
_ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
_APIKEY_PARAM = re.compile(r"(?i)(api[_-]?key=)[^&\s#\"']+")
_APIKEY_HEADER = re.compile(r"(?i)(x-api-key['\"]?\s*[:=]\s*['\"]?)[^\s,'\"}]+")
_REDACTED = "[REDACTED]"


# -----------------------------------------
# ERRORS
# -----------------------------------------

class GNewsError(Exception):
    """
    A safe, already-redacted error. `kind` is one of:
    config, invalid_request, auth, quota_exhausted, forbidden,
    rate_limited, upstream, timeout, network, invalid_response.
    """

    def __init__(self, kind: str, message: str, *, status: Optional[int] = None,
                 retry_after: Optional[float] = None, api_key: Optional[str] = None):
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        super().__init__(redact(message, api_key))

    def __repr__(self) -> str:
        return f"GNewsError(kind={self.kind!r}, status={self.status!r}, message={str(self)!r})"


def redact(text, api_key: Optional[str] = None) -> str:
    """Remove the API key (literally, as an apikey= parameter and as an X-Api-Key header)."""
    value = "" if text is None else str(text)
    for secret in {api_key, os.environ.get(API_KEY_ENV)}:
        if secret and len(secret) >= 4:
            value = value.replace(secret, _REDACTED)
    value = _APIKEY_HEADER.sub(r"\1" + _REDACTED, value)
    return _APIKEY_PARAM.sub(r"\1" + _REDACTED, value)


def query_syntax_problem(query: str) -> Optional[str]:
    """
    Why a query breaks the documented GNews syntax (docs.gnews.io/query-syntax),
    or None. Checked before any request so a bad query never spends quota:
    quotes and parentheses must be balanced, and outside quotes every word
    is letters/digits only or one of the operators AND, OR, NOT.
    """
    if query.count('"') % 2:
        return "unbalanced quotes"
    depth = 0
    outside = []
    for index, part in enumerate(query.split('"')):
        if index % 2:                       # inside quotes: a phrase
            if not part.strip():
                return "empty quoted phrase"
            continue
        for ch in part:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    return "unbalanced parentheses"
        outside.append(part.replace("(", " ").replace(")", " "))
    if depth:
        return "unbalanced parentheses"
    for word in " ".join(outside).split():
        if word in QUERY_OPERATORS:
            continue
        if not all(ch.isalnum() or unicodedata.category(ch).startswith("M") for ch in word):
            return "a word with a character other than a letter or digit must be quoted"
    return None


def _error_text(body: bytes) -> str:
    """Lower-cased provider error text, for classification only (never shown or logged)."""
    try:
        document = json.loads(body[:MAX_RESPONSE_BYTES].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ""
    errors = document.get("errors") if isinstance(document, dict) else None
    if isinstance(errors, dict):
        errors = list(errors.values())
    if not isinstance(errors, list):
        return ""
    return " ".join(str(item) for item in errors)[:MAX_ERROR_BODY_CHARS].lower()


def seconds_until_quota_reset(now: datetime, hour: int = 0, minute: int = 0) -> float:
    """
    Seconds until the next HH:MM UTC (GNews documents the daily reset at
    00:00 UTC). A naive datetime is taken as UTC, never as local time.
    """
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    reset = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if reset <= now:
        reset += timedelta(days=1)
    return max(1.0, (reset - now).total_seconds())


# "The quota resets at 00:00 UTC." (docs.gnews.io/error-handling)
_RESET_AT = re.compile(r"resets?\s+at\s+(\d{1,2}):(\d{2})\s*utc")


def quota_reset_seconds(text: str, now: datetime, retry_after: Optional[float] = None) -> float:
    """
    Wait until the daily quota resets, from the provider's own answer
    where possible: a usable Retry-After header, else the "resets at
    HH:MM UTC" time in its message, else the documented 00:00 UTC.
    Malformed times fall back to 00:00 UTC. Always 1 s .. 24 h.
    """
    header = bounded_retry_after(retry_after)
    if header is not None and header >= 1:
        return min(header, MAX_REPORTED_RETRY_AFTER)
    hour, minute = 0, 0
    match = _RESET_AT.search(text or "")
    if match and int(match.group(1)) <= 23 and int(match.group(2)) <= 59:
        hour, minute = int(match.group(1)), int(match.group(2))
    return min(seconds_until_quota_reset(now, hour, minute), MAX_REPORTED_RETRY_AFTER)


# -----------------------------------------
# PROVIDER RESPONSE MODELS
# -----------------------------------------

class GNewsSource(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: Optional[str] = Field(default=None, max_length=500)
    url: Optional[str] = Field(default=None, max_length=4096)


class GNewsArticle(BaseModel):
    """One provider article. `content` (the body) is ignored on purpose."""

    model_config = ConfigDict(extra="ignore")

    id: Optional[str] = Field(default=None, max_length=255)
    title: str = Field(min_length=1, max_length=2000)
    description: Optional[str] = Field(default=None, max_length=10000)
    url: str = Field(min_length=1, max_length=4096)
    publishedAt: Optional[str] = Field(default=None, max_length=64)
    lang: Optional[str] = Field(default=None, max_length=10)
    source: Optional[GNewsSource] = None

    @field_validator("id", mode="before")
    @classmethod
    def _id_as_text(cls, value):
        return None if value is None else str(value)


class GNewsSearchResult(BaseModel):
    total_articles: int = Field(ge=0)
    articles: list[GNewsArticle]
    rejected: int = Field(ge=0, description="Malformed provider articles that were dropped.")
    requested_language: str


@dataclass
class TransportResponse:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""


# Transport(host, path_and_query, connect_timeout, read_timeout, max_bytes, headers)
# The path never contains the key; it travels only in headers[API_KEY_HEADER].
Transport = Callable[[str, str, float, float, int, dict], TransportResponse]


def https_transport(host: str, path: str, connect_timeout: float,
                    read_timeout: float, max_bytes: int, headers: dict) -> TransportResponse:
    """Real HTTPS GET with separate connect / read timeouts and a size cap."""
    connection = http.client.HTTPSConnection(
        host, 443, timeout=connect_timeout, context=ssl.create_default_context()
    )
    try:
        connection.connect()
        connection.sock.settimeout(read_timeout)
        connection.request("GET", path, headers={
            "Accept": "application/json",
            "User-Agent": "PoliVerseAI-NewsClient/1.0",
            **headers,
        })
        response = connection.getresponse()
        body = response.read(max_bytes + 1)
        headers = {k.lower(): v for k, v in response.getheaders()}
        return TransportResponse(response.status, headers, body)
    finally:
        connection.close()


# -----------------------------------------
# CLIENT
# -----------------------------------------

class GNewsClient:

    def __init__(self, api_key: Optional[str] = None, *,
                 transport: Optional[Transport] = None,
                 connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
                 read_timeout: float = DEFAULT_READ_TIMEOUT,
                 max_retries: int = DEFAULT_MAX_RETRIES,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        key = api_key if api_key is not None else os.environ.get(API_KEY_ENV, "")
        key = (key or "").strip()
        if not key:
            raise GNewsError("config", f"{API_KEY_ENV} is not set.")
        # printable ASCII only: the key goes into an HTTP header (no CR/LF injection)
        if len(key) > 256 or not all(33 <= ord(ch) <= 126 for ch in key):
            raise GNewsError("config", f"{API_KEY_ENV} has an invalid format.", api_key=key)
        for name, value in (("connect_timeout", connect_timeout), ("read_timeout", read_timeout)):
            if not (0 < float(value) <= MAX_TIMEOUT):
                raise ValueError(f"{name} must be in (0, {MAX_TIMEOUT}] seconds")
        if not (0 <= int(max_retries) <= MAX_RETRIES_LIMIT):
            raise ValueError(f"max_retries must be in 0..{MAX_RETRIES_LIMIT}")

        self._api_key = key
        self._transport = transport or https_transport
        self.connect_timeout = float(connect_timeout)
        self.read_timeout = float(read_timeout)
        self.max_retries = int(max_retries)
        self._sleep = sleep
        self._clock = clock

    def __repr__(self) -> str:  # never show the key
        return (f"GNewsClient(host={GNEWS_HOST!r}, connect_timeout={self.connect_timeout}, "
                f"read_timeout={self.read_timeout}, max_retries={self.max_retries})")

    # ---------- request building ----------

    @staticmethod
    def build_params(query: str, *, lang: str = "en", country: Optional[str] = None,
                     max_results: int = 10, sortby: str = "publishedAt",
                     search_in: Optional[tuple] = None, from_time: Optional[str] = None,
                     to_time: Optional[str] = None) -> dict:
        """Validated query parameters, WITHOUT the API key."""
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in (query or "")):
            raise GNewsError("invalid_request", f"The search query must be at most {MAX_QUERY_LENGTH} printable characters.")
        q = " ".join((query or "").split())          # single spaces between words and operators
        if not q:
            raise GNewsError("invalid_request", "A search query is required.")
        if len(q) > MAX_QUERY_LENGTH:
            raise GNewsError("invalid_request", f"The search query must be at most {MAX_QUERY_LENGTH} printable characters.")
        problem = query_syntax_problem(q)
        if problem:
            raise GNewsError("invalid_request", f"The search query has a syntax error ({problem}).")
        if not _LANG.match(lang or ""):
            raise GNewsError("invalid_request", "lang must be a two-letter language code.")
        if country is not None and not _COUNTRY.match(country):
            raise GNewsError("invalid_request", "country must be a two-letter country code.")
        if isinstance(max_results, bool) or not isinstance(max_results, int) or not (1 <= max_results <= MAX_RESULTS_LIMIT):
            raise GNewsError("invalid_request", f"max_results must be 1..{MAX_RESULTS_LIMIT}.")
        if sortby not in SORT_OPTIONS:
            raise GNewsError("invalid_request", f"sortby must be one of {SORT_OPTIONS}.")
        params = {"q": q, "lang": lang, "max": str(max_results), "sortby": sortby}
        if country:
            params["country"] = country
        if search_in:
            if any(part not in SEARCH_IN_OPTIONS for part in search_in):
                raise GNewsError("invalid_request", f"search_in must use {SEARCH_IN_OPTIONS}.")
            params["in"] = ",".join(search_in)
        for name, value in (("from", from_time), ("to", to_time)):
            if value is not None:
                if not _ISO_TIME.match(value):
                    raise GNewsError("invalid_request", f"{name} must be UTC ISO 8601, e.g. 2026-01-01T00:00:00Z.")
                params[name] = value
        return params

    # ---------- search ----------

    def search(self, query: str, *, before_attempt: Optional[Callable[[], None]] = None,
               **options) -> GNewsSearchResult:
        """
        before_attempt() runs immediately before EVERY transport attempt,
        retries included, with no sleep or I/O in between; if it raises,
        that attempt is not sent (used for the provider-wide quota gate).
        """
        params = self.build_params(query, **options)
        path = GNEWS_SEARCH_PATH + "?" + urlencode(params)      # never contains the key
        headers = {API_KEY_HEADER: self._api_key}
        safe = f"GNews search lang={params['lang']} max={params['max']}"  # what may be logged

        attempt = 0
        while True:
            attempt += 1
            if before_attempt is not None:
                before_attempt()                                 # may refuse: nothing is sent
            try:
                response = self._transport(GNEWS_HOST, path, self.connect_timeout,
                                           self.read_timeout, MAX_RESPONSE_BYTES, headers)
            except (socket.timeout, TimeoutError):
                logger.warning("%s: timed out (attempt %d)", safe, attempt)
                raise GNewsError("timeout", "GNews did not respond in time.") from None
            except (OSError, http.client.HTTPException, ssl.SSLError) as error:
                logger.warning("%s: network error %s (attempt %d)", safe, type(error).__name__, attempt)
                raise GNewsError("network", f"Could not reach GNews ({type(error).__name__}).",
                                 api_key=self._api_key) from None

            status = int(response.status)
            logger.info("%s: HTTP %d (attempt %d)", safe, status, attempt)

            if status == 200:
                return self._parse(response, params["lang"])

            retryable = status == 429 or 500 <= status <= 599
            retry_after = _retry_after(response.headers)
            if retryable and attempt <= self.max_retries:
                wait = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                if retry_after is not None:
                    if retry_after > MAX_RETRY_AFTER:
                        raise self._status_error(status, retry_after, response.body)
                    wait = max(wait, retry_after)
                self._sleep(wait)
                continue
            raise self._status_error(status, retry_after, response.body)

    def _status_error(self, status: int, retry_after: Optional[float], body: bytes = b"") -> GNewsError:
        if status == 429:
            # Too many requests per SECOND (1/s on the Free plan), not the daily quota.
            return GNewsError("rate_limited", "GNews request-rate limit reached; try again shortly.",
                              status=status, retry_after=retry_after)
        text = _error_text(body) if status in (400, 403) else ""
        if status == 403:
            # GNews documents two 403s; anything else is NOT assumed to be the quota.
            quota, unverified = "quota" in text, "verif" in text
            if unverified and not quota:
                return GNewsError("auth", "GNews refused the request: the account is not verified.",
                                  status=status)
            if quota and not unverified:
                reset = quota_reset_seconds(text, self._clock(), retry_after)
                return GNewsError("quota_exhausted", "The GNews daily quota is used up.",
                                  status=status, retry_after=reset)
            return GNewsError("forbidden", "GNews refused the request (HTTP 403) without a recognisable reason.",
                              status=status)
        if status == 401:
            return GNewsError("auth", "GNews refused the API key (it matches no account).", status=status)
        if status == 400:
            if "api key" in text or "apikey" in text:
                # GNews answers 400 (not 401) for a missing or malformed key.
                return GNewsError("auth", "GNews refused the API key (missing or malformed).", status=status)
            return GNewsError("invalid_request", "GNews rejected the search parameters.", status=status)
        if 500 <= status <= 599:
            return GNewsError("upstream", "GNews is temporarily unavailable.", status=status,
                              retry_after=retry_after)
        return GNewsError("upstream", f"Unexpected GNews response (HTTP {status}).", status=status)

    def _parse(self, response: TransportResponse, lang: str) -> GNewsSearchResult:
        if len(response.body) > MAX_RESPONSE_BYTES:
            raise GNewsError("invalid_response", "GNews response is too large.")
        content_type = str(response.headers.get("content-type", "")).lower()
        if content_type and "json" not in content_type:
            raise GNewsError("invalid_response", "GNews did not return JSON.")
        try:
            document = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise GNewsError("invalid_response", "GNews returned malformed JSON.") from None
        if not isinstance(document, dict) or not isinstance(document.get("articles"), list):
            raise GNewsError("invalid_response", "GNews response has no article list.")
        total = document.get("totalArticles", 0)
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise GNewsError("invalid_response", "GNews totalArticles is invalid.")

        articles, rejected = [], 0
        for item in document["articles"]:
            try:
                articles.append(GNewsArticle.model_validate(item))
            except ValidationError:
                rejected += 1
        return GNewsSearchResult(total_articles=total, articles=articles,
                                 rejected=rejected, requested_language=lang)


def bounded_retry_after(value) -> Optional[float]:
    """
    A safe Retry-After in seconds: finite, 0..MAX_REPORTED_RETRY_AFTER,
    or None. Accepts numbers or numeric text ("120", "1.5"); HTTP-date
    values, NaN, +/-infinity, negatives and garbage give None.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, MAX_REPORTED_RETRY_AFTER)


def _retry_after(headers: dict) -> Optional[float]:
    return bounded_retry_after((headers or {}).get("retry-after"))
