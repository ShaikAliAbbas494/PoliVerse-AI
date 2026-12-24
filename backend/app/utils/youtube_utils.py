import re
from datetime import datetime, timezone


def extract_video_id(url: str):
    patterns = [
        r"v=([a-zA-Z0-9_-]{11})",
        r"youtu\.be/([a-zA-Z0-9_-]{11})",
        r"shorts/([a-zA-Z0-9_-]{11})"
    ]

    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)

    return None


# YouTube's publishedAt: RFC 3339 with a zone, e.g. "2026-12-10T08:30:00Z",
# optionally with fractional seconds or a numeric offset.
_YOUTUBE_TIMESTAMP = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


def parse_youtube_timestamp(value):
    """YouTube's publishedAt text as a naive UTC datetime, or None.

    The columns are TIMESTAMP WITHOUT TIME ZONE and hold UTC wall-clock
    time. A naive UTC datetime is stored unchanged by PostgreSQL and
    SQLite alike, whatever the session time zone (an aware datetime
    would be converted through the session time zone on PostgreSQL).

    Missing, non-text or invalid values (wrong format, no time zone,
    impossible date) give None, so they are stored as NULL.
    """
    if not isinstance(value, str) or not _YOUTUBE_TIMESTAMP.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None
