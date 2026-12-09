"""Database tables."""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Index, Integer, String, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.db.session import Base
from app.utils import utcnow


class UTCDateTime(TypeDecorator):
    """Always store UTC and always return timezone-aware datetimes.

    PostgreSQL does this natively; SQLite (used in tests) drops the timezone,
    so this small wrapper makes both behave the same.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Identity used to avoid duplicates: normalized URL, or "source:id" for
    # posts without a URL. Unique, so the database itself prevents duplicates.
    dedupe_key: Mapped[str] = mapped_column(Text, unique=True)

    source: Mapped[str] = mapped_column(String(30))
    source_id: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(Text)
    discussion_url: Mapped[str | None] = mapped_column(Text)
    publisher: Mapped[str | None] = mapped_column(String(200))
    text: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(200))
    item_type: Mapped[str] = mapped_column(String(20), default="story")
    category: Mapped[str] = mapped_column(String(30), default="Other")

    score: Mapped[int] = mapped_column(Integer, default=0)
    comments_count: Mapped[int] = mapped_column(Integer, default=0)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    collected_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    # Summary: pending -> done | skipped (never retried) | failed (retried with backoff)
    summary: Mapped[dict | None] = mapped_column(JSON)
    summary_status: Mapped[str] = mapped_column(String(10), default="pending")
    summary_note: Mapped[str | None] = mapped_column(String(300))
    summary_provider: Mapped[str | None] = mapped_column(String(50))
    summarized_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Retry bookkeeping for status "failed": how many tries so far, and when the
    # next automatic try is allowed (None = no more automatic tries).
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    __table_args__ = (
        Index("ix_articles_category", "category"),
        Index("ix_articles_published_at", "published_at"),
        Index("ix_articles_summary_status", "summary_status"),
    )
