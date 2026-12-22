"""
News data model (Phase 1). Separate from the YouTube tables.

news_articles   one row per article from a News provider (GNews).
news_analyses   one row per (article, target): sentiment and
                target-aware stance of that article. Reprocessing
                updates the row in place (app/news_crud.py).

No foreign key, column or relationship links these tables to
videos, comments, sentiments or youtube_jobs: article counts and
comment counts are never mixed.

The schema is created ONLY by alembic/versions/0002_news_tables.py
(tests check that both match); main.py no longer creates tables at
startup. The News router (app/routers/news_router.py) is still not
registered in main.py: that is a separate, approved step after the
real database has been upgraded to 0002_news_tables.
"""

from sqlalchemy import (
    TIMESTAMP,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.database import Base


SENTIMENT_LABELS = ("Positive", "Neutral", "Negative")

STANCE_LABELS = (
    "Support",
    "Oppose",
    "Neutral",
    "Uncertain",
    "No Political Stance",
)


def _in_list(column: str, values) -> str:
    quoted = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    return f"{column} IS NULL OR {column} IN ({quoted})"


def _unit_interval(column: str) -> str:
    # NULL is allowed explicitly ("not analysed"); otherwise 0..1.
    return f"{column} IS NULL OR ({column} >= 0 AND {column} <= 1)"


# -----------------------------------------
# NEWS ARTICLE
# -----------------------------------------
class NewsArticle(Base):
    __tablename__ = "news_articles"

    id = Column(Integer, primary_key=True)

    # Provider key, e.g. "gnews".
    provider = Column(String(30), nullable=False)

    # The provider's own article id, when it supplies one.
    provider_article_id = Column(String(255))

    source_name = Column(Text)
    source_url = Column(Text)

    # GNews does not return an author; kept for other providers.
    author = Column(Text)

    title = Column(Text, nullable=False)
    description = Column(Text)
    article_url = Column(Text, nullable=False)
    language = Column(String(10))

    published_at = Column(TIMESTAMP(timezone=True))

    fetched_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    # sha256 (hex) of the normalised title + description. Used to
    # spot the same story under different URLs or providers.
    content_hash = Column(String(64), nullable=False)

    analyses = relationship(
        "NewsAnalysis",
        back_populates="article",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "provider", "article_url",
            name="uq_news_articles_provider_url",
        ),
        Index(
            "uq_news_articles_provider_article_id",
            "provider", "provider_article_id",
            unique=True,
            postgresql_where=text("provider_article_id IS NOT NULL"),
            sqlite_where=text("provider_article_id IS NOT NULL"),
        ),
        Index("ix_news_articles_published_at", "published_at"),
        Index("ix_news_articles_content_hash", "content_hash"),
        CheckConstraint(
            # Bytes, not characters: the unique index has a byte limit.
            "octet_length(article_url) <= 2048",
            name="ck_news_articles_url_length",
        ),
        CheckConstraint(
            "length(content_hash) = 64",
            name="ck_news_articles_content_hash_length",
        ),
    )


# -----------------------------------------
# NEWS ANALYSIS (one per article and target)
# -----------------------------------------
class NewsAnalysis(Base):
    __tablename__ = "news_analyses"

    id = Column(Integer, primary_key=True)

    article_id = Column(
        Integer,
        ForeignKey(
            "news_articles.id",
            ondelete="CASCADE",
            name="fk_news_analyses_article_id",
        ),
        nullable=False,
    )

    # Canonical target key from app.services.target_matcher
    # (e.g. "revanth reddy", "congress"), so spellings such as
    # "Congress" / "CONGRESS" are never stored separately.
    target = Column(String(100), nullable=False)

    target_mentioned = Column(Boolean, nullable=False)

    sentiment = Column(String(20))
    sentiment_confidence = Column(Float)

    stance = Column(String(30))
    # Heuristic rule score in 0..1, NOT a probability.
    stance_confidence = Column(Float)
    stance_reason = Column(Text)

    sentiment_model = Column(String(100))
    stance_method = Column(String(50))

    analyzed_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    article = relationship("NewsArticle", back_populates="analyses")

    __table_args__ = (
        UniqueConstraint(
            "article_id", "target",
            name="uq_news_analyses_article_target",
        ),
        Index("ix_news_analyses_target", "target"),
        CheckConstraint(
            _in_list("sentiment", SENTIMENT_LABELS),
            name="ck_news_analyses_sentiment",
        ),
        CheckConstraint(
            _in_list("stance", STANCE_LABELS),
            name="ck_news_analyses_stance",
        ),
        CheckConstraint(
            _unit_interval("sentiment_confidence"),
            name="ck_news_analyses_sentiment_confidence",
        ),
        CheckConstraint(
            _unit_interval("stance_confidence"),
            name="ck_news_analyses_stance_confidence",
        ),
        # A confidence without its label is meaningless.
        CheckConstraint(
            "sentiment IS NOT NULL OR sentiment_confidence IS NULL",
            name="ck_news_analyses_sentiment_confidence_label",
        ),
        CheckConstraint(
            "stance IS NOT NULL OR stance_confidence IS NULL",
            name="ck_news_analyses_stance_confidence_label",
        ),
    )
