"""add ingestion cursors and raw payload

Revision ID: 0002_ingestion_state
Revises: 0001_initial
Create Date: 2026-04-27
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0002_ingestion_state"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("last_parsed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sources", sa.Column("last_message_id", sa.Integer(), nullable=True))
    op.add_column("articles", sa.Column("raw_payload", sa.Text(), nullable=False, server_default=""))
    op.create_index("ix_sources_last_parsed_at", "sources", ["last_parsed_at"])
    op.create_index("ix_sources_last_message_id", "sources", ["last_message_id"])
    op.create_index("ix_articles_text_hash", "articles", ["text_hash"])
    op.create_index("ix_articles_source_url", "articles", ["source_url"])
    op.create_index("ix_articles_source_status_published", "articles", ["source_id", "status", "published_at"])


def downgrade() -> None:
    op.drop_index("ix_articles_source_status_published", table_name="articles")
    op.drop_index("ix_articles_source_url", table_name="articles")
    op.drop_index("ix_articles_text_hash", table_name="articles")
    op.drop_index("ix_sources_last_message_id", table_name="sources")
    op.drop_index("ix_sources_last_parsed_at", table_name="sources")
    op.drop_column("articles", "raw_payload")
    op.drop_column("sources", "last_message_id")
    op.drop_column("sources", "last_parsed_at")
