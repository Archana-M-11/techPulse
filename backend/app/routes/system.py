"""Operational endpoints: health, status, manual refresh."""

import asyncio
import secrets
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import repository
from app.deps import get_app_settings, get_db, get_pipeline
from app.services.pipeline import Pipeline

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/status")
def get_status(
    db: Annotated[Session, Depends(get_db)],
    pipeline: Annotated[Pipeline, Depends(get_pipeline)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    report = pipeline.last_report
    return {
        "articles": repository.count_articles(db),
        "summaries_enabled": pipeline.summaries_enabled,
        "llm_provider": pipeline.provider_name,
        "scheduler_enabled": settings.scheduler_enabled,
        "refresh_interval_minutes": settings.collect_interval_minutes,
        "pipeline_running": pipeline.running,
        "last_run": report.as_dict() if report else None,
    }


@router.post("/api/admin/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh(
    request: Request,
    pipeline: Annotated[Pipeline, Depends(get_pipeline)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_admin_token: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    """Start a collection run right now (instead of waiting for the schedule)."""
    if settings.admin_token and not secrets.compare_digest(
        x_admin_token or "", settings.admin_token
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Token")
    if pipeline.running:
        raise HTTPException(status_code=409, detail="A run is already in progress")

    # Run in the background so this request returns immediately. We keep a
    # reference to the task, otherwise Python may garbage-collect it mid-run.
    task = asyncio.create_task(pipeline.run())
    tasks: set[asyncio.Task] = request.app.state.background_tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"status": "started"}
