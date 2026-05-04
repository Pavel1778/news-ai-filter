"""production parser schema

Revision ID: 0003_production_parser_schema
Revises: 0002_ingestion_state
Create Date: 2026-04-29
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0003_production_parser_schema"
down_revision = "0002_ingestion_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("name", sa.String(length=255), nullable=True))
    op.add_column("sources", sa.Column("url", sa.String(length=1024), nullable=True))
    op.add_column("sources", sa.Column("rss_url", sa.String(length=1024), nullable=True))
    op.add_column("sources", sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sources", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column(
        "sources",
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_sources_last_success_at", "sources", ["last_success_at"])

    op.add_column("articles", sa.Column("external_id", sa.String(length=512), nullable=True))
    op.add_column("articles", sa.Column("url", sa.String(length=1024), nullable=True))
    op.add_column("articles", sa.Column("canonical_url", sa.String(length=1024), nullable=True))
    op.add_column("articles", sa.Column("image_url", sa.String(length=1024), nullable=True))
    op.add_column("articles", sa.Column("search_vector", sa.Text(), nullable=False, server_default=""))
    op.add_column("articles", sa.Column("embedding", sa.Text(), nullable=True))
    op.add_column("articles", sa.Column("keywords", sa.Text(), nullable=False, server_default=""))
    op.add_column("articles", sa.Column("entities", sa.Text(), nullable=False, server_default=""))
    op.add_column("articles", sa.Column("author", sa.String(length=255), nullable=True))
    op.add_column(
        "articles",
        sa.Column("published_at_is_estimated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("articles", sa.Column("reject_reason", sa.Text(), nullable=True))
    op.add_column("articles", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_articles_external_id", "articles", ["external_id"])
    op.create_index("ix_articles_url", "articles", ["url"])
    op.create_index("ix_articles_canonical_url", "articles", ["canonical_url"])
    op.create_index("ix_articles_content_hash", "articles", ["content_hash"])
    op.create_index("ix_articles_telegram_channel_id", "articles", ["telegram_channel_id"])
    op.create_index("ix_articles_telegram_message_id", "articles", ["telegram_message_id"])

    op.create_table(
        "parser_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period", sa.String(length=64), nullable=False),
        sa.Column("date_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("date_to", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("sources_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("articles_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("articles_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("articles_skipped_duplicates", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("articles_rejected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("logs_json", sa.Text(), nullable=False, server_default="[]"),
    )
    op.create_index("ix_parser_runs_id", "parser_runs", ["id"])
    op.create_index("ix_parser_runs_status", "parser_runs", ["status"])

    op.create_table(
        "parser_errors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("parser_run_id", sa.Integer(), sa.ForeignKey("parser_runs.id"), nullable=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("sources.id"), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("error_type", sa.String(length=128), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_parser_errors_id", "parser_errors", ["id"])
    op.create_index("ix_parser_errors_parser_run_id", "parser_errors", ["parser_run_id"])
    op.create_index("ix_parser_errors_source_id", "parser_errors", ["source_id"])


def downgrade() -> None:
    op.drop_index("ix_parser_errors_source_id", table_name="parser_errors")
    op.drop_index("ix_parser_errors_parser_run_id", table_name="parser_errors")
    op.drop_index("ix_parser_errors_id", table_name="parser_errors")
    op.drop_table("parser_errors")
    op.drop_index("ix_parser_runs_status", table_name="parser_runs")
    op.drop_index("ix_parser_runs_id", table_name="parser_runs")
    op.drop_table("parser_runs")

    op.drop_index("ix_articles_telegram_message_id", table_name="articles")
    op.drop_index("ix_articles_telegram_channel_id", table_name="articles")
    op.drop_index("ix_articles_content_hash", table_name="articles")
    op.drop_index("ix_articles_canonical_url", table_name="articles")
    op.drop_index("ix_articles_url", table_name="articles")
    op.drop_index("ix_articles_external_id", table_name="articles")
    op.drop_column("articles", "content_hash")
    op.drop_column("articles", "reject_reason")
    op.drop_column("articles", "published_at_is_estimated")
    op.drop_column("articles", "author")
    op.drop_column("articles", "entities")
    op.drop_column("articles", "keywords")
    op.drop_column("articles", "embedding")
    op.drop_column("articles", "search_vector")
    op.drop_column("articles", "image_url")
    op.drop_column("articles", "canonical_url")
    op.drop_column("articles", "url")
    op.drop_column("articles", "external_id")

    op.drop_index("ix_sources_last_success_at", table_name="sources")
    op.drop_column("sources", "error_count")
    op.drop_column("sources", "last_error")
    op.drop_column("sources", "last_success_at")
    op.drop_column("sources", "rss_url")
    op.drop_column("sources", "url")
    op.drop_column("sources", "name")
