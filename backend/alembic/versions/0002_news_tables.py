"""News tables: news_articles and news_analyses.

Revision ID: 0002_news_tables
Revises: 0001_youtube_baseline
Create Date: 2026-12-11

Creates ONLY the two News tables. No YouTube table is read, altered or
referenced. Must stay identical to app/news_models.py (tested).

downgrade() drops only these two tables (and their stored articles).
On a protected database it needs separate approval:
-x approve_news_downgrade=<database> (alembic/env.py).
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


revision: str = "0002_news_tables"
down_revision: Union[str, Sequence[str], None] = "0001_youtube_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEWS_TABLES = ("news_articles", "news_analyses")

NOW = sa.text("CURRENT_TIMESTAMP")

SENTIMENT_LABELS = ("Positive", "Neutral", "Negative")
STANCE_LABELS = ("Support", "Oppose", "Neutral", "Uncertain", "No Political Stance")


def _in_list(column, values):
    quoted = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    return f"{column} IS NULL OR {column} IN ({quoted})"


def _unit_interval(column):
    return f"{column} IS NULL OR ({column} >= 0 AND {column} <= 1)"


def _existing_tables(names):
    """
    Tables of these names the unqualified SQL would see. PostgreSQL:
    resolved through the whole search_path (not only the schema new
    tables go to), so YouTube tables in "public" are found even when
    another schema comes first.
    """
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        return sorted(
            name for name in names
            if bind.execute(sa.text("SELECT to_regclass(:name)"), {"name": name}).scalar()
            is not None
        )
    return sorted(set(names) & set(sa.inspect(bind).get_table_names()))


def upgrade() -> None:
    # Offline (--sql) mode only prints SQL: there is no database to inspect.
    existing = [] if context.is_offline_mode() else _existing_tables(NEWS_TABLES)
    if existing:
        raise RuntimeError(
            f"News tables already exist: {existing}. They were probably "
            "created outside Alembic (Base.metadata.create_all); refusing "
            "to continue (docs/database.md)."
        )

    op.create_table(
        "news_articles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("provider_article_id", sa.String(255), nullable=True),
        sa.Column("source_name", sa.Text(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("article_url", sa.Text(), nullable=False),
        sa.Column("language", sa.String(10), nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("fetched_at", sa.TIMESTAMP(timezone=True), server_default=NOW, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="news_articles_pkey"),
        sa.UniqueConstraint("provider", "article_url", name="uq_news_articles_provider_url"),
        # Bytes, not characters: the unique index on (provider, article_url)
        # has a byte limit (~2700) that long non-ASCII URLs would exceed.
        sa.CheckConstraint("octet_length(article_url) <= 2048", name="ck_news_articles_url_length"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_news_articles_content_hash_length"),
    )
    op.create_index(
        "uq_news_articles_provider_article_id",
        "news_articles",
        ["provider", "provider_article_id"],
        unique=True,
        postgresql_where=sa.text("provider_article_id IS NOT NULL"),
        sqlite_where=sa.text("provider_article_id IS NOT NULL"),
    )
    op.create_index("ix_news_articles_published_at", "news_articles", ["published_at"])
    op.create_index("ix_news_articles_content_hash", "news_articles", ["content_hash"])

    op.create_table(
        "news_analyses",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("article_id", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(100), nullable=False),
        sa.Column("target_mentioned", sa.Boolean(), nullable=False),
        sa.Column("sentiment", sa.String(20), nullable=True),
        sa.Column("sentiment_confidence", sa.Float(), nullable=True),
        sa.Column("stance", sa.String(30), nullable=True),
        sa.Column("stance_confidence", sa.Float(), nullable=True),
        sa.Column("stance_reason", sa.Text(), nullable=True),
        sa.Column("sentiment_model", sa.String(100), nullable=True),
        sa.Column("stance_method", sa.String(50), nullable=True),
        sa.Column("analyzed_at", sa.TIMESTAMP(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name="news_analyses_pkey"),
        sa.ForeignKeyConstraint(
            ["article_id"], ["news_articles.id"],
            name="fk_news_analyses_article_id", ondelete="CASCADE",
        ),
        sa.UniqueConstraint("article_id", "target", name="uq_news_analyses_article_target"),
        sa.CheckConstraint(_in_list("sentiment", SENTIMENT_LABELS), name="ck_news_analyses_sentiment"),
        sa.CheckConstraint(_in_list("stance", STANCE_LABELS), name="ck_news_analyses_stance"),
        sa.CheckConstraint(_unit_interval("sentiment_confidence"), name="ck_news_analyses_sentiment_confidence"),
        sa.CheckConstraint(_unit_interval("stance_confidence"), name="ck_news_analyses_stance_confidence"),
        sa.CheckConstraint(
            "sentiment IS NOT NULL OR sentiment_confidence IS NULL",
            name="ck_news_analyses_sentiment_confidence_label",
        ),
        sa.CheckConstraint(
            "stance IS NOT NULL OR stance_confidence IS NULL",
            name="ck_news_analyses_stance_confidence_label",
        ),
    )
    op.create_index("ix_news_analyses_target", "news_analyses", ["target"])


def downgrade() -> None:
    # Set by alembic/env.py only after its safety checks passed.
    config = getattr(context, "config", None)
    safety = (config.attributes.get("poliverse_safety") if config else None) or {}
    if not (safety.get("checked") and safety.get("news_downgrade_approved")):
        raise RuntimeError(
            "News downgrade refused: it must run through alembic/env.py "
            "with approval (-x approve_news_downgrade=<database> on a "
            "protected database)."
        )

    op.drop_index("ix_news_analyses_target", table_name="news_analyses")
    op.drop_table("news_analyses")
    op.drop_index("ix_news_articles_content_hash", table_name="news_articles")
    op.drop_index("ix_news_articles_published_at", table_name="news_articles")
    op.drop_index("uq_news_articles_provider_article_id", table_name="news_articles")
    op.drop_table("news_articles")
