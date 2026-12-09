"""The shared data models.

Every collector (Hacker News, RSS, GitHub) converts its own messy format into
`RawArticle`. After processing (cleaning, categorizing, deduplicating) it
becomes a `ProcessedArticle`, which is what gets stored in the database.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl

from app.schemas.summary import Summary

ItemType = Literal["story", "ask_hn", "show_hn", "news", "repo"]

CATEGORIES: list[str] = [
    "AI",
    "Machine Learning",
    "Python",
    "Web Development",
    "Cloud",
    "Cybersecurity",
    "Startups",
    "Developer Tools",
    "Other",
]


class RawArticle(BaseModel):
    title: str
    # None for text-only posts like "Ask HN" that have no external link.
    url: HttpUrl | None = None
    # Where people discuss it (for HN: the news.ycombinator.com item page).
    discussion_url: HttpUrl | None = None
    source: str  # which collector: "hackernews", "rss", "github"
    source_id: str  # the id inside that source, e.g. "42424242"
    publisher: str | None = None  # who published it, e.g. "TechCrunch"
    published_at: datetime | None = None
    score: int = 0  # HN points / GitHub stars; 0 for RSS
    author: str | None = None
    comments_count: int = 0
    # Body text or description if the source provides it. Used for AI summaries.
    text: str | None = None
    item_type: ItemType = "story"
    # A category suggested by the source (e.g. the RSS query "cybersecurity").
    category_hint: str | None = None


class ProcessedArticle(RawArticle):
    category: str = "Other"
    dedupe_key: str


class NewsResponse(BaseModel):
    """Response of the raw Phase-1 endpoint /news/hackernews."""

    source: str
    feed: str
    count: int
    # Items we couldn't use (deleted, dead, failed to fetch). Useful for debugging.
    skipped: int = Field(default=0, ge=0)
    articles: list[RawArticle]


class ArticleOut(BaseModel):
    """What the dashboard API returns for one article."""

    id: int
    title: str
    url: str | None
    discussion_url: str | None
    source: str
    publisher: str | None
    published_at: datetime | None
    collected_at: datetime
    score: int
    comments_count: int
    category: str
    item_type: str
    snippet: str | None  # short plain-text preview, used when there's no summary
    summary: Summary | None
    summary_status: str
    summary_note: str | None


class ArticleListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[ArticleOut]


class CategoryCount(BaseModel):
    name: str
    count: int


class TrendingTopic(BaseModel):
    topic: str
    mentions: int
