"""RSS collector (Google News search feeds + direct publisher feeds).

RSS is just XML: a list of <item>s with a title, link, date and description.
We download the XML with httpx (async, with timeouts) and let `feedparser`
turn it into Python objects.

Two flavours of feeds are used:
  * Google News search feeds - one per topic. Good coverage, but the link
    points at a Google redirect and the description is only a headline.
  * Direct publisher feeds (TechCrunch, Ars Technica...) - real article links
    and usually a real description, so summaries are much better.
"""

import asyncio
import logging
from dataclasses import dataclass
from urllib.parse import quote_plus

import feedparser
import httpx

from app.collectors.base import BaseCollector, CollectionResult, CollectorError
from app.config import Settings
from app.schemas.article import RawArticle
from app.utils import struct_time_to_datetime

logger = logging.getLogger(__name__)

GOOGLE_NEWS_SEARCH = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


@dataclass(frozen=True)
class FeedSpec:
    name: str
    url: str
    category_hint: str | None = None
    publisher: str | None = None  # fixed publisher name for direct feeds


def google_news_feed(query: str, category_hint: str | None) -> FeedSpec:
    # "when:1d" is a Google News operator meaning "published in the last day".
    url = GOOGLE_NEWS_SEARCH.format(q=quote_plus(f"{query} when:1d"))
    return FeedSpec(name=f"Google News: {query}", url=url, category_hint=category_hint)


# Edit this list to add or remove feeds. The category hint is only used when
# the keyword categorizer finds nothing in the article itself.
DEFAULT_FEEDS: list[FeedSpec] = [
    google_news_feed("artificial intelligence", "AI"),
    google_news_feed("machine learning", "Machine Learning"),
    google_news_feed("Python programming", "Python"),
    google_news_feed("web development", "Web Development"),
    google_news_feed("cloud computing", "Cloud"),
    google_news_feed("cybersecurity", "Cybersecurity"),
    google_news_feed("tech startup funding", "Startups"),
    google_news_feed("developer tools", "Developer Tools"),
    FeedSpec("TechCrunch", "https://techcrunch.com/feed/", publisher="TechCrunch"),
    FeedSpec(
        "Ars Technica",
        "https://feeds.arstechnica.com/arstechnica/index",
        publisher="Ars Technica",
    ),
    FeedSpec("The Verge", "https://www.theverge.com/rss/index.xml", publisher="The Verge"),
]


class RSSCollector(BaseCollector):
    source_name = "rss"

    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: Settings,
        feeds: list[FeedSpec] | None = None,
    ) -> None:
        self._client = client
        self._settings = settings
        self._feeds = feeds if feeds is not None else DEFAULT_FEEDS

    async def collect(self, limit: int | None = None) -> CollectionResult:
        """`limit` is the maximum number of items taken from EACH feed."""
        per_feed = limit or self._settings.rss_items_per_feed

        # One feed being down must not stop the others: gather with
        # return_exceptions=True hands us the errors instead of raising.
        outcomes = await asyncio.gather(
            *(self._collect_feed(feed, per_feed) for feed in self._feeds),
            return_exceptions=True,
        )

        result = CollectionResult()
        failures = 0
        for feed, outcome in zip(self._feeds, outcomes, strict=True):
            if isinstance(outcome, CollectorError):
                failures += 1
                logger.warning("Feed '%s' failed: %s", feed.name, outcome)
            elif isinstance(outcome, BaseException):
                failures += 1
                logger.exception("Feed '%s' crashed", feed.name, exc_info=outcome)
            else:
                articles, skipped = outcome
                result.articles.extend(articles)
                result.skipped += skipped

        if self._feeds and failures == len(self._feeds):
            raise CollectorError("All RSS feeds failed")
        return result

    async def _collect_feed(self, feed: FeedSpec, limit: int) -> tuple[list[RawArticle], int]:
        try:
            response = await self._client.get(
                feed.url,
                timeout=self._settings.rss_request_timeout,
                follow_redirects=True,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise CollectorError(f"Timed out fetching {feed.name}") from exc
        except httpx.HTTPStatusError as exc:
            raise CollectorError(f"{feed.name} returned HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise CollectorError(f"Network error fetching {feed.name}: {exc}") from exc

        parsed = feedparser.parse(response.content)
        # `bozo` means the XML was malformed. feedparser often still recovers
        # some entries, so only treat it as fatal when nothing was recovered.
        if not parsed.entries:
            if parsed.bozo:
                raise CollectorError(f"{feed.name} returned invalid XML")
            return [], 0

        articles: list[RawArticle] = []
        skipped = 0
        for entry in parsed.entries[:limit]:
            article = self._to_article(entry, feed)
            if article is None:
                skipped += 1
            else:
                articles.append(article)
        return articles, skipped

    @staticmethod
    def _best_text(entry: feedparser.FeedParserDict) -> str | None:
        """Prefer FULL content (<content:encoded> / Atom <content>) over the short summary.

        A feed can carry several content blocks; take the longest. The summary
        (<description>) is only the fallback when there is no full content.
        """
        blocks = [c.get("value") or "" for c in entry.get("content") or []]
        full = max(blocks, key=len, default="")
        return full if full.strip() else entry.get("summary")

    def _to_article(self, entry: feedparser.FeedParserDict, feed: FeedSpec) -> RawArticle | None:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        if not title or not link.startswith(("http://", "https://")):
            return None

        publisher = feed.publisher
        source_info = entry.get("source")
        if not publisher and source_info:
            publisher = (source_info.get("title") or "").strip() or None
        # Google News titles look like "Headline - Publisher"; drop the suffix.
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(f" - {publisher}")].rstrip()

        text = self._best_text(entry)

        try:
            return RawArticle(
                title=title,
                url=link,
                source=self.source_name,
                source_id=str(entry.get("id") or link),
                publisher=publisher,
                published_at=struct_time_to_datetime(
                    entry.get("published_parsed") or entry.get("updated_parsed")
                ),
                author=entry.get("author"),
                text=text,
                item_type="news",
                category_hint=feed.category_hint,
            )
        except ValueError as exc:  # pydantic ValidationError subclasses ValueError
            logger.warning("Skipping RSS entry %r: %s", title[:60], exc)
            return None
