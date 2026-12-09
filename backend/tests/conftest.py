"""Shared test helpers. Everything runs offline: HTTP is mocked with respx and the
database is an in-memory SQLite instead of PostgreSQL."""

import os
from datetime import UTC, datetime

import pytest

# `app.main` builds an app at import time, which needs DATABASE_URL. Tests never
# touch the real database, so give them a throw-away default.
os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient  # noqa: E402

from app.collectors.base import BaseCollector, CollectionResult
from app.config import Settings
from app.main import create_app
from app.schemas.article import RawArticle
from app.schemas.summary import SummaryDraft
from app.summarizer.base import LLMProvider, SummaryRequest
from app.summarizer.content import UNREADABLE, FetchResult


def make_settings(**overrides) -> Settings:
    base = {
        "database_url": "sqlite://",
        "scheduler_enabled": False,
        "llm_provider": "none",
        "llm_delay_seconds": 0,
        "_env_file": None,
    }
    base.update(overrides)
    return Settings(**base)


def make_raw(n: int = 1, **overrides) -> RawArticle:
    data = {
        "title": f"Story number {n} about something unique {n * 7919}",
        "url": f"https://example.com/post-{n}",
        "source": "hackernews",
        "source_id": str(n),
        "published_at": datetime.now(UTC),
        "score": 10 * n,
        "text": None,
    }
    data.update(overrides)
    return RawArticle(**data)


class FakeCollector(BaseCollector):
    def __init__(self, name: str, articles=None, error: Exception | None = None):
        self.source_name = name
        self._articles = articles or []
        self._error = error

    async def collect(self, limit=None) -> CollectionResult:
        if self._error:
            raise self._error
        return CollectionResult(articles=list(self._articles))


GOOD_SUMMARY = {
    "what_happened": "A thing happened.",
    "what_is_new": "It is new.",
    "key_points": ["Point one", "Point two", "Point three"],
    "why_it_matters": "It matters.",
    "who_should_care": "Developers.",
}


class FakeProvider(LLMProvider):
    """Returns canned replies one by one (a dict, a SummaryDraft, or an exception to raise).

    The LAST reply repeats forever, which keeps simple tests short.
    """

    name = "fake"
    model = "fake-model"

    def __init__(self, replies=None):
        self.replies = list(replies if replies is not None else [dict(GOOD_SUMMARY)])
        self.calls = 0
        self.requests: list[SummaryRequest] = []
        self.corrections: list[str] = []

    async def generate_summary(
        self, request: SummaryRequest, *, correction: str = ""
    ) -> SummaryDraft:
        self.calls += 1
        self.requests.append(request)
        self.corrections.append(correction)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, SummaryDraft) else SummaryDraft(**reply)


class FakeFetcher:
    """Stands in for ArticleTextFetcher. `text=None` means the page could not be read."""

    def __init__(self, text: str | None = None, failure: str | None = None, detail: str = ""):
        self.text = text
        self.failure = failure or UNREADABLE
        self.detail = detail or "No readable article text found."
        self.urls: list[str] = []

    async def fetch_article(self, url: str) -> FetchResult:
        self.urls.append(url)
        if self.text:
            return FetchResult(text=self.text, method="fake")
        return FetchResult(failure=self.failure, detail=self.detail)


async def no_sleep(_seconds: float) -> None:
    """Replaces asyncio.sleep so retry/backoff tests run instantly."""


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
