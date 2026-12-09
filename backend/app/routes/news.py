"""Raw Hacker News endpoint (Phase 1). It fetches live from the HN API and
does not touch the database - handy for checking the collector works.

Routes stay thin: validate input, call a collector, translate errors into HTTP
responses. No collection logic lives here."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.collectors.base import CollectorError
from app.collectors.hackernews import HackerNewsCollector
from app.config import Settings
from app.deps import get_app_settings
from app.schemas.article import NewsResponse

router = APIRouter(prefix="/news", tags=["news"])


def get_hn_collector(
    request: Request, settings: Annotated[Settings, Depends(get_app_settings)]
) -> HackerNewsCollector:
    # The shared HTTP client is created at startup in main.py (see lifespan).
    return HackerNewsCollector(client=request.app.state.http_client, settings=settings)


@router.get("/hackernews", response_model=NewsResponse)
async def get_hackernews(
    collector: Annotated[HackerNewsCollector, Depends(get_hn_collector)],
    feed: Annotated[Literal["top", "new", "best"], Query(description="Which HN list")] = "top",
    limit: Annotated[int, Query(ge=1, le=100, description="How many stories")] = 20,
) -> NewsResponse:
    try:
        result = await collector.collect(limit=limit, feed=feed)
    except CollectorError as exc:
        # 502 = "the server we depend on failed", not the user's fault.
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return NewsResponse(
        source=collector.source_name,
        feed=feed,
        count=len(result.articles),
        skipped=result.skipped,
        articles=result.articles,
    )
