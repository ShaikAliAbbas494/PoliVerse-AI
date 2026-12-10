"""
Leader vs Leader comparison.

Compares two known political targets over the stored YouTube
comments, without writing to the database.

How each number is produced
---------------------------
- Mentions: the shared target matcher (target_matcher.py) on the
  cleaned comment text -- never plain substring matching.
- Stance: computed at request time, separately for each target,
  with the rule-based stance_service.analyze_stance(). Stored
  stance rows are NOT used: they exist only for the target each
  video was analysed for, are keyed by the raw typed target and
  some predate the current rules.
- Sentiment: the stored CardiffNLP prediction for the whole
  comment (latest analyzed_at, ties broken by the highest id).
  It describes the comment's overall tone, not the target.

Database access: exactly two queries per request (comments, and
their sentiment rows through a join), whatever the data size.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import re

from sqlalchemy.orm import Session

from app import models
from app.services.preprocessing_service import clean_text
from app.services.stance_service import analyze_stance
from app.services.target_matcher import (
    TARGET_ALIASES,
    is_ambiguous_target,
    mentions_target,
    resolve_target,
)


# -----------------------------------------
# CONSTANTS
# -----------------------------------------

# Display names for the alias-table keys.
DISPLAY_NAMES = {
    "kcr": "KCR",
    "revanth reddy": "Revanth Reddy",
    "brs": "BRS",
    "bjp": "BJP",
    "congress": "Congress",
}

INTERVALS = ("day", "week", "month")
DEFAULT_INTERVAL = "week"

# A timeline longer than this is refused (use a larger interval).
MAX_TIMELINE_BUCKETS = 1000

STANCE_KEYS = {
    "Support": "support",
    "Oppose": "oppose",
    "Neutral": "neutral",
    "Uncertain": "uncertain",
    "No Political Stance": "no_political_stance",
}

SENTIMENT_KEYS = {
    "Positive": "positive",
    "Neutral": "neutral",
    "Negative": "negative",
}

AVAILABLE_SOURCES = ["youtube"]
NOT_INTEGRATED_SOURCES = ["reddit", "news"]

DEFINITIONS = {
    "relevant_comments": (
        "Comments that mention the target, detected with the shared "
        "alias matcher (no substring matching)."
    ),
    "sentiment": (
        "Whole-comment sentiment: the stored CardiffNLP RoBERTa "
        "prediction for the entire comment. It is NOT specific to the "
        "target; a comment praising one leader and criticising another "
        "has a single sentiment."
    ),
    "not_analyzed": (
        "Relevant comments with no stored sentiment prediction "
        "(or an unrecognised label). They are not guessed."
    ),
    "stance": (
        "Target-specific stance (Support / Oppose / Neutral / Uncertain "
        "/ No Political Stance) computed at request time, separately "
        "for each target, by the rule-based stance service. Stored "
        "stance rows are not used."
    ),
    "confidence": (
        "Average stance confidence is an average of fixed heuristic "
        "rule scores, not a calibrated probability. Average sentiment "
        "confidence is the model's stored score."
    ),
    "audience_overlap": (
        "Counted per comment, not per unique commenter: author names "
        "are not a reliable identity."
    ),
    "timeline": (
        "Buckets use comments.published_at in UTC. Weeks start on "
        "Monday. Comments without a published date are excluded from "
        "the timeline but included in overall counts when no date "
        "filter is applied."
    ),
}


class ComparisonError(ValueError):
    """Invalid comparison request (reported as HTTP 400)."""


# -----------------------------------------
# INPUT VALIDATION
# -----------------------------------------

def supported_targets() -> list:
    return [DISPLAY_NAMES[key] for key in TARGET_ALIASES]


def resolve_comparison_target(value: str, label: str) -> str:
    """Alias-table key for a user-entered target, or ComparisonError."""

    text = (value or "").strip()

    if not text:
        raise ComparisonError(f"{label} is required")

    if is_ambiguous_target(text):
        raise ComparisonError(
            f"{label} '{text}' is ambiguous. Enter one leader or party, "
            f"for example: {', '.join(supported_targets())}"
        )

    key = resolve_target(text)

    if key is None:
        # Unknown targets would fall back to substring matching,
        # which the comparison must never use.
        raise ComparisonError(
            f"Unknown {label} '{text}'. Supported targets: "
            f"{', '.join(supported_targets())}"
        )

    return key


_DATE_FORMAT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(value, label: str):
    """YYYY-MM-DD -> date; None / empty -> None."""

    if value is None:
        return None

    text = str(value).strip()

    if not text:
        return None

    if not _DATE_FORMAT.match(text):
        raise ComparisonError(f"{label} must use the format YYYY-MM-DD")

    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ComparisonError(f"{label} '{text}' is not a valid date")


def validate_interval(value) -> str:

    interval = (value or DEFAULT_INTERVAL).strip().lower()

    if interval not in INTERVALS:
        raise ComparisonError(
            f"interval must be one of: {', '.join(INTERVALS)}"
        )

    return interval


# -----------------------------------------
# TIME BUCKETS
# -----------------------------------------

def to_utc_naive(value):
    """Database timestamps as naive UTC datetimes."""

    if value is None:
        return None

    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    # A plain date
    return datetime(value.year, value.month, value.day)


def bucket_start(day: date, interval: str) -> date:

    if interval == "day":
        return day

    if interval == "week":
        return day - timedelta(days=day.weekday())      # Monday

    return day.replace(day=1)                           # month


def next_bucket(start: date, interval: str) -> date:

    if interval == "day":
        return start + timedelta(days=1)

    if interval == "week":
        return start + timedelta(days=7)

    if start.month == 12:
        return date(start.year + 1, 1, 1)

    return date(start.year, start.month + 1, 1)


def bucket_range(first: date, last: date, interval: str) -> list:
    """Every bucket start from first to last (inclusive)."""

    buckets = []
    current = bucket_start(first, interval)
    end = bucket_start(last, interval)

    while current <= end:
        buckets.append(current)
        if len(buckets) > MAX_TIMELINE_BUCKETS:
            raise ComparisonError(
                f"The timeline would have more than "
                f"{MAX_TIMELINE_BUCKETS} {interval} buckets; "
                f"use a larger interval or a shorter date range"
            )
        current = next_bucket(current, interval)

    return buckets


# -----------------------------------------
# DATABASE ACCESS (two queries)
# -----------------------------------------

def _apply_date_filter(query, start, end):

    if start is None and end is None:
        return query

    # With any date filter only dated comments can qualify.
    query = query.filter(models.Comment.published_at.isnot(None))

    if start is not None:
        query = query.filter(
            models.Comment.published_at >= datetime(start.year, start.month, start.day)
        )

    if end is not None:
        # end_date is inclusive: everything before the next midnight.
        stop = datetime(end.year, end.month, end.day) + timedelta(days=1)
        query = query.filter(models.Comment.published_at < stop)

    return query


def load_comments(db: Session, start, end) -> list:
    """Query 1: the comments in the date range."""

    query = db.query(
        models.Comment.id,
        models.Comment.video_id,
        models.Comment.comment_text,
        models.Comment.published_at,
    )

    return _apply_date_filter(query, start, end).all()


def load_latest_sentiments(db: Session, start, end) -> dict:
    """
    Query 2: stored sentiment rows of the same comments.
    Returns {comment_id: (prediction, confidence)} using the row
    with the latest analyzed_at; equal (or missing) timestamps are
    broken by the highest sentiment id, so the choice is stable.
    """

    query = (
        db.query(
            models.Sentiment.comment_id,
            models.Sentiment.id,
            models.Sentiment.analyzed_at,
            models.Sentiment.prediction,
            models.Sentiment.confidence,
        )
        .join(
            models.Comment,
            models.Sentiment.comment_id == models.Comment.id,
        )
    )

    latest = {}
    best_key = {}

    for row in _apply_date_filter(query, start, end).all():

        analyzed = to_utc_naive(row.analyzed_at)
        # Missing analyzed_at sorts before any real timestamp.
        key = (analyzed is not None, analyzed or datetime.min, row.id)

        if row.comment_id not in best_key or key > best_key[row.comment_id]:
            best_key[row.comment_id] = key
            latest[row.comment_id] = (row.prediction, row.confidence)

    return latest


# -----------------------------------------
# AGGREGATION
# -----------------------------------------

def _empty_stance() -> dict:
    return {key: 0 for key in STANCE_KEYS.values()}


def _empty_sentiment() -> dict:
    counts = {key: 0 for key in SENTIMENT_KEYS.values()}
    counts["not_analyzed"] = 0
    return counts


class _TargetStats:

    def __init__(self, name: str):
        self.name = name
        self.relevant = 0
        self.stance = _empty_stance()
        self.sentiment = _empty_sentiment()
        self.sentiment_conf_sum = 0.0
        self.sentiment_conf_n = 0
        self.stance_conf_sum = 0.0
        self.stance_conf_n = 0
        self.videos = set()
        self.undated = 0

    def add(self, stance_key, stance_conf, sentiment_key, sentiment_conf, video_id):

        self.relevant += 1
        self.stance[stance_key] += 1
        self.sentiment[sentiment_key] += 1
        self.videos.add(video_id)

        if stance_conf is not None:
            self.stance_conf_sum += float(stance_conf)
            self.stance_conf_n += 1

        if sentiment_key != "not_analyzed" and sentiment_conf is not None:
            self.sentiment_conf_sum += float(sentiment_conf)
            self.sentiment_conf_n += 1

    def summary(self) -> dict:
        return {
            "target": self.name,
            "relevant_comments": self.relevant,
            "stance": dict(self.stance),
            "sentiment": dict(self.sentiment),
            "average_sentiment_confidence": _average(
                self.sentiment_conf_sum, self.sentiment_conf_n
            ),
            "average_stance_confidence": _average(
                self.stance_conf_sum, self.stance_conf_n
            ),
        }


def _average(total: float, count: int):
    return round(total / count, 4) if count else None


def _empty_bucket() -> dict:
    return {
        "mentions": 0,
        "stance": _empty_stance(),
        "sentiment": _empty_sentiment(),
    }


# -----------------------------------------
# PUBLIC API
# -----------------------------------------

def compare_targets(
    db: Session,
    target_a: str,
    target_b: str,
    start_date=None,
    end_date=None,
    interval=DEFAULT_INTERVAL,
) -> dict:
    """
    Compare two known targets. Raises ComparisonError for
    invalid input; never writes to the database.
    """

    # ---- validate everything before touching the database ----

    key_a = resolve_comparison_target(target_a, "target_a")
    key_b = resolve_comparison_target(target_b, "target_b")

    if key_a == key_b:
        raise ComparisonError(
            f"target_a and target_b must be different "
            f"(both resolve to {DISPLAY_NAMES[key_a]})"
        )

    start = parse_date(start_date, "start_date")
    end = parse_date(end_date, "end_date")

    if start and end and start > end:
        raise ComparisonError("start_date must be on or before end_date")

    interval = validate_interval(interval)

    if start and end:
        bucket_range(start, end, interval)      # refuse huge timelines early

    name_a, name_b = DISPLAY_NAMES[key_a], DISPLAY_NAMES[key_b]

    # ---- two queries ----

    comments = load_comments(db, start, end)
    sentiments = load_latest_sentiments(db, start, end)

    # ---- per-comment analysis (no further queries) ----

    stats = {"target_a": _TargetStats(name_a), "target_b": _TargetStats(name_b)}
    keys = {"target_a": key_a, "target_b": key_b}
    timeline = defaultdict(lambda: {"target_a": _empty_bucket(), "target_b": _empty_bucket()})

    overlap = {"both": 0, "only_target_a": 0, "only_target_b": 0}
    both_videos = set()
    comments_without_date = 0
    first_day = last_day = None

    for comment in comments:

        published = to_utc_naive(comment.published_at)

        if published is None:
            comments_without_date += 1

        cleaned = clean_text(comment.comment_text or "")

        mentioned = {
            side: mentions_target(cleaned, keys[side])
            for side in ("target_a", "target_b")
        }

        if not any(mentioned.values()):
            continue

        if all(mentioned.values()):
            overlap["both"] += 1
            both_videos.add(comment.video_id)
        elif mentioned["target_a"]:
            overlap["only_target_a"] += 1
        else:
            overlap["only_target_b"] += 1

        prediction, sentiment_conf = sentiments.get(comment.id, (None, None))
        sentiment_key = SENTIMENT_KEYS.get(prediction, "not_analyzed")

        bucket = None
        if published is not None:
            day = published.date()
            bucket = bucket_start(day, interval)
            first_day = day if first_day is None or day < first_day else first_day
            last_day = day if last_day is None or day > last_day else last_day

        for side in ("target_a", "target_b"):

            if not mentioned[side]:
                continue

            # Stance for THIS target only: each target gets its own
            # analysis, so one leader's stance never leaks to another.
            result = analyze_stance(cleaned, keys[side])
            stance_key = STANCE_KEYS.get(result["stance"], "uncertain")

            stats[side].add(
                stance_key,
                result.get("confidence"),
                sentiment_key,
                sentiment_conf,
                comment.video_id,
            )

            if bucket is None:
                stats[side].undated += 1
                continue

            entry = timeline[bucket][side]
            entry["mentions"] += 1
            entry["stance"][stance_key] += 1
            entry["sentiment"][sentiment_key] += 1

    # ---- timeline, zero-filled ----

    if start or end:
        span_first = start or first_day
        span_last = end or last_day
    else:
        span_first, span_last = first_day, last_day

    timeline_rows = []

    if span_first is not None and span_last is not None:
        for bucket in bucket_range(span_first, span_last, interval):
            period_end = next_bucket(bucket, interval) - timedelta(days=1)
            values = timeline.get(bucket) or {
                "target_a": _empty_bucket(),
                "target_b": _empty_bucket(),
            }
            timeline_rows.append({
                "period_start": bucket.isoformat(),
                "period_end": period_end.isoformat(),
                "target_a": values["target_a"],
                "target_b": values["target_b"],
            })

    has_data = stats["target_a"].relevant + stats["target_b"].relevant > 0

    return {
        "comparison_metadata": {
            "target_a": {"input": target_a, "resolved": name_a},
            "target_b": {"input": target_b, "resolved": name_b},
            "date_range": {
                "start_date": start.isoformat() if start else None,
                "end_date": end.isoformat() if end else None,
                "end_date_inclusive": True,
                "timezone": "UTC",
                "filter_applied": bool(start or end),
            },
            "interval": interval,
            "sources": {
                "available": AVAILABLE_SOURCES,
                "not_integrated": NOT_INTEGRATED_SOURCES,
            },
            "comments_scanned": len(comments),
            "comments_without_date": comments_without_date,
            "relevant_comments_without_date": {
                "target_a": stats["target_a"].undated,
                "target_b": stats["target_b"].undated,
            },
            "has_data": has_data,
            "stance_method": "rule-based, computed at request time per target",
            "sentiment_source": "stored whole-comment predictions (latest per comment)",
            "definitions": DEFINITIONS,
        },
        "overall_comparison": {
            "target_a": stats["target_a"].summary(),
            "target_b": stats["target_b"].summary(),
        },
        "timeline": timeline_rows,
        "audience_overlap": {
            "unit": "comments",
            **overlap,
        },
        "platform_breakdown": {
            "youtube": {
                "target_a": {
                    "target": name_a,
                    "relevant_comments": stats["target_a"].relevant,
                    "videos_with_mentions": len(stats["target_a"].videos),
                },
                "target_b": {
                    "target": name_b,
                    "relevant_comments": stats["target_b"].relevant,
                    "videos_with_mentions": len(stats["target_b"].videos),
                },
                "comments_mentioning_both": overlap["both"],
                "videos_with_both": len(both_videos),
            },
        },
    }
