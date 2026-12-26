import errno
import logging
import os
import re
import socket
import ssl

import httplib2
from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.utils.youtube_utils import parse_youtube_timestamp

from app.services.youtube_errors import (
    YouTubeAuthFailed,
    YouTubeConnectionFailed,
    YouTubeNotConfigured,
    YouTubeServiceError,
    YouTubeTimeout,
    extract_reasons,
    error_from_http,
)


logger = logging.getLogger("poliverse.youtube")


# -----------------------------------------
# LOAD ENVIRONMENT VARIABLES
# -----------------------------------------

load_dotenv()

API_KEY_ENV = "YOUTUBE_API_KEY"

# The value shipped in backend/.env.example: not a real key.
PLACEHOLDER_API_KEYS = frozenset({"your-youtube-data-api-key"})

# googleapiclient retries 5xx, 429, rate-limit 403s and transport
# errors (timeouts, resets, TLS, DNS) with exponential backoff. It never
# retries an exhausted quota, a rejected key or disabled comments.
# The per-attempt timeout stays at googleapiclient's default (60 s).
NUM_RETRIES = 3


# -----------------------------------------
# NO SECRETS IN LIBRARY LOGS
# -----------------------------------------
# googleapiclient logs the full request URL, which carries ?key=<API
# key>, when it retries ("Sleeping ... before retry ... for <method>
# <url>"), and logs the raw response body when an error body is not
# JSON. This filter rewrites those records on googleapiclient's own
# loggers before any handler sees them.

_SECRET_QUERY_PARAM = re.compile(r"(?i)([?&](?:key|api_key|access_token)=)[^&\s'\"<>]+")
_RAW_BODY_LOG_PREFIX = "Invalid JSON content from response"
_GOOGLE_LOGGERS = ("googleapiclient.http", "googleapiclient.model",
                   "googleapiclient.discovery")


def redact_secrets(message: str) -> str:
    """The message with API keys and tokens in URLs replaced by [REDACTED]."""
    if message.startswith(_RAW_BODY_LOG_PREFIX):
        return f"{_RAW_BODY_LOG_PREFIX}: [response body omitted]"
    return _SECRET_QUERY_PARAM.sub(r"\1[REDACTED]", message)


class RedactSecretsFilter(logging.Filter):
    """Logging filter for googleapiclient's loggers; never drops a record."""

    poliverse_redactor = True

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except (TypeError, ValueError):
            # Malformed record: logging reports it in its own way.
            return True
        redacted = redact_secrets(message)
        if redacted != message:
            record.msg, record.args = redacted, ()
        return True


def install_log_redaction():
    """Add the filter once per logger (safe to call repeatedly)."""
    for name in _GOOGLE_LOGGERS:
        google_logger = logging.getLogger(name)
        if not any(getattr(f, "poliverse_redactor", False) for f in google_logger.filters):
            google_logger.addFilter(RedactSecretsFilter())


install_log_redaction()


# -----------------------------------------
# API KEY AND CLIENT
# -----------------------------------------
# The client is built on first use, not at import: a missing key must
# not stop the rest of the API from starting. Requests that need
# YouTube then answer 503 (YouTubeNotConfigured) without calling it.

def configured_api_key():
    """The API key, or None when it is unset, blank or the placeholder."""
    key = (os.getenv(API_KEY_ENV) or "").strip()
    if not key or key in PLACEHOLDER_API_KEYS:
        return None
    return key


if configured_api_key() is None:
    logger.warning(
        "%s is not set; YouTube analysis requests will answer 503 "
        "until it is configured.", API_KEY_ENV
    )


_client_cache = {}


def _client():
    key = configured_api_key()
    if key is None:
        logger.error("YouTube request refused: %s is not set.", API_KEY_ENV)
        raise YouTubeNotConfigured()
    client = _client_cache.get(key)
    if client is None:
        _client_cache.clear()
        client = build(
            "youtube",
            "v3",
            developerKey=key
        )
        _client_cache[key] = client
    return client


# -----------------------------------------
# EXECUTE ONE REQUEST
# -----------------------------------------
# Only failures of the YouTube call itself are translated: HTTP errors
# from the API and the network errors googleapiclient re-raises after
# its retries. Anything else (a bug, an unexpected response shape)
# propagates unchanged and stays a visible 500.
#
# The application error is raised AFTER the except block, so it has no
# __context__ or __cause__ pointing at the HttpError (whose text and
# .uri contain the request URL with the API key). Logs carry only the
# operation, the video ID, the upstream status and the filtered reason
# codes.

# Network failures that Python raises as a plain OSError, not as a
# ConnectionError subclass ("network is unreachable", "no route to
# host", ...). Matched by name as googleapiclient does, because the
# numbers differ by platform (Windows uses the WSAE... codes). Any other
# OSError (a file, permission or programming problem) is not a network
# failure and propagates unchanged.
NETWORK_ERRNO_NAMES = frozenset({
    "ENETUNREACH", "EHOSTUNREACH", "ENETDOWN", "EHOSTDOWN", "ENETRESET", "EADDRNOTAVAIL",
    "WSAENETUNREACH", "WSAEHOSTUNREACH", "WSAENETDOWN", "WSAEHOSTDOWN", "WSAENETRESET",
    "WSAEADDRNOTAVAIL",
})


def is_network_os_error(error: OSError) -> bool:
    return errno.errorcode.get(error.errno) in NETWORK_ERRNO_NAMES


def _execute(request, operation, video_id):
    failure = None
    try:
        # Retry so a stale keep-alive connection
        # (SSLEOFError after idle) reconnects instead of failing.
        return request.execute(num_retries=NUM_RETRIES)
    except HttpError as error:
        status = getattr(error.resp, "status", None)
        failure = error_from_http(
            status if isinstance(status, int) else 0,
            extract_reasons(error.content),
            operation,
        )
    except TimeoutError:                       # includes socket.timeout
        failure = YouTubeTimeout()
    except (ConnectionError, ssl.SSLError, socket.gaierror,
            httplib2.ServerNotFoundError) as error:
        failure = YouTubeConnectionFailed(transport_error=type(error).__name__)
    except OSError as error:
        # After the more specific cases above (TimeoutError included).
        if not is_network_os_error(error):
            raise
        failure = YouTubeConnectionFailed(transport_error=type(error).__name__)

    _log_failure(failure, operation, video_id)
    raise failure


def _log_failure(failure: YouTubeServiceError, operation, video_id):
    # A rejected key needs the administrator; everything else is external.
    level = logging.ERROR if isinstance(failure, YouTubeAuthFailed) else logging.WARNING
    logger.log(
        level,
        "YouTube %s request for video %s failed: %s (upstream HTTP %s, reasons %s, transport %s)",
        operation,
        video_id,
        type(failure).__name__,
        failure.upstream_status if failure.upstream_status is not None else "-",
        ",".join(sorted(failure.reasons)) or "-",
        failure.transport_error or "-",
    )


# -----------------------------------------
# GET VIDEO DETAILS
# -----------------------------------------

def get_video_details(video_id):

    request = _client().videos().list(
        part="snippet",
        id=video_id
    )

    response = _execute(request, "video", video_id)

    if not response["items"]:
        return None

    snippet = response["items"][0]["snippet"]

    # Naive UTC datetime, or None when missing or invalid (stored as NULL).
    published_text = snippet.get("publishedAt")
    published_at = parse_youtube_timestamp(published_text)
    if published_text is not None and published_at is None:
        logger.warning(
            "YouTube video %s has an invalid publishedAt value; "
            "its publication date is stored as NULL.", video_id
        )

    return {
        "video_id": video_id,
        "title": snippet["title"],
        "channel_name": snippet["channelTitle"],
        "published_at": published_at
    }


# -----------------------------------------
# GET VIDEO COMMENTS WITH PAGINATION
# -----------------------------------------
# A failure on any page fails the whole fetch: no partial comment list
# is returned (and so nothing is stored by the router).

def get_video_comments(
    video_id,
    max_comments=3000
):

    comments = []

    next_page_token = None

    while len(comments) < max_comments:

        remaining = max_comments - len(comments)

        request = _client().commentThreads().list(
            part="snippet",
            videoId=video_id,
            maxResults=min(100, remaining),
            pageToken=next_page_token,
            textFormat="plainText"
        )

        response = _execute(request, "comments", video_id)

        for item in response.get("items", []):

            comment = item["snippet"]["topLevelComment"]
            snippet = comment["snippet"]

            comments.append({
                "comment_id": comment["id"],
                "author": snippet.get(
                    "authorDisplayName",
                    "Unknown"
                ),
                "comment": snippet.get(
                    "textDisplay",
                    ""
                ),
                "likes": snippet.get(
                    "likeCount",
                    0
                ),
                "published_at": snippet.get(
                    "publishedAt"
                )
            })

            if len(comments) >= max_comments:
                break

        next_page_token = response.get(
            "nextPageToken"
        )

        # Stop if YouTube has no more pages
        if not next_page_token:
            break

    return comments
