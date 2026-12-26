"""
Offline tests for YouTube API error handling:
app/services/youtube_errors.py and app/services/youtube_service.py.

No request leaves the process:
* The real youtube_service.py is executed with googleapiclient's
  build() and python-dotenv replaced (no Google client is built and
  no .env is read). Its client is a small fake whose list() calls
  return REAL googleapiclient HttpRequest objects backed by
  googleapiclient's own HttpMockSequence. So retries, HttpError and
  the library's retry log lines are produced by the real library.
* The library's backoff sleep is replaced by a no-op.

Every request URI contains SECRET_KEY, as a real one would contain the
API key; the tests check that it never reaches an exception, a log
record or a response.
"""

import errno
import importlib.util
import json
import logging
import ssl
import sys
import types
from datetime import datetime
from pathlib import Path

import httplib2
import pytest
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpMockSequence, HttpRequest, _should_retry_response

from app.services import youtube_errors as e

SECRET_KEY = "TEST-ONLY-FAKE-YOUTUBE-KEY-0002"       # not a real key; stands in for one
VIDEO_ID = "abcdefghijk"
SERVICE_PATH = Path(__file__).resolve().parent.parent / "app" / "services" / "youtube_service.py"


# -----------------------------------------
# REALISTIC ERROR BODIES (shape of the YouTube Data API v3)
# -----------------------------------------

def error_body(code, message, reasons=(), status=None, details=()):
    error = {"code": code, "message": message,
             "errors": [{"message": message, "domain": "youtube.test", "reason": r} for r in reasons]}
    if status:
        error["status"] = status
    if details:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": r,
                             "domain": "googleapis.com"} for r in details]
    return json.dumps({"error": error}).encode()


KEY_INVALID = error_body(400, "API key not valid. Please pass a valid API key.", ["badRequest"],
                         "INVALID_ARGUMENT", ["API_KEY_INVALID"])
KEY_EXPIRED = error_body(400, "API key expired. Please renew the API key.", ["badRequest"],
                         "INVALID_ARGUMENT", ["API_KEY_EXPIRED"])
API_DISABLED = error_body(403, "YouTube Data API v3 has not been used in project 123 before or it is disabled.",
                          ["accessNotConfigured"], "PERMISSION_DENIED", ["SERVICE_DISABLED"])
KEY_BLOCKED = error_body(403, "Requests from this client are blocked.", ["forbidden"],
                         "PERMISSION_DENIED", ["API_KEY_SERVICE_BLOCKED"])
QUOTA = error_body(403, "The request cannot be completed because you have exceeded your quota.",
                   ["quotaExceeded"])
RATE_LIMIT = error_body(403, "Rate limit exceeded.", ["rateLimitExceeded"])
TOO_MANY = error_body(429, "Resource has been exhausted.", [], "RESOURCE_EXHAUSTED")
COMMENTS_DISABLED = error_body(403, "The video identified by the videoId parameter has disabled comments.",
                               ["commentsDisabled"])
FORBIDDEN = error_body(403, "The comment thread could not be retrieved due to insufficient permissions.",
                       ["forbidden"])
VIDEO_NOT_FOUND = error_body(404, "The video identified by the videoId parameter could not be found.",
                             ["videoNotFound"])
BACKEND_ERROR = error_body(500, "Backend Error", ["backendError"])
UNAVAILABLE = error_body(503, "The service is currently unavailable.", ["backendError"], "UNAVAILABLE")
UNKNOWN_400 = error_body(400, "The request specifies an invalid page token.", ["processingFailure"])


# -----------------------------------------
# LOADING THE REAL SERVICE
# -----------------------------------------

class FakeYouTube:
    """videos()/commentThreads() resource with real HttpRequest objects."""

    def __init__(self, responses):
        self.http = HttpMockSequence(responses)
        self.requests = []

    def videos(self):
        self.resource = "videos"
        return self

    def commentThreads(self):
        self.resource = "commentThreads"
        return self

    def list(self, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
        uri = f"https://youtube.googleapis.com/youtube/v3/{self.resource}?{query}&key={SECRET_KEY}&alt=json"
        request = HttpRequest(self.http, lambda resp, content: json.loads(content), uri)
        request._sleep = lambda seconds: None           # no real backoff in tests
        self.requests.append(request)
        return request

    @property
    def attempts(self):
        """HTTP attempts so far, retries included."""
        return self.http.request_count


class CountingHttpMockSequence(HttpMockSequence):
    def __init__(self, iterable):
        super().__init__(iterable)
        self.request_count = 0

    def request(self, *args, **kwargs):
        self.request_count += 1
        return super().request(*args, **kwargs)


class RaisingHttp:
    """Transport that fails every attempt with the given exception."""

    def __init__(self, exception):
        self.exception = exception
        self.request_count = 0

    def request(self, *args, **kwargs):
        self.request_count += 1
        raise self.exception


def load_service(monkeypatch, client, api_key="test-key-not-real"):
    """Execute the real youtube_service.py with build() returning client."""
    if api_key is None:
        monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    else:
        monkeypatch.setenv("YOUTUBE_API_KEY", api_key)
    build_calls = []

    def fake_build(*args, **kwargs):
        build_calls.append((args, kwargs))
        return client

    discovery = types.ModuleType("googleapiclient.discovery")
    discovery.build = fake_build
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = lambda *args, **kwargs: False
    spec = importlib.util.spec_from_file_location("_youtube_service_errors_under_test", SERVICE_PATH)
    module = importlib.util.module_from_spec(spec)
    saved = {name: sys.modules.get(name) for name in ("googleapiclient.discovery", "dotenv")}
    try:
        sys.modules["googleapiclient.discovery"] = discovery
        sys.modules["dotenv"] = dotenv
        spec.loader.exec_module(module)
    finally:
        for name, original in saved.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    module.build_calls = build_calls
    return module


def service_with(monkeypatch, responses, **kwargs):
    client = FakeYouTube([])
    client.http = CountingHttpMockSequence(
        [({"status": str(status)}, body) for status, body in responses])
    return load_service(monkeypatch, client, **kwargs), client


def video_page(title="Assembly debate", published_at="2026-12-10T08:30:00Z"):
    snippet = {"title": title, "channelTitle": "Civic Channel"}
    if published_at is not None:
        snippet["publishedAt"] = published_at
    return json.dumps({"items": [{"snippet": snippet}]}).encode()


def comments_page(n, next_token=None):
    page = {"items": [{"snippet": {"topLevelComment": {"id": f"yt-{n}", "snippet": {
        "authorDisplayName": f"user{n}", "textDisplay": f"comment {n}", "likeCount": n,
        "publishedAt": "2026-12-10T08:30:00Z"}}}}]}
    if next_token:
        page["nextPageToken"] = next_token
    return json.dumps(page).encode()


def assert_no_secret(exc, caplog):
    """The key appears in no exception text, attribute, chain or log."""
    assert SECRET_KEY not in str(exc) and SECRET_KEY not in repr(exc)
    assert SECRET_KEY not in repr(vars(exc))
    assert exc.__cause__ is None
    assert exc.__context__ is None                  # raised outside the except block
    assert exc.__suppress_context__ is False        # nothing to suppress: no context at all
    assert SECRET_KEY not in caplog.text
    for record in caplog.records:
        assert SECRET_KEY not in record.getMessage()


@pytest.fixture(autouse=True)
def capture_all_logs(caplog):
    caplog.set_level(logging.DEBUG)
    yield


# -----------------------------------------
# S1  MISSING API KEY
# -----------------------------------------

@pytest.mark.parametrize("api_key", [None, "", "   ", "your-youtube-data-api-key", " your-youtube-data-api-key "])
def test_missing_or_placeholder_key_raises_not_configured_without_any_request(monkeypatch, caplog, api_key):
    service, client = service_with(monkeypatch, [], api_key=api_key)
    for call in (service.get_video_details, service.get_video_comments):
        with pytest.raises(e.YouTubeNotConfigured) as caught:
            call(VIDEO_ID)
        assert caught.value.status_code == 503
        assert_no_secret(caught.value, caplog)
    assert service.build_calls == []                 # no client built
    assert client.attempts == 0                      # nothing sent
    assert "YOUTUBE_API_KEY is not set" in caplog.text


def test_missing_key_does_not_break_import(monkeypatch, caplog):
    # Importing (what main.py does through the router) succeeds and only warns.
    service, _ = service_with(monkeypatch, [], api_key=None)
    assert callable(service.get_video_details)
    warnings = [r for r in caplog.records if r.name == "poliverse.youtube" and r.levelno == logging.WARNING]
    assert any("YOUTUBE_API_KEY is not set" in r.getMessage() for r in warnings)


def test_configured_key_is_stripped_and_client_built_once(monkeypatch):
    service, client = service_with(monkeypatch, [(200, video_page()), (200, video_page())],
                                   api_key="  real-looking-key  ")
    assert service.configured_api_key() == "real-looking-key"
    service.get_video_details(VIDEO_ID)
    service.get_video_details(VIDEO_ID)
    assert len(service.build_calls) == 1
    args, kwargs = service.build_calls[0]
    assert args == ("youtube", "v3") and kwargs == {"developerKey": "real-looking-key"}


# -----------------------------------------
# S2-S10  HTTP ERRORS THROUGH THE REAL LIBRARY
# -----------------------------------------
# (operation, responses, expected error, HTTP attempts). The attempt
# count shows what the library retried: NUM_RETRIES = 3 means at most 4.

HTTP_CASES = [
    ("video", [(400, KEY_INVALID)], e.YouTubeAuthFailed, 1),
    ("video", [(400, KEY_EXPIRED)], e.YouTubeAuthFailed, 1),
    ("video", [(403, API_DISABLED)], e.YouTubeAuthFailed, 1),
    ("comments", [(403, KEY_BLOCKED)], e.YouTubeAuthFailed, 1),      # key code wins over "forbidden"
    ("video", [(403, QUOTA)], e.YouTubeQuotaExceeded, 1),
    ("comments", [(403, QUOTA)], e.YouTubeQuotaExceeded, 1),
    ("comments", [(403, RATE_LIMIT)] * 4, e.YouTubeRateLimited, 4),
    ("comments", [(429, TOO_MANY)] * 4, e.YouTubeRateLimited, 4),
    ("comments", [(403, COMMENTS_DISABLED)], e.YouTubeCommentsDisabled, 1),
    ("comments", [(403, FORBIDDEN)], e.YouTubeCommentsForbidden, 1),
    ("video", [(403, FORBIDDEN)], e.YouTubeUpstreamError, 1),        # "forbidden" means comments only
    ("comments", [(404, VIDEO_NOT_FOUND)], e.YouTubeVideoNotFound, 1),
    ("video", [(500, BACKEND_ERROR)] * 4, e.YouTubeUnavailable, 4),
    ("comments", [(503, UNAVAILABLE)] * 4, e.YouTubeUnavailable, 4),
    ("video", [(502, b"<html>Bad Gateway</html>")] * 4, e.YouTubeUnavailable, 4),
    ("comments", [(400, UNKNOWN_400)], e.YouTubeUpstreamError, 1),
    ("video", [(400, b"not json")], e.YouTubeUpstreamError, 1),
    ("video", [(400, b"")], e.YouTubeUpstreamError, 1),
    ("video", [(404, b'{"error": "not an object"}')], e.YouTubeUpstreamError, 1),
]


def call_operation(service, operation):
    if operation == "video":
        return service.get_video_details(VIDEO_ID)
    return service.get_video_comments(VIDEO_ID)


@pytest.mark.parametrize("operation, responses, expected, attempts", HTTP_CASES,
                         ids=[f"{c[0]}-{c[1][0][0]}-{c[2].__name__}-{i}" for i, c in enumerate(HTTP_CASES)])
def test_http_errors_map_to_application_errors(monkeypatch, caplog, operation, responses, expected, attempts):
    service, client = service_with(monkeypatch, responses)
    with pytest.raises(e.YouTubeServiceError) as caught:
        call_operation(service, operation)
    assert type(caught.value) is expected
    assert client.attempts == attempts
    assert caught.value.upstream_status == responses[0][0]
    assert_no_secret(caught.value, caplog)
    failure_logs = [r for r in caplog.records if r.name == "poliverse.youtube" and "failed" in r.getMessage()]
    assert len(failure_logs) == 1
    assert expected.__name__ in failure_logs[0].getMessage()


@pytest.mark.parametrize("body", [QUOTA, KEY_INVALID, COMMENTS_DISABLED, FORBIDDEN, VIDEO_NOT_FOUND])
def test_non_retryable_errors_are_sent_exactly_once(monkeypatch, body):
    status = json.loads(body)["error"]["code"]
    service, client = service_with(monkeypatch, [(status, body)])     # a retry would exhaust the mock
    with pytest.raises(e.YouTubeServiceError):
        service.get_video_comments(VIDEO_ID)
    assert client.attempts == 1


def test_temporary_failure_recovers_through_library_retry(monkeypatch, caplog):
    service, client = service_with(monkeypatch, [(503, UNAVAILABLE), (200, video_page())])
    assert service.get_video_details(VIDEO_ID)["title"] == "Assembly debate"
    assert client.attempts == 2
    # The library logged its retry WITH the request URL: the filter redacted the key.
    retry_logs = [r.getMessage() for r in caplog.records if r.name == "googleapiclient.http"]
    assert any("before retry" in m and "key=[REDACTED]" in m for m in retry_logs), retry_logs
    assert SECRET_KEY not in caplog.text


def test_library_retry_rules_match_the_design():
    # Guards against a googleapiclient upgrade changing what is retried.
    assert _should_retry_response(403, QUOTA) is False
    assert _should_retry_response(400, KEY_INVALID) is False
    assert _should_retry_response(403, COMMENTS_DISABLED) is False
    assert _should_retry_response(403, FORBIDDEN) is False
    assert _should_retry_response(404, VIDEO_NOT_FOUND) is False
    assert _should_retry_response(403, RATE_LIMIT) is True
    assert _should_retry_response(429, TOO_MANY) is True
    assert _should_retry_response(503, UNAVAILABLE) is True


def test_failure_on_a_later_page_fails_the_whole_fetch(monkeypatch, caplog):
    service, client = service_with(monkeypatch, [(200, comments_page(1, "page-2")), (403, QUOTA)])
    with pytest.raises(e.YouTubeQuotaExceeded) as caught:
        service.get_video_comments(VIDEO_ID)
    assert client.attempts == 2
    assert_no_secret(caught.value, caplog)


# -----------------------------------------
# S9  TRANSPORT ERRORS (after the library's retries)
# -----------------------------------------

@pytest.mark.parametrize("exception, expected", [
    (TimeoutError("timed out"), e.YouTubeTimeout),
    (ConnectionResetError(errno.ECONNRESET, "reset"), e.YouTubeConnectionFailed),
    (ConnectionRefusedError(errno.ECONNREFUSED, "refused"), e.YouTubeConnectionFailed),
    (ssl.SSLError("bad record"), e.YouTubeConnectionFailed),
    (httplib2.ServerNotFoundError("Unable to find the server"), e.YouTubeConnectionFailed),
], ids=lambda value: type(value).__name__ if isinstance(value, BaseException) else value.__name__)
def test_transport_errors_after_retries(monkeypatch, caplog, exception, expected):
    client = FakeYouTube([])
    client.http = RaisingHttp(exception)
    service = load_service(monkeypatch, client)
    with pytest.raises(e.YouTubeServiceError) as caught:
        service.get_video_comments(VIDEO_ID)
    assert type(caught.value) is expected
    assert client.attempts == service.NUM_RETRIES + 1            # the library retried them
    assert_no_secret(caught.value, caplog)
    if expected is e.YouTubeConnectionFailed:
        assert caught.value.transport_error == type(exception).__name__


# -----------------------------------------
# S12  BUGS STAY VISIBLE
# -----------------------------------------

def test_unexpected_response_shape_is_not_hidden(monkeypatch):
    service, _ = service_with(monkeypatch, [(200, b'{"items": [{"no_snippet": true}]}')])
    with pytest.raises(KeyError):
        service.get_video_details(VIDEO_ID)


NETWORK_ERRNOS = ["ENETUNREACH", "EHOSTUNREACH", "ENETDOWN", "EHOSTDOWN", "ENETRESET", "EADDRNOTAVAIL"]


@pytest.mark.parametrize("name", NETWORK_ERRNOS)
def test_network_os_errors_become_connection_failures(monkeypatch, caplog, name):
    # Plain OSErrors (not ConnectionError): googleapiclient re-raises
    # them without retrying.
    exception = OSError(getattr(errno, name), "network problem")
    assert type(exception) is OSError
    client = FakeYouTube([])
    client.http = RaisingHttp(exception)
    service = load_service(monkeypatch, client)
    with pytest.raises(e.YouTubeConnectionFailed) as caught:
        service.get_video_comments(VIDEO_ID)
    assert caught.value.transport_error == "OSError"
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert client.attempts == 1
    assert_no_secret(caught.value, caplog)


@pytest.mark.parametrize("exception", [
    FileNotFoundError(errno.ENOENT, "no such file"),
    IsADirectoryError(errno.EISDIR, "is a directory"),
    OSError(errno.EBADF, "bad file descriptor"),
    OSError(errno.EINVAL, "invalid argument"),
    OSError(errno.ENOSPC, "no space left"),
    OSError("no errno at all"),
], ids=lambda error: errno.errorcode.get(error.errno, "no-errno"))
def test_other_os_errors_are_not_classified_as_network_failures(monkeypatch, exception):
    client = FakeYouTube([])
    client.http = RaisingHttp(exception)
    service = load_service(monkeypatch, client)
    with pytest.raises(OSError) as caught:
        service.get_video_details(VIDEO_ID)
    assert caught.value is exception


def test_os_error_mapping_keeps_the_more_specific_cases():
    import app.services.youtube_service as module
    assert not module.is_network_os_error(TimeoutError(errno.ETIMEDOUT, "timed out"))
    assert not module.is_network_os_error(PermissionError(errno.EACCES, "denied"))
    assert module.is_network_os_error(OSError(errno.ENETUNREACH, "unreachable"))


def test_non_network_os_errors_are_not_hidden(monkeypatch):
    # The library re-raises OSErrors it does not consider transient; so do we.
    client = FakeYouTube([])
    client.http = RaisingHttp(PermissionError(errno.EACCES, "permission denied"))
    service = load_service(monkeypatch, client)
    with pytest.raises(PermissionError):
        service.get_video_details(VIDEO_ID)


def test_programming_errors_inside_execute_are_not_hidden(monkeypatch):
    client = FakeYouTube([])
    client.http = RaisingHttp(TypeError("bug"))
    service = load_service(monkeypatch, client)
    with pytest.raises(TypeError, match="bug"):
        service.get_video_details(VIDEO_ID)


# -----------------------------------------
# S14  SUCCESS IS UNCHANGED
# -----------------------------------------

def test_successful_requests_keep_their_parameters_and_results(monkeypatch):
    service, client = service_with(monkeypatch, [
        (200, video_page()), (200, comments_page(1, "page-2")), (200, comments_page(2))])
    assert service.get_video_details(VIDEO_ID) == {
        "video_id": VIDEO_ID, "title": "Assembly debate", "channel_name": "Civic Channel",
        "published_at": datetime(2026, 12, 10, 8, 30, 0)}          # naive UTC (Phase 2)
    comments = service.get_video_comments(VIDEO_ID)
    assert [c["comment_id"] for c in comments] == ["yt-1", "yt-2"]
    assert comments[0] == {"comment_id": "yt-1", "author": "user1", "comment": "comment 1",
                           "likes": 1, "published_at": "2026-12-10T08:30:00Z"}
    uris = [r.uri for r in client.requests]
    assert "id=abcdefghijk" in uris[0] and "part=snippet" in uris[0]
    assert all("videoId=abcdefghijk" in u and "textFormat=plainText" in u and "maxResults=100" in u
               for u in uris[1:])
    assert "pageToken=page-2" in uris[2]
    assert service.NUM_RETRIES == 3


@pytest.mark.parametrize("published, expected", [
    ("2026-12-10T08:30:00Z", datetime(2026, 12, 10, 8, 30, 0)),
    ("2026-12-10T14:00:00+05:30", datetime(2026, 12, 10, 8, 30, 0)),     # converted to UTC
    (None, None),                                                         # missing
])
def test_video_details_carry_naive_utc_published_at(monkeypatch, caplog, published, expected):
    service, _ = service_with(monkeypatch, [(200, video_page(published_at=published))])
    details = service.get_video_details(VIDEO_ID)
    assert details["published_at"] == expected
    assert details["published_at"] is None or details["published_at"].tzinfo is None
    assert "invalid publishedAt" not in caplog.text


def test_invalid_video_published_at_becomes_none_and_is_logged_without_the_value(monkeypatch, caplog):
    service, _ = service_with(monkeypatch, [(200, video_page(published_at="13/45/2026 garbage"))])
    details = service.get_video_details(VIDEO_ID)
    assert details["published_at"] is None
    assert details["title"] == "Assembly debate"                         # the rest is unaffected
    assert "invalid publishedAt" in caplog.text
    assert "garbage" not in caplog.text                                  # the value is not logged


def test_execute_passes_num_retries(monkeypatch):
    seen = []

    class Request:
        def execute(self, num_retries=0):
            seen.append(num_retries)
            return {"items": []}

    service, _ = service_with(monkeypatch, [])
    assert service._execute(Request(), "video", VIDEO_ID) == {"items": []}
    assert seen == [3]


# -----------------------------------------
# S11  LOG REDACTION
# -----------------------------------------

def test_redaction_of_library_log_lines(monkeypatch, caplog):
    load_service(monkeypatch, FakeYouTube([]))
    google = logging.getLogger("googleapiclient.http")
    google.warning("Sleeping %.2f seconds before retry %d of %d for %s: %s %s, after %s", 1.0, 1, 3,
                   "request", "GET",
                   f"https://youtube.googleapis.com/youtube/v3/videos?id=x&key={SECRET_KEY}&alt=json", 503)
    google.warning("Invalid JSON content from response: %s", b"<html>upstream page with details</html>")
    logging.getLogger("googleapiclient.model").info("query: %s", f"?key={SECRET_KEY}")
    messages = [r.getMessage() for r in caplog.records]
    assert SECRET_KEY not in caplog.text and "upstream page" not in caplog.text
    assert any("key=[REDACTED]&alt=json" in m for m in messages)
    assert "Invalid JSON content from response: [response body omitted]" in messages


def test_redaction_filter_is_installed_once(monkeypatch):
    load_service(monkeypatch, FakeYouTube([]))
    load_service(monkeypatch, FakeYouTube([]))
    for name in ("googleapiclient.http", "googleapiclient.model", "googleapiclient.discovery"):
        filters = [f for f in logging.getLogger(name).filters if getattr(f, "poliverse_redactor", False)]
        assert len(filters) == 1, name


@pytest.mark.parametrize("message, expected", [
    ("GET https://x/v3/videos?key=ABC123&alt=json", "GET https://x/v3/videos?key=[REDACTED]&alt=json"),
    ("https://x/v3?id=1&KEY=ABC", "https://x/v3?id=1&KEY=[REDACTED]"),
    ("https://x?access_token=tok.en&a=1", "https://x?access_token=[REDACTED]&a=1"),
    ("no secrets here", "no secrets here"),
    ("monkey=banana", "monkey=banana"),                       # not a query parameter
])
def test_redact_secrets(monkeypatch, message, expected):
    service = load_service(monkeypatch, FakeYouTube([]))
    assert service.redact_secrets(message) == expected


# -----------------------------------------
# youtube_errors: PURE FUNCTIONS
# -----------------------------------------

def test_extract_reasons_reads_errors_details_and_status():
    assert e.extract_reasons(KEY_INVALID) == {"badRequest", "API_KEY_INVALID", "INVALID_ARGUMENT"}
    assert e.extract_reasons(QUOTA) == {"quotaExceeded"}
    batch = json.dumps([{"error": {"errors": [{"reason": "quotaExceeded"}]}}]).encode()
    assert e.extract_reasons(batch) == {"quotaExceeded"}


@pytest.mark.parametrize("content", [
    b"", b"not json", b"\xff\xfe", b"[]", b"{}", b'{"error": "text"}', b'{"error": {"errors": "x"}}',
    b'{"error": {"errors": [1, null, {"reason": 5}]}}', b"null", None,
])
def test_extract_reasons_never_raises(content):
    assert e.extract_reasons(content) == frozenset()


def test_reasons_are_filtered_to_plain_identifiers():
    body = json.dumps({"error": {"errors": [
        {"reason": "quotaExceeded"}, {"reason": f"key={SECRET_KEY}"}, {"reason": "has space"},
        {"reason": "x" * 100}]}}).encode()
    assert e.extract_reasons(body) == {"quotaExceeded"}
    assert e.safe_reasons(["ok", "", "bad value", 3, None]) == {"ok"}


def test_error_from_http_precedence():
    assert type(e.error_from_http(403, {"quotaExceeded", "API_KEY_INVALID"}, "video")) is e.YouTubeAuthFailed
    assert type(e.error_from_http(403, {"quotaExceeded", "rateLimitExceeded"}, "video")) is e.YouTubeQuotaExceeded
    assert type(e.error_from_http(401, set(), "video")) is e.YouTubeAuthFailed
    assert type(e.error_from_http(429, set(), "comments")) is e.YouTubeRateLimited
    assert type(e.error_from_http(404, set(), "comments")) is e.YouTubeUpstreamError   # no reason: unknown
    assert type(e.error_from_http(0, set(), "video")) is e.YouTubeUpstreamError


def test_error_attributes_and_headers():
    error = e.YouTubeRateLimited(upstream_status=429, reasons=["rateLimitExceeded"])
    assert error.status_code == 503 and error.headers == {"Retry-After": "60"}
    assert str(error) == error.public_message
    assert e.YouTubeQuotaExceeded().headers is None
    assert e.YouTubeUnavailable().headers == {"Retry-After": "60"}
    # Every public message is fixed text from this module.
    for cls in (e.YouTubeNotConfigured, e.YouTubeAuthFailed, e.YouTubeQuotaExceeded, e.YouTubeRateLimited,
                e.YouTubeCommentsDisabled, e.YouTubeCommentsForbidden, e.YouTubeVideoNotFound,
                e.YouTubeUnavailable, e.YouTubeTimeout, e.YouTubeConnectionFailed, e.YouTubeUpstreamError):
        assert issubclass(cls, e.YouTubeServiceError)
        assert cls.public_message and "{" not in cls.public_message


def test_youtube_errors_module_imports_nothing_from_google():
    import ast
    tree = ast.parse((SERVICE_PATH.parent / "youtube_errors.py").read_text(encoding="utf-8"))
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                for alias in node.names}
    imported |= {node.module.split(".")[0] for node in ast.walk(tree)
                 if isinstance(node, ast.ImportFrom) and node.module}
    assert imported <= {"json", "re", "typing"}, imported


def test_real_http_error_text_contains_the_key_hence_never_logged():
    # Documents WHY the service never logs str(HttpError): the library's text has the URL.
    error = HttpError(httplib2.Response({"status": 403}), QUOTA,
                      uri=f"https://youtube.googleapis.com/youtube/v3/videos?key={SECRET_KEY}")
    assert SECRET_KEY in repr(error) or SECRET_KEY in str(error)
