"""Background scheduling with APScheduler.

APScheduler runs `pipeline.run` every N minutes inside the same process as the
API. That's the simplest setup and fine for one server. If you ever run several
API instances, move the scheduler to a separate worker so it runs only once.
"""

import logging
from datetime import UTC, datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import Settings
from app.services.pipeline import Pipeline

logger = logging.getLogger(__name__)


async def _run_pipeline(pipeline: Pipeline) -> None:
    try:
        await pipeline.run()
    except Exception:  # noqa: BLE001 - a crash must never kill the scheduler
        logger.exception("Scheduled pipeline run failed")


def create_scheduler(pipeline: Pipeline, settings: Settings) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        _run_pipeline,
        trigger="interval",
        minutes=settings.collect_interval_minutes,
        args=[pipeline],
        id="collect-news",
        max_instances=1,  # never run two at once
        coalesce=True,  # if runs were missed, run once, not many times
        # next_run_time=now => also run immediately at startup.
        next_run_time=datetime.now(UTC) if settings.run_pipeline_on_startup else None,
    )
    return scheduler
