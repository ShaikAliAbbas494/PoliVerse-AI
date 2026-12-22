"""YouTube baseline: the live PoliVerse schema as it exists today.

Revision ID: 0001_youtube_baseline
Revises:
Create Date: 2026-12-11

Written BY HAND from the live PostgreSQL schema (read-only inspection),
NOT generated from app/models.py: the live tables were created with
hand-written SQL and differ from models.py (nullable title / video_id,
constraint names *_key, no ix_* indexes, VARCHAR stance_confidence,
youtube_jobs defaults). See docs/database.md.

Column order, types, nullability, defaults and constraint names match
the live database, so a database created by this revision can be
compared object by object with the live one (scripts/db/check_baseline.py).

EXISTING DATABASE: never run this revision. Back it up, verify the
backup and the baseline, then `alembic stamp 0001_youtube_baseline`.
The guard below refuses to run if any YouTube table already exists.

This revision does not import app.models on purpose: models may change,
a migration must not.
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


revision: str = "0001_youtube_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


YOUTUBE_TABLES = ("videos", "comments", "sentiments", "youtube_jobs")

NOW = sa.text("CURRENT_TIMESTAMP")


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
    """Create the YouTube tables on an EMPTY database only."""

    # Offline (--sql) mode only prints SQL: there is no database to inspect.
    existing = [] if context.is_offline_mode() else _existing_tables(YOUTUBE_TABLES)
    if existing:
        raise RuntimeError(
            f"Existing PoliVerse tables found: {existing}. The baseline "
            "must not run on an existing database. Back it up, verify the "
            "backup, run scripts/db/check_baseline.py, then use "
            "`alembic stamp 0001_youtube_baseline` (docs/database.md)."
        )

    op.create_table(
        "videos",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("youtube_video_id", sa.String(100), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("channel_name", sa.Text(), nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=False), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=False), server_default=NOW, nullable=True),
        sa.PrimaryKeyConstraint("id", name="videos_pkey"),
        sa.UniqueConstraint("youtube_video_id", name="videos_youtube_video_id_key"),
    )

    op.create_table(
        "comments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("video_id", sa.Integer(), nullable=True),
        sa.Column("comment_id", sa.String(100), nullable=True),
        sa.Column("author_name", sa.Text(), nullable=True),
        sa.Column("comment_text", sa.Text(), nullable=True),
        sa.Column("language", sa.String(30), nullable=True),
        sa.Column("sentiment", sa.String(20), nullable=True),
        sa.Column("likes", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=False), nullable=True),
        sa.Column("is_emoji_only", sa.Boolean(), server_default=sa.text("false"), nullable=True),
        sa.PrimaryKeyConstraint("id", name="comments_pkey"),
        sa.ForeignKeyConstraint(["video_id"], ["videos.id"], name="comments_video_id_fkey"),
        sa.UniqueConstraint("comment_id", name="comments_comment_id_key"),
    )

    op.create_table(
        "sentiments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("comment_id", sa.Integer(), nullable=True),
        sa.Column("prediction", sa.String(20), nullable=True),
        sa.Column("confidence", sa.Double(), nullable=True),
        sa.Column("model_name", sa.String(100), nullable=True),
        sa.Column("analyzed_at", sa.TIMESTAMP(timezone=False), server_default=NOW, nullable=True),
        sa.Column("stance", sa.String(30), nullable=True),
        sa.Column("stance_confidence", sa.String(20), nullable=True),
        sa.Column("stance_target", sa.String(100), nullable=True),
        sa.PrimaryKeyConstraint("id", name="sentiments_pkey"),
        sa.ForeignKeyConstraint(["comment_id"], ["comments.id"], name="sentiments_comment_id_fkey"),
    )

    op.create_table(
        "youtube_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("youtube_video_id", sa.String(100), nullable=False),
        sa.Column("youtube_url", sa.Text(), nullable=False),
        sa.Column("video_title", sa.Text(), nullable=True),
        sa.Column("channel_name", sa.Text(), nullable=True),
        sa.Column("fetch_status", sa.String(20), server_default=sa.text("'Pending'"), nullable=True),
        sa.Column("comments_fetched", sa.Integer(), server_default=sa.text("0"), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=False), server_default=NOW, nullable=True),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=False), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="youtube_jobs_pkey"),
    )


def downgrade() -> None:
    """Never: this would drop every YouTube table and its data."""
    raise RuntimeError(
        "The YouTube baseline cannot be downgraded: it would drop the "
        "videos, comments, sentiments and youtube_jobs tables."
    )
