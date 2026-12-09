"""The pipeline: collect -> process -> store -> summarize.

This is the only module that knows the order of the steps. Each step itself
lives in its own module (collectors/, processing/, db/, summarizer/).
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session, sessionmaker

from app.collectors.base import BaseCollector, CollectionResult
from app.config import Settings
from app.db import repository
from app.db.models import Article
from app.processing.dedupe import dedupe
from app.processing.normalize import process
from app.schemas.article import ProcessedArticle, RawArticle
from app.summarizer.base import LLMAuthError, LLMError, LLMRateLimitError
from app.summarizer.service import InsufficientSourceError, Summarizer, SummaryInput
from app.utils import utcnow

logger = logging.getLogger(__name__)

T = TypeVar("T")


class SummariesDisabledError(Exception):
    """No LLM provider is configured."""


class ArticleNotFoundError(Exception):
    pass


@dataclass
class PipelineReport:
    started_at: datetime
    finished_at: datetime | None = None
    collected: dict[str, int] = field(default_factory=dict)  # per source
    errors: dict[str, str] = field(default_factory=dict)  # per source
    duplicates_removed: int = 0
    inserted: int = 0
    updated: int = 0
    summarized: int = 0
    summaries_skipped: int = 0
    summaries_failed: int = 0

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["started_at"] = self.started_at.isoformat()
        data["finished_at"] = self.finished_at.isoformat() if self.finished_at else None
        return data


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        collectors: list[BaseCollector],
        summarizer: Summarizer | None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._collectors = collectors
        self._summarizer = summarizer
        self._lock = asyncio.Lock()
        self.last_report: PipelineReport | None = None

    @property
    def _retry_args(self) -> dict[str, int]:
        return {
            "max_retries": self._settings.summary_max_retries,
            "base_minutes": self._settings.summary_retry_base_minutes,
        }

    @property
    def summaries_enabled(self) -> bool:
        return self._summarizer is not None

    @property
    def provider_name(self) -> str | None:
        return self._summarizer.provider_name if self._summarizer else None

    @property
    def running(self) -> bool:
        return self._lock.locked()

    # ---- database access from async code ----------------------------------

    async def _db(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run a blocking repository function in a worker thread with its own session."""

        def run() -> T:
            with self._session_factory() as session:
                return fn(session, *args, **kwargs)

        return await asyncio.to_thread(run)

    # ---- the full run -----------------------------------------------------

    async def run(self) -> PipelineReport | None:
        """Run the whole pipeline once. Returns None if a run is already going."""
        if self._lock.locked():
            logger.info("Pipeline already running, skipping this trigger")
            return None

        async with self._lock:
            report = PipelineReport(started_at=utcnow())
            try:
                raw = await self._collect(report)
                await self._process_and_store(raw, report)
                await self._summarize_pending(report)
            finally:
                report.finished_at = utcnow()
                self.last_report = report
                logger.info("Pipeline finished: %s", report.as_dict())
            return report

    async def _collect(self, report: PipelineReport) -> list[RawArticle]:
        # Sources run in parallel, and one failing source doesn't stop the rest.
        outcomes = await asyncio.gather(
            *(c.collect() for c in self._collectors), return_exceptions=True
        )
        raw: list[RawArticle] = []
        for collector, outcome in zip(self._collectors, outcomes, strict=True):
            name = collector.source_name
            if isinstance(outcome, BaseException):
                report.errors[name] = str(outcome) or type(outcome).__name__
                logger.warning("Collector %s failed: %s", name, outcome)
                continue
            assert isinstance(outcome, CollectionResult)
            report.collected[name] = len(outcome.articles)
            raw.extend(outcome.articles)
        return raw

    async def _process_and_store(self, raw: list[RawArticle], report: PipelineReport) -> None:
        if not raw:
            return
        existing = await self._db(repository.recent_titles, days=3)

        def work() -> tuple[list[ProcessedArticle], int]:
            processed = [process(a) for a in raw]
            return dedupe(processed, existing)

        unique, removed = await asyncio.to_thread(work)
        report.duplicates_removed = removed
        report.inserted, report.updated = await self._db(repository.upsert_articles, unique)

    # ---- summaries ----------------------------------------------------------

    async def _summarize_pending(self, report: PipelineReport) -> None:
        if not self._summarizer or self._settings.summaries_per_run == 0:
            return
        pending = await self._db(
            repository.pending_for_summary,
            self._settings.summaries_per_run,
            self._settings.max_article_age_days,
        )
        for article in pending:
            try:
                called_llm = await self._summarize_and_save(article)
            except LLMRateLimitError:
                logger.warning("LLM rate limit reached; remaining articles wait for the next run")
                break
            except LLMAuthError as exc:
                # A wrong key is not the article's fault: stop, leave everything as it was.
                logger.error("LLM authentication problem, stopping summaries: %s", exc)
                break
            except LLMError:
                report.summaries_failed += 1
                continue
            status = article.summary_status
            if status == "skipped":
                report.summaries_skipped += 1
            elif status == "failed":  # temporary page-download problem; will be retried
                report.summaries_failed += 1
            else:
                report.summarized += 1
            if called_llm:
                await asyncio.sleep(self._settings.llm_delay_seconds)

    async def _summarize_and_save(self, article: Article) -> bool:
        """Summarize one article and store the outcome.

        Returns True if the LLM was called. Raises LLMError / LLMRateLimitError /
        LLMAuthError (after recording a failure, except for rate limit and auth,
        which leave the article untouched) so callers can decide what to do.
        """
        assert self._summarizer is not None
        item = SummaryInput(
            title=article.title,
            url=article.url,
            publisher=article.publisher,
            published_at=article.published_at,
            text=article.text,
        )
        try:
            summary = await self._summarizer.summarize(item)
        except InsufficientSourceError as exc:
            if exc.retryable:
                # The page was only temporarily unreachable: retry later with backoff.
                await self._db(repository.mark_failed, article.id, str(exc), **self._retry_args)
                article.summary_status = "failed"
            else:
                # Blocked, paywalled, headline-only...: retrying cannot help. Skip for good.
                await self._db(repository.mark_summary, article.id, "skipped", str(exc))
                article.summary_status = "skipped"
            return False
        except (LLMRateLimitError, LLMAuthError):
            raise  # leave the article as it was; it is picked up again on a later run
        except LLMError as exc:
            logger.warning("Summary failed for article %s: %s", article.id, exc)
            await self._db(repository.mark_failed, article.id, str(exc), **self._retry_args)
            article.summary_status = "failed"
            raise

        await self._db(
            repository.save_summary,
            article.id,
            summary.model_dump(),
            self._summarizer.provider_name,
        )
        article.summary_status = "done"
        return True

    async def summarize_one(self, article_id: int, force: bool = False) -> Article:
        """On-demand summary (the dashboard's "Generate summary" button)."""
        if not self._summarizer:
            raise SummariesDisabledError("No LLM provider is configured")
        article = await self._db(repository.get_article, article_id)
        if article is None:
            raise ArticleNotFoundError(article_id)
        if article.summary_status == "done" and not force:
            return article

        await self._summarize_and_save(article)  # may raise LLMError
        refreshed = await self._db(repository.get_article, article_id)
        assert refreshed is not None
        return refreshed
