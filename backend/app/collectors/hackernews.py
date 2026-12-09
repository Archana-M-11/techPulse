"""Hacker News collector.

How the HN API works (https://github.com/HackerNews/API):
  1. GET /v0/topstories.json  -> a list of story IDs, e.g. [101, 102, 103, ...]
  2. GET /v0/item/<id>.json   -> the full details of ONE item (title, url, score...)

So to get 20 stories we make 1 request for the IDs + 20 requests for the items.
Doing those 20 one after another would be slow, so we run them concurrently
(with a cap, so we don't hammer the API).
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import ValidationError

from app.collectors.base import BaseCollector, CollectionResult, CollectorError
from app.config import Settings
from app.schemas.article import ItemType, RawArticle

logger = logging.getLogger(__name__)

# Our friendly feed names -> HN endpoint names.
FEEDS: dict[str, str] = {
    "top": "topstories",
    "new": "newstories",
    "best": "beststories",
}


class HackerNewsCollector(BaseCollector):
    source_name = "hackernews"

    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        # The client is passed in (not created here) so the app can reuse one
        # connection pool, and so tests can inject a fake one.
        self._client = client
        self._settings = settings

    # ---- public API -------------------------------------------------------

    async def collect(self, limit: int | None = None, feed: str = "top") -> CollectionResult:
        if feed not in FEEDS:
            raise ValueError(f"Unknown feed '{feed}'. Choose from: {', '.join(FEEDS)}")

        limit = limit or self._settings.hn_collect_limit
        ids = await self._fetch_story_ids(feed)
        ids = ids[:limit]
        if not ids:
            return CollectionResult()

        # Semaphore = "at most N of these run at the same time".
        semaphore = asyncio.Semaphore(self._settings.hn_max_concurrency)
        items = await asyncio.gather(*(self._fetch_item(i, semaphore) for i in ids))

        # Every single item failing means HN itself is the problem, not the data.
        if all(item is None for item in items) and ids:
            raise CollectorError("Hacker News returned no usable items (all requests failed)")

        articles: list[RawArticle] = []
        skipped = 0
        for item in items:
            article = self._to_article(item) if item else None
            if article is None:
                skipped += 1
            else:
                articles.append(article)

        logger.info("HN '%s': %d articles, %d skipped", feed, len(articles), skipped)
        return CollectionResult(articles=articles, skipped=skipped)

    # ---- HTTP helpers -----------------------------------------------------

    async def _get_json(self, path: str) -> Any:
        url = f"{self._settings.hn_base_url}/{path}"
        try:
            response = await self._client.get(url, timeout=self._settings.hn_request_timeout)
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as exc:
            raise CollectorError(f"Timed out calling {url}") from exc
        except httpx.HTTPStatusError as exc:
            raise CollectorError(f"{url} returned HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise CollectorError(f"Network error calling {url}: {exc}") from exc
        except ValueError as exc:  # response body wasn't valid JSON
            raise CollectorError(f"{url} returned invalid JSON") from exc

    async def _fetch_story_ids(self, feed: str) -> list[int]:
        data = await self._get_json(f"{FEEDS[feed]}.json")
        if not isinstance(data, list):
            raise CollectorError("Unexpected response format for story list")
        return [i for i in data if isinstance(i, int)]

    async def _fetch_item(self, item_id: int, semaphore: asyncio.Semaphore) -> dict | None:
        """Fetch one item. A failure here returns None instead of crashing
        the whole request: one bad story shouldn't hide the other 19."""
        async with semaphore:
            try:
                data = await self._get_json(f"item/{item_id}.json")
            except CollectorError as exc:
                logger.warning("Skipping item %s: %s", item_id, exc)
                return None
        return data if isinstance(data, dict) else None  # HN returns null for missing items

    # ---- mapping ----------------------------------------------------------

    def _to_article(self, item: dict) -> RawArticle | None:
        """Convert a raw HN item into a RawArticle, or None if it's unusable."""
        if item.get("deleted") or item.get("dead"):
            return None
        if item.get("type") != "story":  # skip jobs, polls, comments
            return None

        title = (item.get("title") or "").strip()
        if not title:
            return None

        item_id = item.get("id")
        if item_id is None:
            return None

        timestamp = item.get("time")
        published_at = (
            datetime.fromtimestamp(timestamp, tz=UTC)
            if isinstance(timestamp, (int, float))
            else None
        )

        try:
            return RawArticle(
                title=title,
                url=item.get("url") or None,  # missing for Ask HN / text posts
                discussion_url=self._settings.hn_item_url.format(id=item_id),
                source=self.source_name,
                source_id=str(item_id),
                published_at=published_at,
                score=item.get("score") or 0,
                author=item.get("by"),
                comments_count=item.get("descendants") or 0,
                text=item.get("text"),
                item_type=_detect_item_type(title),
            )
        except ValidationError as exc:
            # e.g. a malformed URL. Skip this story rather than fail the request.
            logger.warning("Skipping item %s: invalid data (%s)", item_id, exc.errors()[0]["msg"])
            return None


def _detect_item_type(title: str) -> ItemType:
    lowered = title.lower()
    if lowered.startswith("ask hn"):
        return "ask_hn"
    if lowered.startswith("show hn"):
        return "show_hn"
    return "story"
