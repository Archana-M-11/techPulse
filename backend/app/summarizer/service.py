"""The summarizer: gather honest source text, ask the LLM, validate the answer.

Order of work for one article (the "extraction fallback strategy"):
  1. Full content already in the feed (e.g. RSS content:encoded)?  -> use it.
  2. Download the page and run BeautifulSoup, then Trafilatura.     -> use the text.
  3. A description with real content (not just the headline)?       -> use it.
  4. Otherwise raise InsufficientSourceError with a meaningful reason.
We never send a bare headline to the LLM and call the result a summary.
"""

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from app.schemas.summary import Summary, SummaryDraft
from app.summarizer.base import (
    LLMAuthError,
    LLMError,
    LLMInvalidOutputError,
    LLMProvider,
    LLMRateLimitError,
    LLMTransientError,
    SummaryRequest,
)
from app.summarizer.content import (
    MAX_TEXT_CHARS,
    MIN_TEXT_CHARS,
    ArticleTextFetcher,
    FetchResult,
    substantive_length,
)
from app.summarizer.prompts import CORRECTION_NOTE

logger = logging.getLogger("techpulse.llm")
extraction_logger = logging.getLogger("techpulse.extraction")

# Feed text at least this long is treated as the full article (e.g. content:encoded).
FULL_CONTENT_CHARS = 1500
# A description must hold at least this much REAL text (headline and publisher don't count).
MIN_DESCRIPTION_CHARS = 120
MIN_REPO_CHARS = 40  # GitHub: the repo description / topics are all we have

_NOT_STATED = "not stated in the source"
_SOURCE_TYPES = {
    "repo": "GitHub repository metadata (a short description, NOT a full article)",
    "ask_hn": "Hacker News text post",
    "show_hn": "Hacker News 'Show HN' post",
}


class InsufficientSourceError(Exception):
    """There is not enough real source material to summarize honestly.

    `retryable` is the important part: False means "this will never work"
    (blocked, paywalled, headline-only) so the article is skipped for good;
    True means "temporary problem" (timeout, 5xx) so it is retried later.
    """

    def __init__(self, message: str, *, code: str = "insufficient", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass
class SummaryInput:
    title: str
    url: str | None
    publisher: str | None
    published_at: datetime | None
    text: str | None  # description/body we already have
    item_type: str = "story"


@dataclass(frozen=True)
class SourceMaterial:
    text: str
    basis: str  # "article_text" | "description"  (shown to the user)
    method: str  # how we got it: feed_content / beautifulsoup / trafilatura / description


def _clip(value: str, limit: int) -> str:
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _neutralize_tags(material: str) -> str:
    """The material sits between <source_material> tags in the prompt. Make sure
    the article itself cannot close that tag early and smuggle in instructions."""
    return re.sub(r"<(/?)\s*source_material", r"<\1 source-material", material, flags=re.IGNORECASE)


def to_summary(draft: SummaryDraft, basis: str) -> Summary:
    """Tidy harmless deviations, then validate with the strict Summary model."""
    points: list[str] = []
    seen: set[str] = set()
    for point in draft.key_points:
        text = " ".join(str(point).split()).lstrip("-•* ").strip()
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            points.append(_clip(text, 300))
    return Summary(
        what_happened=_clip(draft.what_happened, 600),
        what_is_new=_clip(draft.what_is_new, 600),
        key_points=points[:5],
        why_it_matters=_clip(draft.why_it_matters, 600),
        who_should_care=_clip(draft.who_should_care, 400),
        based_on=basis,  # decided by us, not by the model
    )


class Summarizer:
    def __init__(
        self,
        provider: LLMProvider,
        fetcher: ArticleTextFetcher,
        *,
        max_attempts: int = 3,
        retry_base_seconds: float = 2.0,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._provider = provider
        self._fetcher = fetcher
        self._max_attempts = max(1, max_attempts)
        self._retry_base = retry_base_seconds
        self._sleep = sleep  # injectable so tests don't really wait

    @property
    def provider_name(self) -> str:
        return self._provider.name

    # ---- public ---------------------------------------------------------------------

    async def summarize(self, item: SummaryInput) -> Summary:
        material = await self._gather_material(item)  # may raise InsufficientSourceError
        request = SummaryRequest(
            title=item.title,
            publisher=item.publisher or "Unknown",
            published=item.published_at.date().isoformat() if item.published_at else "Unknown",
            source_type=_SOURCE_TYPES.get(item.item_type, "News article text"),
            material=_neutralize_tags(material.text),
        )
        return await self._generate(request, material.basis)

    # ---- LLM call with retry / backoff ------------------------------------------------

    async def _generate(self, request: SummaryRequest, basis: str) -> Summary:
        """Call the LLM, retrying temporary problems with exponential backoff.

        - Rate limit / bad key: raised at once (the pipeline stops the run).
        - Timeout / network / 5xx: wait base, base*2, base*4... then try again.
        - Invalid structured reply: ONE more try with a corrective note (no wait).
        - After max_attempts the article is reported as failed.
        """
        last: LLMError | None = None
        invalid_replies = 0
        for attempt in range(1, self._max_attempts + 1):
            correction = CORRECTION_NOTE if isinstance(last, LLMInvalidOutputError) else ""
            try:
                draft = await self._provider.generate_summary(request, correction=correction)
                summary = to_summary(draft, basis)
            except (LLMRateLimitError, LLMAuthError):
                raise
            except (ValidationError, ValueError) as exc:  # reply parsed but fails our rules
                last = LLMInvalidOutputError(f"{self._provider.name}: invalid summary ({exc})")
            except LLMTransientError as exc:
                last = exc
                logger.warning(
                    "Transient LLM error (attempt %d/%d): %s", attempt, self._max_attempts, exc
                )
                if attempt < self._max_attempts:
                    delay = self._retry_base * (2 ** (attempt - 1))
                    await self._sleep(delay + random.uniform(0, delay / 4))  # jitter
                continue
            except LLMInvalidOutputError as exc:
                last = exc
            else:
                self._check_not_empty(summary)
                return summary

            invalid_replies += 1
            logger.warning(
                "Invalid LLM reply (attempt %d/%d): %s", attempt, self._max_attempts, last
            )
            if invalid_replies >= 2:
                break  # one corrective retry is enough; more just burns the free tier

        raise LLMError(
            f"{self._provider.name}: no valid summary after {attempt} attempt(s)"
        ) from last

    @staticmethod
    def _check_not_empty(summary: Summary) -> None:
        if summary.what_happened.lower().startswith(_NOT_STATED):
            raise InsufficientSourceError(
                "The text did not contain enough information to summarize.",
                code="no_content",
            )

    # ---- gathering honest source text ----------------------------------------------------

    async def _gather_material(self, item: SummaryInput) -> SourceMaterial:
        is_repo = item.item_type == "repo"
        description = (item.text or "").strip()

        # 1. Full content already supplied by the feed.
        if not is_repo and len(description) >= FULL_CONTENT_CHARS:
            return SourceMaterial(description[:MAX_TEXT_CHARS], "article_text", "feed_content")

        # 2-3. Download the page: BeautifulSoup, then Trafilatura, then validation.
        fetch: FetchResult | None = None
        if item.url and not is_repo:
            fetch = await self._fetcher.fetch_article(item.url)
            if fetch.text and len(fetch.text) >= MIN_TEXT_CHARS:
                return SourceMaterial(fetch.text, "article_text", fetch.method or "page")

        # 4. A description that holds real content (not just the headline repeated).
        real = substantive_length(description, item.title, item.publisher, is_repo=is_repo)
        if real >= (MIN_REPO_CHARS if is_repo else MIN_DESCRIPTION_CHARS):
            return SourceMaterial(description[:MAX_TEXT_CHARS], "description", "description")

        # 5. Not enough: skip with a reason people can understand.
        raise self._insufficient(item, fetch, is_repo)

    @staticmethod
    def _insufficient(
        item: SummaryInput, fetch: FetchResult | None, is_repo: bool
    ) -> InsufficientSourceError:
        if is_repo:
            note, code, retryable = (
                "This repository has no description to summarize.",
                "repo",
                False,
            )
        elif fetch is not None and fetch.failure:
            retryable = fetch.retryable
            note = fetch.detail + (
                " Will retry later." if retryable else " Only a short headline was available."
            )
            code = fetch.failure
        elif item.url:
            note, code, retryable = (
                "Only a headline or very short description was available.",
                "thin",
                False,
            )
        else:
            note, code, retryable = "This post has no text and no link to read.", "no_source", False
        extraction_logger.info("Skipping '%s': %s [%s]", item.title[:60], note, code)
        return InsufficientSourceError(note, code=code, retryable=retryable)
