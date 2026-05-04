"""add article edit cache

Revision ID: 0004_article_edit_cache
Revises: 0003_production_parser_schema
Create Date: 2026-05-02
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0004_article_edit_cache"
down_revision = "0003_production_parser_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "article_edit_cache",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id"), nullable=False),
        sa.Column("summary_size", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("bullets_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("generated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "article_id",
            "summary_size",
            "provider",
            "model",
            "prompt_version",
            name="uq_article_edit_cache_variant",
        ),
    )
    op.create_index("ix_article_edit_cache_id", "article_edit_cache", ["id"])
    op.create_index("ix_article_edit_cache_article_id", "article_edit_cache", ["article_id"])


def downgrade() -> None:
    op.drop_index("ix_article_edit_cache_article_id", table_name="article_edit_cache")
    op.drop_index("ix_article_edit_cache_id", table_name="article_edit_cache")
    op.drop_table("article_edit_cache")
