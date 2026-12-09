"""The contract every collector follows.

Adding a new source later (RSS, GitHub) means writing one class that
implements `collect()`. Nothing else in the app has to change.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.schemas.article import RawArticle


class CollectorError(Exception):
    """Raised when a source can't be reached or returns something unusable."""


@dataclass
class CollectionResult:
    articles: list[RawArticle] = field(default_factory=list)
    skipped: int = 0


class BaseCollector(ABC):
    source_name: str

    @abstractmethod
    async def collect(self, limit: int | None = None) -> CollectionResult:
        """Fetch up to `limit` articles and return them in the shared format.

        What `limit` means is up to the collector (RSS: per feed). If it is
        None, the collector falls back to its own default from the settings.
        """
