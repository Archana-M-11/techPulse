"""Removing duplicate articles.

Two kinds of duplicates:
  1. Same link, different spelling:
       https://www.example.com/a?utm_source=x   vs   http://example.com/a/
     -> we normalize URLs so both become the same key.
  2. Same story, different link (e.g. TechCrunch and The Verge both cover it):
     -> titles are very similar. We compare titles with difflib.
"""

import re
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.schemas.article import ProcessedArticle, RawArticle

SIMILARITY_THRESHOLD = 0.85

_TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "source", "igshid"}
_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")


def normalize_url(url: str) -> str:
    """Canonical form of a URL, so equivalent links compare equal."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    port = f":{parts.port}" if parts.port and parts.port not in (80, 443) else ""
    path = parts.path.rstrip("/") or ""
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    )
    # Scheme is dropped on purpose: http:// and https:// are the same article.
    return urlunsplit(("", f"{host}{port}", path, urlencode(query), "")).lstrip("/")


def make_dedupe_key(article: RawArticle) -> str:
    if article.url:
        return normalize_url(str(article.url))
    return f"{article.source}:{article.source_id}"


def _title_key(title: str) -> str:
    return " ".join(_NON_ALNUM.sub(" ", title.lower()).split())


def titles_similar(a: str, b: str) -> bool:
    ka, kb = _title_key(a), _title_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    # Cheap checks first: very different lengths can't be near-duplicates.
    if min(len(ka), len(kb)) / max(len(ka), len(kb)) < 0.7:
        return False
    return SequenceMatcher(None, ka, kb).ratio() >= SIMILARITY_THRESHOLD


def _preference(article: ProcessedArticle) -> tuple[int, int, int]:
    """Which duplicate to keep: more points, then has text, then has a URL."""
    return (article.score, 1 if article.text else 0, 1 if article.url else 0)


def dedupe(
    articles: list[ProcessedArticle],
    existing_titles: dict[str, str] | None = None,
) -> tuple[list[ProcessedArticle], int]:
    """Return (unique_articles, number_removed).

    `existing_titles` maps dedupe_key -> title of articles already in the
    database. A new article whose title matches one of those (under a
    different key) is dropped; one with the *same* key is kept so the database
    can refresh its score instead.
    """
    existing_titles = existing_titles or {}
    kept: list[ProcessedArticle] = []
    seen_keys: set[str] = set()
    removed = 0

    for article in sorted(articles, key=_preference, reverse=True):
        if article.dedupe_key in seen_keys:
            removed += 1
            continue

        if article.dedupe_key not in existing_titles:
            if any(titles_similar(article.title, t) for t in existing_titles.values()):
                removed += 1
                continue

        if any(titles_similar(article.title, k.title) for k in kept):
            removed += 1
            continue

        seen_keys.add(article.dedupe_key)
        kept.append(article)

    return kept, removed
