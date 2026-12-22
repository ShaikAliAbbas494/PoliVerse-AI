"""
News persistence.

save_news_analysis() inserts the first analysis of an article for a
target and UPDATES that row when the article is reprocessed, so the
database never holds several analyses for the same pair (enforced
by uq_news_analyses_article_target as well).

upsert_article() stores one row per article: the same provider URL
(or the same provider article id) updates the existing row instead of
inserting a duplicate, also when two requests insert it concurrently.

Not imported by main.py or any router yet (see app/news_models.py).
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.news_models import NewsAnalysis, NewsArticle
from app.services.target_matcher import is_ambiguous_target, resolve_target


# Columns refreshed when an already stored article is fetched again.
# article_url, provider and fetched_at (first fetch) never change.
ARTICLE_UPDATE_FIELDS = (
    "source_name",
    "source_url",
    "title",
    "description",
    "language",
    "content_hash",
)


ANALYSIS_FIELDS = (
    "target_mentioned",
    "sentiment",
    "sentiment_confidence",
    "stance",
    "stance_confidence",
    "stance_reason",
    "sentiment_model",
    "stance_method",
)


def canonical_target(target: str) -> str:
    """
    Canonical key of a supported target. Unknown or ambiguous
    targets are rejected (no approximate matching).
    """
    value = (target or "").strip()
    if not value:
        raise ValueError("A target is required.")
    if is_ambiguous_target(value):
        raise ValueError(f"Ambiguous target: {value!r}")
    key = resolve_target(value)
    if key is None:
        raise ValueError(f"Unsupported target: {value!r}")
    return key


def _find(db: Session, article_id: int, key: str):
    return db.execute(
        select(NewsAnalysis).where(
            NewsAnalysis.article_id == article_id,
            NewsAnalysis.target == key,
        )
    ).scalar_one_or_none()


def save_news_analysis(
    db: Session,
    *,
    article_id: int,
    target: str,
    target_mentioned: bool,
    sentiment=None,
    sentiment_confidence=None,
    stance=None,
    stance_confidence=None,
    stance_reason=None,
    sentiment_model=None,
    stance_method=None,
) -> NewsAnalysis:
    """
    Insert or update the analysis of one article for one target.
    Flushes but does not commit (the caller owns the transaction).
    """
    key = canonical_target(target)

    values = {
        "target_mentioned": bool(target_mentioned),
        "sentiment": sentiment,
        "sentiment_confidence": sentiment_confidence,
        "stance": stance,
        "stance_confidence": stance_confidence,
        "stance_reason": stance_reason,
        "sentiment_model": sentiment_model,
        "stance_method": stance_method,
        "analyzed_at": datetime.now(timezone.utc),
    }

    analysis = _find(db, article_id, key)

    if analysis is None:
        try:
            # Savepoint: a concurrent insert of the same pair
            # must not roll back the caller's other work.
            with db.begin_nested():
                analysis = NewsAnalysis(
                    article_id=article_id, target=key, **values
                )
                db.add(analysis)
                db.flush()
            return analysis
        except IntegrityError:
            analysis = _find(db, article_id, key)
            if analysis is None:
                raise

    for field, value in values.items():
        setattr(analysis, field, value)
    db.flush()
    return analysis


# -----------------------------------------
# ARTICLES
# -----------------------------------------

def _find_article(db: Session, provider: str, provider_article_id, article_url: str):
    """The stored row for this article: by provider id first, then by URL."""
    if provider_article_id:
        row = db.execute(
            select(NewsArticle).where(
                NewsArticle.provider == provider,
                NewsArticle.provider_article_id == provider_article_id,
            )
        ).scalar_one_or_none()
        if row is not None:
            return row
    return db.execute(
        select(NewsArticle).where(
            NewsArticle.provider == provider,
            NewsArticle.article_url == article_url,
        )
    ).scalar_one_or_none()


def _refresh(row: NewsArticle, article) -> None:
    for name in ARTICLE_UPDATE_FIELDS:
        setattr(row, name, getattr(article, name))
    # Keep a known publication time rather than replacing it with "unknown".
    if article.published_at is not None:
        row.published_at = article.published_at
    # Record the provider id once; never overwrite a different stored id.
    if row.provider_article_id is None and article.provider_article_id:
        row.provider_article_id = article.provider_article_id


def upsert_article(db: Session, article) -> tuple:
    """
    Insert or update one article (a news_normalizer.NormalizedArticle).
    Returns (row, created). Flushes but does not commit (the caller
    owns the transaction). Concurrent inserts of the same article are
    resolved by the unique constraints: the loser updates the winner's
    row inside a savepoint, without rolling back the caller's work.
    """
    if not article.title or not article.article_url or len(article.content_hash or "") != 64:
        raise ValueError("Article is not normalised (title, URL and content hash are required).")

    row = _find_article(db, article.provider, article.provider_article_id, article.article_url)
    if row is None:
        try:
            with db.begin_nested():
                row = NewsArticle(
                    provider=article.provider,
                    provider_article_id=article.provider_article_id,
                    article_url=article.article_url,
                    author=article.author,
                    published_at=article.published_at,
                    **{name: getattr(article, name) for name in ARTICLE_UPDATE_FIELDS},
                )
                db.add(row)
                db.flush()
            return row, True
        except IntegrityError:
            row = _find_article(db, article.provider, article.provider_article_id, article.article_url)
            if row is None:
                raise

    _refresh(row, article)
    db.flush()
    return row, False
