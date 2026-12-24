"""
YouTube Data API failures, as safe application errors.

app/services/youtube_service.py turns googleapiclient and transport
errors into the exceptions below; app/routers/youtube_router.py turns
them into HTTP responses. This module imports nothing from Google, so
the router and the tests can use it without building an API client.

Every exception carries only:
* a fixed, user-safe message (never YouTube's own wording),
* the HTTP status and optional Retry-After the API should answer with,
* the upstream HTTP status and YouTube reason codes, filtered to plain
  identifiers, for logging.
Never the API key, the request URL or the upstream response body.

HTTP status mapping:

  YouTubeNotConfigured      503  API key missing or still the placeholder
  YouTubeAuthFailed         503  key invalid, expired, revoked or restricted
  YouTubeQuotaExceeded      503  daily quota used up (never retried)
  YouTubeRateLimited        503  short-term rate limit, Retry-After: 60
  YouTubeCommentsDisabled   422  comments are turned off for the video
  YouTubeCommentsForbidden  422  comments not accessible (private, restricted)
  YouTubeVideoNotFound      404  video unavailable or deleted
  YouTubeUnavailable        503  YouTube 5xx after retries, Retry-After: 60
  YouTubeTimeout            504  no answer in time after retries
  YouTubeConnectionFailed   503  connection / TLS / DNS failure after retries
  YouTubeUpstreamError      502  any other YouTube error
"""

import json
import re
from typing import FrozenSet, Iterable, Optional


class YouTubeServiceError(Exception):
    """Base class: a YouTube API call failed for a known, external reason."""

    status_code = 502
    public_message = "YouTube returned an unexpected error. Please try again later."
    retry_after: Optional[int] = None

    def __init__(self, *, upstream_status: Optional[int] = None,
                 reasons: Iterable[str] = (), transport_error: Optional[str] = None):
        super().__init__(self.public_message)
        self.upstream_status = upstream_status
        self.reasons = safe_reasons(reasons)
        # Only the exception class name (e.g. "ConnectionResetError").
        self.transport_error = transport_error

    @property
    def headers(self) -> Optional[dict]:
        if self.retry_after is None:
            return None
        return {"Retry-After": str(self.retry_after)}


class YouTubeNotConfigured(YouTubeServiceError):
    status_code = 503
    public_message = ("YouTube analysis is not configured on the server. "
                      "Please contact the administrator.")


class YouTubeAuthFailed(YouTubeServiceError):
    status_code = 503
    public_message = ("The server's YouTube API key was rejected. "
                      "Please contact the administrator.")


class YouTubeQuotaExceeded(YouTubeServiceError):
    status_code = 503
    public_message = ("The daily YouTube API quota has been used up. Please try "
                      "again after it resets (midnight Pacific Time).")


class YouTubeRateLimited(YouTubeServiceError):
    status_code = 503
    public_message = "YouTube is limiting requests right now. Please try again in a minute."
    retry_after = 60


class YouTubeCommentsDisabled(YouTubeServiceError):
    status_code = 422
    public_message = "Comments are disabled for this video, so it cannot be analysed."


class YouTubeCommentsForbidden(YouTubeServiceError):
    status_code = 422
    public_message = ("YouTube did not allow access to this video's comments. "
                      "The video may be private or restricted.")


class YouTubeVideoNotFound(YouTubeServiceError):
    status_code = 404
    public_message = "Video not found"      # same text as the existing 404


class YouTubeUnavailable(YouTubeServiceError):
    status_code = 503
    public_message = "YouTube is temporarily unavailable. Please try again in a few minutes."
    retry_after = 60


class YouTubeTimeout(YouTubeServiceError):
    status_code = 504
    public_message = "YouTube did not respond in time. Please try again."


class YouTubeConnectionFailed(YouTubeServiceError):
    status_code = 503
    public_message = "The server could not reach YouTube. Please try again later."


class YouTubeUpstreamError(YouTubeServiceError):
    """Any other YouTube error; uses the base class status and message."""


# -----------------------------------------
# REASON CODES
# -----------------------------------------
# YouTube reports a short reason code in error.errors[].reason (for
# example "quotaExceeded") and, for Google-wide errors, in
# error.details[].reason (for example "API_KEY_INVALID"); error.status
# holds the gRPC status name. Only plain identifiers are kept, so no
# free text from the upstream body can reach a log.

_SAFE_REASON = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{0,63}$")

AUTH_REASONS = frozenset({
    "keyInvalid", "API_KEY_INVALID",
    "keyExpired", "API_KEY_EXPIRED",
    "API_KEY_SERVICE_BLOCKED", "API_KEY_IP_ADDRESS_BLOCKED",
    "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_ANDROID_APP_BLOCKED",
    "API_KEY_IOS_APP_BLOCKED", "ipRefererBlocked",
    "accessNotConfigured", "SERVICE_DISABLED",
})
QUOTA_REASONS = frozenset({"quotaExceeded", "dailyLimitExceeded"})
RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded",
                                "RATE_LIMIT_EXCEEDED"})


def safe_reasons(reasons: Iterable[str]) -> FrozenSet[str]:
    """The reason codes that are plain identifiers; anything else is dropped."""
    return frozenset(r for r in reasons if isinstance(r, str) and _SAFE_REASON.match(r))


def extract_reasons(content: bytes) -> FrozenSet[str]:
    """Reason codes from a Google API error body. Never raises: a body
    that is not JSON, or not shaped like an error, gives no reasons."""
    try:
        data = json.loads(content.decode("utf-8"))
    except (AttributeError, UnicodeDecodeError, ValueError):
        return frozenset()
    if isinstance(data, list) and data:              # batch form: [{"error": {...}}]
        data = data[0]
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return frozenset()

    found = []
    for key in ("errors", "details"):
        entries = error.get(key)
        if isinstance(entries, list):
            found.extend(entry.get("reason") for entry in entries if isinstance(entry, dict))
    found.append(error.get("status"))
    return safe_reasons(found)


def error_from_http(status: int, reasons: Iterable[str], operation: str) -> YouTubeServiceError:
    """The application error for an HTTP error from YouTube.

    operation is "video" (videos.list) or "comments" (commentThreads.list).
    Order matters: a rejected key or an exhausted quota wins over the
    other codes the same response may carry.
    """
    codes = safe_reasons(reasons)
    found = {"upstream_status": status, "reasons": codes}

    if codes & AUTH_REASONS or status == 401:
        return YouTubeAuthFailed(**found)
    if codes & QUOTA_REASONS:
        return YouTubeQuotaExceeded(**found)
    if codes & RATE_LIMIT_REASONS or status == 429:
        return YouTubeRateLimited(**found)
    if "commentsDisabled" in codes:
        return YouTubeCommentsDisabled(**found)
    if "videoNotFound" in codes:
        return YouTubeVideoNotFound(**found)
    if status == 403 and "forbidden" in codes and operation == "comments":
        return YouTubeCommentsForbidden(**found)
    if status >= 500:
        return YouTubeUnavailable(**found)
    return YouTubeUpstreamError(**found)
