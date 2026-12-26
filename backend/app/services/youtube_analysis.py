"""
Shared YouTube comment analysis.

run_comment_analysis() is the whole analysis of one video for one
target: video details, comments, storage, preprocessing, sentiment,
stance and the summary. Both the synchronous endpoint
(POST /youtube/fetch-comments) and the background jobs
(app/services/youtube_jobs.py) call it, so they store the same rows and
return the same response.

The code from "5. SAVE / GET VIDEO" on was moved here unchanged from
app/routers/youtube_router.py (Phase 2: comments and their analyses are
flushed one by one and committed every deps.commit_chunk_size
comments). Only these were added:

* the YouTube and model functions come from the caller
  (AnalysisDependencies), so the router decides which ones are used;
* progress reporting (AnalysisProgress; does nothing by default);
* stop checks before the YouTube calls, between them, and before each
  comment (AnalysisInterrupted).

Errors are not turned into HTTP responses here: YouTube failures raise
YouTubeServiceError (app/services/youtube_errors.py), a video YouTube
does not return raises YouTubeVideoNotFound, and the caller decides
what to do. On any exception the caller must roll back and close the
session: only the current, uncommitted chunk is lost.

This module never imports the sentiment model or the YouTube client.
"""

from dataclasses import dataclass
from typing import Callable

from app.services.preprocessing_service import (
    preprocess_comment
)

from app.services.target_matcher import (
    mentions_target,
    resolve_target
)

from app.services.target_summary import (
    summarize_target
)

from app.services.youtube_errors import (
    YouTubeVideoNotFound
)

from app.crud import (
    create_video,
    create_comment,
    create_sentiment,
    get_sentiment_by_comment_and_target
)


STAGE_FETCHING = "fetching"
STAGE_ANALYZING = "analyzing"
STAGE_SUMMARIZING = "summarizing"


@dataclass(frozen=True)
class AnalysisDependencies:
    """The external functions the analysis calls."""

    get_video_details: Callable
    get_video_comments: Callable
    analyze_sentiment: Callable
    analyze_stance: Callable
    commit_chunk_size: int


class AnalysisInterrupted(Exception):
    """A stop was requested; raised before a comment, never inside one."""


class AnalysisProgress:
    """Progress callbacks. This base class ignores them and never stops.

    processed(n): n fetched comments are processed (flushed, not yet
    necessarily committed). saved(n): the first n fetched comments and
    their analyses are committed.
    """

    def stage(self, name):
        pass

    def video(self, youtube_video_id, title):
        pass

    def total(self, count):
        pass

    def processed(self, count):
        pass

    def saved(self, count):
        pass

    def should_stop(self):
        return False


NO_PROGRESS = AnalysisProgress()


# =========================================================
# ANALYSIS KEY
# =========================================================
# Two analyses with the same key write the same rows, so they must not
# run at the same time (app/services/youtube_jobs.py AnalysisLocks).
# Supported targets are keyed by the resolved target ("K.C.R" and "KCR"
# are one key); any other target by its text, ignoring case.

def analysis_key(video_id: str, target: str) -> tuple:
    resolved = resolve_target(target)
    if resolved is not None:
        return (video_id, "target", resolved)
    return (video_id, "text", target.strip().casefold())


# =========================================================
# TARGET RELEVANCE FUNCTION
# =========================================================
# Uses the shared alias table and matcher in
# app/services/target_matcher.py (same as stance_service).

def is_target_mentioned(
    text: str,
    target: str
) -> bool:
    return mentions_target(text, target)


# =========================================================
# ANALYSIS
# =========================================================

def run_comment_analysis(
    db,
    video_id: str,
    target: str,
    deps: AnalysisDependencies,
    progress: AnalysisProgress = NO_PROGRESS
) -> dict:
    """Analyse one video for one (already validated) target and return
    the POST /youtube/fetch-comments response body."""

    if progress.should_stop():
        raise AnalysisInterrupted()

    progress.stage(STAGE_FETCHING)

    # =====================================================
    # 3. GET VIDEO DETAILS
    # =====================================================

    video = deps.get_video_details(video_id)

    # A stop requested while the details were loading: do not start
    # the comments download (up to 30 pages; nothing is stored yet).
    if progress.should_stop():
        raise AnalysisInterrupted()

    if not video:
        raise YouTubeVideoNotFound()

    progress.video(video["video_id"], video["title"])


    # =====================================================
    # 4. FETCH COMMENTS
    # =====================================================
    # Fetched before anything is stored: when YouTube fails
    # (comments disabled, quota, network), nothing is written.

    comments = deps.get_video_comments(video_id)

    if progress.should_stop():
        raise AnalysisInterrupted()


    # =====================================================
    # 5. SAVE / GET VIDEO
    # =====================================================

    # Committed on its own (as before): the video row exists even
    # if a later chunk fails, and its unique key is locked only briefly.
    saved_video = create_video(
        db=db,
        youtube_video_id=video["video_id"],
        title=video["title"],
        channel_name=video["channel_name"],
        published_at=video.get("published_at")
    )

    progress.total(len(comments))
    progress.stage(STAGE_ANALYZING)

    analyzed_comments = []

    new_comments_analyzed = 0
    existing_comments = 0

    target_relevant_comments = 0


    # =====================================================
    # 6. PROCESS COMMENTS
    # =====================================================
    # Comments and their analyses are flushed (not committed) one by
    # one: each gets its ID and is visible to the lookups below, so a
    # comment ID that appears twice in one fetch is reused exactly as
    # before. They are committed every deps.commit_chunk_size comments
    # and at the end. If processing fails, only the current chunk is
    # rolled back (the caller closes the session); earlier chunks stay
    # stored and are reused by the next request.

    for position, comment in enumerate(comments, start=1):

        # Stop only between comments: the current, uncommitted
        # chunk is then rolled back by the caller.
        if progress.should_stop():
            raise AnalysisInterrupted()

        # -------------------------------------------------
        # PREPROCESSING
        # -------------------------------------------------

        preprocessing_result = preprocess_comment(
            comment["comment"]
        )

        language = preprocessing_result["language"]

        is_emoji_only = preprocessing_result[
            "is_emoji_only"
        ]

        cleaned_text = preprocessing_result[
            "cleaned_text"
        ]


        # -------------------------------------------------
        # SAVE COMMENT
        # -------------------------------------------------

        saved_comment = create_comment(
            db=db,
            video_id=saved_video.id,
            comment_id=comment["comment_id"],
            author_name=comment["author"],
            comment_text=comment["comment"],
            language=language,
            is_emoji_only=is_emoji_only,
            likes=comment["likes"],
            published_at=comment["published_at"],
            commit=False
        )


        # =================================================
        # TARGET MENTION CHECK
        # =================================================

        target_mentioned = is_target_mentioned(
            cleaned_text,
            target
        )


        # =================================================
        # CHECK EXISTING ANALYSIS
        # =================================================

        existing_sentiment = (
            get_sentiment_by_comment_and_target(
                db=db,
                comment_id=saved_comment.id,
                stance_target=target
            )
        )


        # =================================================
        # ANALYZE COMMENT
        # =================================================

        if existing_sentiment:

            saved_sentiment = existing_sentiment

            existing_comments += 1

        else:

            # ---------------------------------------------
            # GENERAL SENTIMENT
            # ---------------------------------------------

            sentiment_result = deps.analyze_sentiment(
                cleaned_text
            )


            # ---------------------------------------------
            # TARGET-AWARE STANCE
            # ---------------------------------------------

            stance_result = deps.analyze_stance(
                cleaned_text,
                target=target
            )


            # ---------------------------------------------
            # SAVE ANALYSIS
            # ---------------------------------------------

            saved_sentiment = create_sentiment(
                db=db,
                comment_id=saved_comment.id,

                prediction=sentiment_result[
                    "sentiment"
                ],

                confidence=sentiment_result[
                    "confidence"
                ],

                stance=stance_result[
                    "stance"
                ],

                stance_confidence=stance_result[
                    "confidence"
                ],

                stance_target=target,

                model_name=(
                    "cardiffnlp/"
                    "twitter-roberta-base-sentiment-latest"
                ),

                commit=False
            )

            new_comments_analyzed += 1


        # =================================================
        # TARGET RELEVANCE
        # =================================================

        if target_mentioned:

            target_relevant_comments += 1


        # =================================================
        # RESPONSE OBJECT
        # =================================================

        analyzed_comments.append({

            "comment_id": comment["comment_id"],

            "author": comment["author"],

            "comment": comment["comment"],

            "cleaned_text": cleaned_text,

            "language": language,

            "is_emoji_only": is_emoji_only,

            "likes": comment["likes"],

            "published_at": comment["published_at"],

            # ---------------------------------------------
            # SENTIMENT
            # ---------------------------------------------

            "sentiment": saved_sentiment.prediction,

            "confidence": float(
                saved_sentiment.confidence
            ),

            # ---------------------------------------------
            # TARGET
            # ---------------------------------------------

            "stance_target": (
                saved_sentiment.stance_target
            ),

            "stance": saved_sentiment.stance,

            "stance_confidence": (
                float(
                    saved_sentiment.stance_confidence
                )
                if saved_sentiment.stance_confidence
                else None
            ),

            # ---------------------------------------------
            # TARGET RELEVANCE
            # ---------------------------------------------

            "target_relevant": target_mentioned
        })

        # The response item above is built before the commit:
        # committing expires the session's loaded objects.
        progress.processed(position)

        if position % deps.commit_chunk_size == 0:
            db.commit()
            progress.saved(position)

    # Last, partial chunk.
    db.commit()
    progress.saved(len(comments))
    progress.stage(STAGE_SUMMARIZING)


    # =====================================================
    # 7. TARGET-RELEVANT COMMENTS
    # =====================================================

    target_comments = [
        comment
        for comment in analyzed_comments
        if comment["target_relevant"]
    ]


    # =====================================================
    # 8. TARGET SENTIMENT
    # =====================================================

    target_positive = sum(
        1
        for comment in target_comments
        if comment["sentiment"] == "Positive"
    )

    target_neutral = sum(
        1
        for comment in target_comments
        if comment["sentiment"] == "Neutral"
    )

    target_negative = sum(
        1
        for comment in target_comments
        if comment["sentiment"] == "Negative"
    )


    # =====================================================
    # 9. TARGET STANCE
    # =====================================================

    support_count = sum(
        1
        for comment in analyzed_comments
        if comment["stance"] == "Support"
        and comment["target_relevant"]
    )

    oppose_count = sum(
        1
        for comment in analyzed_comments
        if comment["stance"] == "Oppose"
        and comment["target_relevant"]
    )

    neutral_stance_count = sum(
        1
        for comment in analyzed_comments
        if comment["stance"] == "Neutral"
        and comment["target_relevant"]
    )

    uncertain_count = sum(
        1
        for comment in analyzed_comments
        if comment["stance"] == "Uncertain"
        and comment["target_relevant"]
    )

    no_political_stance_count = sum(
        1
        for comment in analyzed_comments
        if not comment["target_relevant"]
    )


    # =====================================================
    # 10. TARGET SUMMARY (consistent dashboard metrics)
    # =====================================================
    # For this video only: comments_analyzed,
    # target_mentions, and sentiment / stance distributions
    # over the comments that mention the target (each adds
    # up to target_mentions). See
    # app/services/target_summary.py.
    # Only computed for supported targets: unknown targets are
    # matched approximately, so no summary is given for them.
    # The target_sentiment / target_stance blocks below are kept
    # unchanged for backward compatibility.

    resolved_target = resolve_target(target)

    if resolved_target is not None:

        target_summary = summarize_target(
            [
                {
                    "mentioned": comment["target_relevant"],
                    "sentiment": comment["sentiment"],
                    "stance": comment["stance"]
                }
                for comment in analyzed_comments
            ],
            target=target,
            resolved_target=resolved_target
        )

        target_summary_unavailable_reason = None

    else:

        target_summary = None

        target_summary_unavailable_reason = (
            "Unsupported target: detailed target metrics are "
            "available for KCR, BRS, Revanth Reddy, BJP and "
            "Congress only"
        )


    # =====================================================
    # 11. FINAL RESPONSE
    # =====================================================

    return {

        "message": (
            "Video, comments, preprocessing, "
            "sentiment and target-aware stance "
            "analysis completed successfully"
        ),

        # -------------------------------------------------
        # TARGET
        # -------------------------------------------------

        "target": target,

        # -------------------------------------------------
        # VIDEO
        # -------------------------------------------------

        "video": {

            "id": saved_video.id,

            "youtube_video_id": (
                saved_video.youtube_video_id
            ),

            "title": saved_video.title,

            "channel_name": (
                saved_video.channel_name
            )
        },

        # -------------------------------------------------
        # TOTAL COMMENTS
        # -------------------------------------------------

        "total_comments": len(
            analyzed_comments
        ),

        # -------------------------------------------------
        # ANALYSIS COUNTS
        # -------------------------------------------------

        "new_comments_analyzed": (
            new_comments_analyzed
        ),

        "existing_comments": (
            existing_comments
        ),

        # -------------------------------------------------
        # TARGET RELEVANCE
        # -------------------------------------------------

        "target_relevant_comments": (
            target_relevant_comments
        ),

        "target_irrelevant_comments": (
            len(analyzed_comments)
            - target_relevant_comments
        ),

        # -------------------------------------------------
        # TARGET SENTIMENT
        # -------------------------------------------------

        "target_sentiment": {

            "target": target,

            "total_analyzed": (
                len(target_comments)
            ),

            "positive": target_positive,

            "neutral": target_neutral,

            "negative": target_negative
        },

        # -------------------------------------------------
        # TARGET STANCE
        # -------------------------------------------------

        "target_stance": {

            "target": target,

            "total_analyzed": (
                len(target_comments)
            ),

            "support": support_count,

            "oppose": oppose_count,

            "neutral": neutral_stance_count,

            "uncertain": uncertain_count,

            "no_political_stance": (
                no_political_stance_count
            )
        },

        # -------------------------------------------------
        # TARGET SUMMARY (this video; see step 10)
        # -------------------------------------------------

        "target_summary": target_summary,

        "target_summary_unavailable_reason": (
            target_summary_unavailable_reason
        ),

        # -------------------------------------------------
        # COMMENTS
        # -------------------------------------------------

        "comments": analyzed_comments
    }
