"""A tiny, safe schema upgrade for people who already have a database.

`Base.metadata.create_all()` creates MISSING TABLES but never adds a column to a
table that already exists. When we add columns (retry_count, next_retry_at) an
existing PostgreSQL database would break. So after create_all we compare the
table with the model and run `ALTER TABLE ... ADD COLUMN` for anything missing.
It is idempotent: running it twice does nothing the second time.

For a larger project, replace this with Alembic migrations.
"""

import logging

from sqlalchemy import Engine, inspect, text

from app.db.models import Article
from app.db.session import Base

logger = logging.getLogger(__name__)

# (table, column, extra SQL after the type)
_ADDED_COLUMNS = [
    ("articles", "retry_count", "NOT NULL DEFAULT 0"),
    ("articles", "next_retry_at", ""),
]


def ensure_schema(engine: Engine) -> list[str]:
    """Create missing tables and add missing columns. Returns what was added."""
    Base.metadata.create_all(engine)
    added: list[str] = []
    inspector = inspect(engine)
    for table, column, extra in _ADDED_COLUMNS:
        existing = {c["name"] for c in inspector.get_columns(table)}
        if column in existing:
            continue
        column_type = Article.__table__.c[column].type.compile(dialect=engine.dialect)
        with engine.begin() as connection:
            connection.execute(
                text(f"ALTER TABLE {table} ADD COLUMN {column} {column_type} {extra}")
            )
        added.append(f"{table}.{column}")
        logger.info("Schema upgrade: added column %s.%s", table, column)
    return added
