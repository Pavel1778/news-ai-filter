from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.base import Base  # noqa: E402
from app.models import news, parser, preferences, recommendations, source, user, user_events  # noqa: E402,F401


DEFAULT_SQLITE_URL = "sqlite:///./data/news_ai_filter.db"


def main() -> None:
    args = _parser().parse_args()
    postgres_url = args.postgres_url or os.getenv("DATABASE_URL")
    if not postgres_url or not postgres_url.startswith(("postgresql://", "postgresql+")):
        raise SystemExit("PostgreSQL URL is required. Pass --postgres-url or set DATABASE_URL.")

    sqlite_engine = create_engine(args.sqlite_url, future=True)
    postgres_engine = create_engine(postgres_url, future=True)

    tables = list(Base.metadata.sorted_tables)
    if not args.replace:
        existing = _non_empty_tables(postgres_engine, tables)
        if existing:
            names = ", ".join(existing)
            raise SystemExit(f"Target PostgreSQL is not empty: {names}. Use --replace to overwrite.")

    with postgres_engine.begin() as target:
        if args.replace:
            for table in reversed(tables):
                target.execute(table.delete())

        with sqlite_engine.connect() as source:
            for table in tables:
                rows = [dict(row._mapping) for row in source.execute(select(table))]
                if not rows:
                    continue
                try:
                    target.execute(table.insert(), rows)
                except IntegrityError as exc:
                    raise SystemExit(f"Failed to copy table {table.name}: {exc}") from exc

        _reset_postgres_sequences(target, tables)

    print("SQLite data migrated to PostgreSQL.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Copy PixelNews data from SQLite to PostgreSQL.")
    parser.add_argument("--sqlite-url", default=DEFAULT_SQLITE_URL)
    parser.add_argument("--postgres-url", default=None)
    parser.add_argument("--replace", action="store_true", help="Delete target rows before copying.")
    return parser


def _non_empty_tables(engine: Engine, tables: Iterable) -> list[str]:
    non_empty: list[str] = []
    with engine.connect() as connection:
        for table in tables:
            count = connection.scalar(select(func.count()).select_from(table))
            if count:
                non_empty.append(table.name)
    return non_empty


def _reset_postgres_sequences(connection, tables: Iterable) -> None:
    for table in tables:
        integer_pk = [column for column in table.primary_key.columns if _is_int_column(column)]
        for column in integer_pk:
            table_name = table.name.replace('"', '""')
            column_name = column.name.replace('"', '""')
            connection.execute(
                text(
                    f"""
                    SELECT setval(
                        pg_get_serial_sequence('"{table_name}"', '{column_name}'),
                        COALESCE((SELECT MAX("{column_name}") FROM "{table_name}"), 1),
                        true
                    )
                    """
                )
            )


def _is_int_column(column) -> bool:
    try:
        return column.type.python_type is int
    except NotImplementedError:
        return False


if __name__ == "__main__":
    main()
