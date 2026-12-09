"""Turn a RawArticle into a ProcessedArticle (cleaned + categorized + keyed)."""

from urllib.parse import urlsplit

from app.processing.categorize import categorize
from app.processing.dedupe import make_dedupe_key
from app.schemas.article import ProcessedArticle, RawArticle
from app.utils import html_to_text

_SOURCE_LABELS = {"hackernews": "Hacker News", "github": "GitHub", "rss": "RSS"}


def _publisher(article: RawArticle) -> str | None:
    if article.publisher:
        return article.publisher.strip()
    if article.url:
        host = (urlsplit(str(article.url)).hostname or "").removeprefix("www.")
        if host:
            return host
    return _SOURCE_LABELS.get(article.source, article.source)


def process(article: RawArticle) -> ProcessedArticle:
    cleaned = article.model_copy(
        update={
            "title": " ".join(article.title.split()),
            # Ask HN bodies and RSS descriptions arrive as HTML.
            "text": html_to_text(article.text),
        }
    )
    cleaned.publisher = _publisher(cleaned)
    return ProcessedArticle(
        **cleaned.model_dump(),
        category=categorize(cleaned),
        dedupe_key=make_dedupe_key(cleaned),
    )
