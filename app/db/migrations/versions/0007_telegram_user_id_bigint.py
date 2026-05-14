"""store telegram user ids as bigint

Revision ID: 0007_telegram_user_id_bigint
Revises: 0006_recommendations_schema
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0007_telegram_user_id_bigint"
down_revision = "0006_recommendations_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not _has_table("user_telegram_sessions"):
        return
    op.alter_column(
        "user_telegram_sessions",
        "telegram_user_id",
        existing_type=sa.Integer(),
        type_=sa.BigInteger(),
        existing_nullable=True,
    )


def downgrade() -> None:
    if not _has_table("user_telegram_sessions"):
        return
    op.alter_column(
        "user_telegram_sessions",
        "telegram_user_id",
        existing_type=sa.BigInteger(),
        type_=sa.Integer(),
        existing_nullable=True,
    )


def _has_table(table_name: str) -> bool:
    return inspect(op.get_bind()).has_table(table_name)
