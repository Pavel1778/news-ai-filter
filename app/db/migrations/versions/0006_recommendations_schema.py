"""add recommendations schema

Revision ID: 0006_recommendations_schema
Revises: 0005_user_auth_columns
Create Date: 2026-05-09
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0006_recommendations_schema"
down_revision = "0005_user_auth_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not _has_table("user_telegram_sessions"):
        op.create_table(
            "user_telegram_sessions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
            sa.Column("phone_masked", sa.String(length=64), nullable=True),
            sa.Column("session_encrypted", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_user_telegram_sessions_user_id", "user_telegram_sessions", ["user_id"])
        op.create_index("ix_user_telegram_sessions_telegram_user_id", "user_telegram_sessions", ["telegram_user_id"])
        op.create_index("ix_user_telegram_sessions_status", "user_telegram_sessions", ["status"])

    if not _has_table("user_source_subscriptions"):
        op.create_table(
            "user_source_subscriptions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("weight", sa.Float(), nullable=False, server_default="1.0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["source_id"], ["sources.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", "source_id", name="uq_user_source_subscription"),
        )
        op.create_index("ix_user_source_subscriptions_user_id", "user_source_subscriptions", ["user_id"])
        op.create_index("ix_user_source_subscriptions_source_id", "user_source_subscriptions", ["source_id"])

    if not _has_table("user_feed_items"):
        op.create_table(
            "user_feed_items",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("article_id", sa.Integer(), nullable=False),
            sa.Column("score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("rank", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("inserted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["article_id"], ["articles.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", "article_id", name="uq_user_feed_item"),
        )
        op.create_index("ix_user_feed_items_user_id", "user_feed_items", ["user_id"])
        op.create_index("ix_user_feed_items_article_id", "user_feed_items", ["article_id"])
        op.create_index("ix_user_feed_items_score", "user_feed_items", ["score"])
        op.create_index("ix_user_feed_items_inserted_at", "user_feed_items", ["inserted_at"])


def downgrade() -> None:
    for table_name in ("user_feed_items", "user_source_subscriptions", "user_telegram_sessions"):
        if _has_table(table_name):
            op.drop_table(table_name)


def _has_table(table_name: str) -> bool:
    return inspect(op.get_bind()).has_table(table_name)
