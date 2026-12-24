from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session

from app.schemas import YouTubeURL

from app.utils.youtube_utils import extract_video_id

from app.services.youtube_service import (
    get_video_comments,
    get_video_details
)

from app.services.youtube_errors import (
    YouTubeServiceError
)

from app.services.preprocessing_service import (
    preprocess_comment
)

from app.services.sentiment_service import (
    analyze_sentiment
)

from app.services.stance_service import (
    analyze_stance
)

from app.services.target_matcher import (
    mentions_target,
    is_ambiguous_target,
    resolve_target
)

from app.services.target_summary import (
    summarize_target
)

from app.database import get_db

from app.crud import (
    create_video,
    create_comment,
    create_sentiment,
    get_sentiment_by_comment_and_target
)


router = APIRouter(
    prefix="/youtube",
    tags=["YouTube"]
)

# Comments (with their analyses) committed per transaction.
COMMIT_CHUNK_SIZE = 100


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
# YOUTUBE CALLS
# =========================================================
# Known YouTube failures (app/services/youtube_errors.py) become an
# HTTP error with a fixed, safe message. Only YouTubeServiceError is
# caught: any other exception is a bug and stays a 500. The
# HTTPException is raised after the except block, so it carries no
# exception context.

def call_youtube(service_function, video_id):

    try:
        return service_function(video_id)
    except YouTubeServiceError as error:
        failure = error

    raise HTTPException(
        status_code=failure.status_code,
        detail=failure.public_message,
        headers=failure.headers
    )


# =========================================================
# API
# =========================================================

@router.post("/fetch-comments")
def fetch_comments(
    request: YouTubeURL,
    db: Session = Depends(get_db)
):

    # =====================================================
    # 1. VALIDATE TARGET
    # =====================================================

    target = request.target.strip()

    if not target:
        raise HTTPException(
            status_code=400,
            detail="Target leader or party is required"
        )

    # Reject inputs such as "BRS KCR", "KCR vs Revanth" or
    # "Harish Rao BRS": they name several known targets, or a
    # known target plus unrelated words, so the analysis
    # target would be unclear.
    if is_ambiguous_target(target):
        raise HTTPException(
            status_code=400,
            detail=(
                "Enter one leader or party, for example "
                "KCR, BRS, Revanth Reddy, BJP or Congress"
            )
        )


    # =====================================================
    # 2. EXTRACT VIDEO ID
    # =====================================================

    video_id = extract_video_id(request.url)

    if not video_id:
        raise HTTPException(
            status_code=400,
            detail="Invalid YouTube URL"
        )


    # =====================================================
    # 3. GET VIDEO DETAILS
    # =====================================================

    video = call_youtube(get_video_details, video_id)

    if not video:
        raise HTTPException(
            status_code=404,
            detail="Video not found"
        )


    # =====================================================
    # 4. FETCH COMMENTS
    # =====================================================
    # Fetched before anything is stored: when YouTube fails
    # (comments disabled, quota, network), nothing is written.

    comments = call_youtube(get_video_comments, video_id)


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
    # before. They are committed every COMMIT_CHUNK_SIZE comments and
    # at the end. If processing fails, only the current chunk is rolled
    # back (get_db closes the session); earlier chunks stay stored and
    # are reused by the next request.

    for position, comment in enumerate(comments, start=1):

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

            sentiment_result = analyze_sentiment(
                cleaned_text
            )


            # ---------------------------------------------
            # TARGET-AWARE STANCE
            # ---------------------------------------------

            stance_result = analyze_stance(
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
        if position % COMMIT_CHUNK_SIZE == 0:
            db.commit()

    # Last, partial chunk.
    db.commit()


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