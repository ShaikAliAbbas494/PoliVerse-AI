from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app import models


# -----------------------------------------
# TRANSACTIONS
# -----------------------------------------
# commit=True (the default) keeps the original behaviour: every new
# row is committed immediately. With commit=False the row is only
# flushed: it gets its database ID and is visible to later queries in
# the same transaction (the session uses autoflush=False), and the
# caller commits. app/routers/youtube_router.py commits comments and
# their analyses in chunks this way.
#
# CONCURRENT INSERTS
# videos.youtube_video_id and comments.comment_id are UNIQUE. Two
# requests for the same video can both find no row and both insert;
# the second insert then fails with IntegrityError. New videos and
# comments are therefore inserted inside a SAVEPOINT: on a conflict
# only the savepoint is rolled back (the caller's other uncommitted
# work is kept) and the row stored by the other request is used. An
# IntegrityError that a re-query does not explain (for example a
# missing required value or a broken foreign key) is re-raised.
#
# sentiments has no unique constraint on (comment_id, stance_target),
# so a concurrent duplicate analysis cannot be detected here; see
# create_sentiment.


def _insert_or_get_existing(db: Session, new_row, find_existing):
    """Insert new_row; on a unique conflict return the existing row.

    Pending changes are flushed BEFORE the savepoint is opened, so an
    error in earlier work surfaces as itself and is never mistaken for
    a conflict on new_row. (begin_nested() would flush them anyway, but
    then inside this try block.)
    """
    db.flush()
    try:
        with db.begin_nested():
            db.add(new_row)
            db.flush()
        return new_row, True
    except IntegrityError:
        existing = find_existing()
        if existing is None:
            raise
        return existing, False


# -----------------------------------------
# VIDEO CRUD
# -----------------------------------------

def get_video_by_youtube_id(
    db: Session,
    youtube_video_id: str
):
    return (
        db.query(models.Video)
        .filter(
            models.Video.youtube_video_id == youtube_video_id
        )
        .first()
    )


def create_video(
    db: Session,
    youtube_video_id: str,
    title: str,
    channel_name: str,
    published_at=None,
    commit: bool = True
):
    """Get or create the video.

    published_at: naive UTC datetime or None. It is stored for a new
    video, and fills an existing video's publication date only while
    that is still NULL; a stored date is never overwritten.
    """
    video = get_video_by_youtube_id(
        db,
        youtube_video_id
    )

    changed = False

    if video is None:
        video, changed = _insert_or_get_existing(
            db,
            models.Video(
                youtube_video_id=youtube_video_id,
                title=title,
                channel_name=channel_name,
                published_at=published_at
            ),
            lambda: get_video_by_youtube_id(db, youtube_video_id)
        )

    if video.published_at is None and published_at is not None:
        video.published_at = published_at
        changed = True

    if changed:
        if commit:
            db.commit()
            db.refresh(video)
        else:
            db.flush()

    return video


# -----------------------------------------
# COMMENT CRUD
# -----------------------------------------

def get_comment_by_comment_id(
    db: Session,
    comment_id: str
):
    return (
        db.query(models.Comment)
        .filter(
            models.Comment.comment_id == comment_id
        )
        .first()
    )


def create_comment(
    db: Session,
    video_id: int,
    comment_id: str,
    author_name: str,
    comment_text: str,
    language: str = "unknown",
    is_emoji_only: bool = False,
    likes: int = 0,
    published_at=None,
    commit: bool = True
):
    existing_comment = get_comment_by_comment_id(
        db,
        comment_id
    )

    if existing_comment:
        return existing_comment

    comment, inserted = _insert_or_get_existing(
        db,
        models.Comment(
            video_id=video_id,
            comment_id=comment_id,
            author_name=author_name,
            comment_text=comment_text,
            language=language,
            is_emoji_only=is_emoji_only,
            likes=likes,
            published_at=published_at
        ),
        lambda: get_comment_by_comment_id(db, comment_id)
    )

    if inserted and commit:
        db.commit()
        db.refresh(comment)

    return comment


# -----------------------------------------
# SENTIMENT CRUD
# -----------------------------------------

def get_sentiment_by_comment_and_target(
    db: Session,
    comment_id: int,
    stance_target: str
):
    return (
        db.query(models.Sentiment)
        .filter(
            models.Sentiment.comment_id == comment_id,
            models.Sentiment.stance_target == stance_target
        )
        .first()
    )


def create_sentiment(
    db: Session,
    comment_id: int,
    prediction: str,
    confidence: float,
    stance: str = None,
    stance_confidence: float = None,
    stance_target: str = None,
    model_name: str = None,
    commit: bool = True
):
    # Known limitation: sentiments has no unique constraint on
    # (comment_id, stance_target). Two concurrent requests analysing the
    # same comment for the same target can both pass this check and
    # store two rows. Preventing that needs a schema migration (unique
    # constraint), deferred to a separately reviewed step.
    existing_sentiment = (
        get_sentiment_by_comment_and_target(
            db=db,
            comment_id=comment_id,
            stance_target=stance_target
        )
    )

    if existing_sentiment:
        return existing_sentiment

    sentiment = models.Sentiment(
        comment_id=comment_id,

        # -------------------------------------
        # GENERAL SENTIMENT
        # -------------------------------------

        prediction=prediction,
        confidence=float(confidence),

        # -------------------------------------
        # TARGET-AWARE POLITICAL STANCE
        # -------------------------------------

        stance_target=stance_target,
        stance=stance,

        stance_confidence=(
            str(stance_confidence)
            if stance_confidence is not None
            else None
        ),

        # -------------------------------------
        # MODEL INFORMATION
        # -------------------------------------

        model_name=model_name
    )

    db.add(sentiment)

    if commit:
        db.commit()
        db.refresh(sentiment)
    else:
        db.flush()

    return sentiment
