"""Small helpers shared by several modules."""

import re
from datetime import UTC, datetime
from time import struct_time

from bs4 import BeautifulSoup

_WHITESPACE = re.compile(r"\s+")


def html_to_text(html: str | None) -> str | None:
    """Turn an HTML snippet into plain text. Returns None if nothing is left."""
    if not html:
        return None
    # Using the built-in parser avoids an extra dependency (lxml).
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    text = _WHITESPACE.sub(" ", text).strip()
    return text or None


def struct_time_to_datetime(value: struct_time | None) -> datetime | None:
    """feedparser gives UTC `struct_time` values; convert to aware datetimes."""
    if not value:
        return None
    try:
        return datetime(*value[:6], tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def utcnow() -> datetime:
    return datetime.now(UTC)
