"""
Shared target-summary metrics for the YouTube dashboard.

Scope: the CURRENT VIDEO only. POST /youtube/fetch-comments returns
this summary as "target_summary" for the video it just analysed.
The dashboard never aggregates previously stored videos.

Definitions
-----------
comments_analyzed
    Every comment of the analysed video.
target_mentions
    The subset of those comments that mention the target,
    detected by the shared alias matcher on the cleaned text.
sentiment / stance
    Distributions over target_mentions ONLY. Each distribution
    has a "not_analyzed" bucket for missing or unrecognised
    labels, so its counts always add up to target_mentions and
    no percentage can exceed 100%.

Sentiment is the whole-comment CardiffNLP prediction (the tone of
the entire comment, not sentiment toward the target). Stance is
the rule-based, target-aware stance; its confidence values are
heuristic rule scores, not probabilities.

This module only aggregates results. It does not change how
sentiment or stance is computed.
"""


SCOPE_VIDEO = "video"

SENTIMENT_FIELDS = {
    "Positive": "positive",
    "Neutral": "neutral",
    "Negative": "negative",
}

STANCE_FIELDS = {
    "Support": "support",
    "Oppose": "oppose",
    "Neutral": "neutral",
    "Uncertain": "uncertain",
    "No Political Stance": "no_political_stance",
}

DEFINITIONS = {
    "comments_analyzed": (
        "Every comment of the analysed video."
    ),
    "target_mentions": (
        "Comments of the video that mention the target (shared alias "
        "matcher on the cleaned comment text)."
    ),
    "sentiment": (
        "Whole-comment sentiment (CardiffNLP RoBERTa) of the comments "
        "that mention the target. Not sentiment toward the target. "
        "Counts add up to target_mentions."
    ),
    "stance": (
        "Rule-based, target-aware stance of the comments that mention "
        "the target. Counts add up to target_mentions. Stance "
        "confidence values are heuristic rule scores, not probabilities."
    ),
}


def summarize_target(rows, target: str, resolved_target=None) -> dict:
    """
    Aggregate the analysed comments of one video into the
    dashboard metrics.

    rows: iterable of dicts with
        "mentioned": bool   -- does the comment mention the target?
        "sentiment": str    -- sentiment label (may be None)
        "stance":    str    -- stance label (may be None)
    """

    sentiment = {key: 0 for key in SENTIMENT_FIELDS.values()}
    sentiment["not_analyzed"] = 0

    stance = {key: 0 for key in STANCE_FIELDS.values()}
    stance["not_analyzed"] = 0

    comments_analyzed = 0
    target_mentions = 0

    for row in rows:
        comments_analyzed += 1

        if not row.get("mentioned"):
            continue

        target_mentions += 1
        sentiment[SENTIMENT_FIELDS.get(row.get("sentiment"), "not_analyzed")] += 1
        stance[STANCE_FIELDS.get(row.get("stance"), "not_analyzed")] += 1

    return {
        "target": target,
        "resolved_target": resolved_target,
        "scope": SCOPE_VIDEO,
        "unit": "comments",
        "comments_analyzed": comments_analyzed,
        "target_mentions": target_mentions,
        "sentiment": sentiment,
        "stance": stance,
        "definitions": DEFINITIONS,
    }
