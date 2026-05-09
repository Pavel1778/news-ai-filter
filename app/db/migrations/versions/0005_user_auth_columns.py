"""add user auth columns

Revision ID: 0005_user_auth_columns
Revises: 0004_article_edit_cache
Create Date: 2026-05-08
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0005_user_auth_columns"
down_revision = "0004_article_edit_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = _columns("users")
    if "password_hash" not in columns:
        op.add_column("users", sa.Column("password_hash", sa.String(length=512), nullable=True))
    if "last_login_at" not in columns:
        op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    columns = _columns("users")
    if "last_login_at" in columns:
        op.drop_column("users", "last_login_at")
    if "password_hash" in columns:
        op.drop_column("users", "password_hash")


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    return {column["name"] for column in inspect(bind).get_columns(table_name)}
