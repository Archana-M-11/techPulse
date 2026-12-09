"""FastAPI entry point.

`create_app()` is a factory: it builds the app from a Settings object. The real
server uses default settings; tests pass their own (SQLite, no scheduler).
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

import app.db.models  # noqa: F401  (importing registers the tables with SQLAlchemy)
from app.collectors.github import GitHubCollector
from app.collectors.hackernews import HackerNewsCollector
from app.collectors.rss import RSSCollector
from app.config import Settings, get_settings
from app.db.migrations import ensure_schema
from app.db.session import make_engine, make_session_factory
from app.routes import articles, news, system
from app.scheduler.jobs import create_scheduler
from app.services.pipeline import Pipeline
from app.summarizer.content import ArticleTextFetcher
from app.summarizer.factory import create_provider
from app.summarizer.service import Summarizer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        try:
            # Creates missing tables and adds any new columns to an existing database.
            # (For a bigger project you'd use Alembic migrations.)
            ensure_schema(engine)
        except SQLAlchemyError as exc:
            engine.dispose()
            raise RuntimeError(
                "Could not connect to the database. Is PostgreSQL running "
                "(`docker compose up -d db`) and is DATABASE_URL correct?"
            ) from exc

        session_factory = make_session_factory(engine)
        # ONE shared HTTP client: connection pooling makes many requests faster.
        async with httpx.AsyncClient(headers={"User-Agent": "TechPulse/1.0"}) as client:
            provider = create_provider(settings)
            summarizer = (
                Summarizer(
                    provider,
                    ArticleTextFetcher(client, settings.article_fetch_timeout),
                    max_attempts=settings.llm_max_attempts,
                    retry_base_seconds=settings.llm_retry_base_seconds,
                )
                if provider
                else None
            )
            pipeline = Pipeline(
                settings,
                session_factory,
                collectors=[
                    HackerNewsCollector(client, settings),
                    RSSCollector(client, settings),
                    GitHubCollector(client, settings),
                ],
                summarizer=summarizer,
            )

            app.state.settings = settings
            app.state.http_client = client
            app.state.session_factory = session_factory
            app.state.pipeline = pipeline
            app.state.background_tasks = set()

            scheduler = None
            if settings.scheduler_enabled:
                scheduler = create_scheduler(pipeline, settings)
                scheduler.start()
                logger.info(
                    "Scheduler started: collecting every %d min", settings.collect_interval_minutes
                )
            try:
                yield
            finally:
                if scheduler:
                    scheduler.shutdown(wait=False)
                for task in list(app.state.background_tasks):
                    task.cancel()
        engine.dispose()

    app = FastAPI(title="TechPulse API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    app.include_router(system.router)
    app.include_router(articles.router)
    app.include_router(news.router)
    return app


app = create_app()
