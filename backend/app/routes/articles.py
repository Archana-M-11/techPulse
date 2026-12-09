"""Dashboard API: list/search articles, categories, trending topics, summaries."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db import repository
from app.db.models import Article
from app.deps import get_db, get_pipeline
from app.processing.trending import trending_topics
from app.schemas.article import (
    CATEGORIES,
    ArticleListResponse,
    ArticleOut,
    CategoryCount,
    TrendingTopic,
)
from app.schemas.summary import Summary
from app.services.pipeline import (
    ArticleNotFoundError,
    Pipeline,
    SummariesDisabledError,
)
from app.summarizer.base import LLMError, LLMRateLimitError

router = APIRouter(prefix="/api", tags=["articles"])

DbSession = Annotated[Session, Depends(get_db)]
Days = Annotated[int, Query(ge=1, le=30, description="Only articles from the last N days")]


def _snippet(text: str | None, limit: int = 280) -> str | None:
    if not text:
        return None
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def to_article_out(row: Article) -> ArticleOut:
    summary = None
    if row.summary:
        try:
            summary = Summary.model_validate(row.summary)
        except ValidationError:
            summary = None  # a corrupt/old summary shouldn't break the whole list
    return ArticleOut(
        id=row.id,
        title=row.title,
        url=row.url,
        discussion_url=row.discussion_url,
        source=row.source,
        publisher=row.publisher,
        published_at=row.published_at,
        collected_at=row.collected_at,
        score=row.score,
        comments_count=row.comments_count,
        category=row.category,
        item_type=row.item_type,
        snippet=_snippet(row.text),
        summary=summary,
        summary_status=row.summary_status,
        summary_note=row.summary_note,
    )


@router.get("/articles", response_model=ArticleListResponse)
def list_articles(
    db: DbSession,
    category: Annotated[str | None, Query(description="One of /api/categories")] = None,
    q: Annotated[str | None, Query(min_length=2, max_length=100, description="Search text")] = None,
    days: Days = 2,
    sort: Annotated[Literal["recent", "score"], Query()] = "recent",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ArticleListResponse:
    if category is not None and category not in CATEGORIES:
        raise HTTPException(status_code=422, detail=f"Unknown category. Use one of: {CATEGORIES}")

    rows, total = repository.list_articles(
        db, category=category, query=q, days=days, sort=sort, limit=limit, offset=offset
    )
    return ArticleListResponse(
        total=total, limit=limit, offset=offset, items=[to_article_out(r) for r in rows]
    )


@router.get("/articles/{article_id}", response_model=ArticleOut)
def get_article(article_id: int, db: DbSession) -> ArticleOut:
    row = repository.get_article(db, article_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Article not found")
    return to_article_out(row)


@router.post("/articles/{article_id}/summarize", response_model=ArticleOut)
async def summarize_article(
    article_id: int,
    pipeline: Annotated[Pipeline, Depends(get_pipeline)],
    force: bool = False,
) -> ArticleOut:
    """Generate (or regenerate with ?force=true) the AI summary of one article."""
    try:
        row = await pipeline.summarize_one(article_id, force=force)
    except SummariesDisabledError as exc:
        raise HTTPException(
            status_code=503, detail="Summaries are not configured. Set LLM_PROVIDER in .env."
        ) from exc
    except ArticleNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Article not found") from exc
    except LLMRateLimitError as exc:
        raise HTTPException(
            status_code=429, detail="LLM rate limit reached, try again soon"
        ) from exc
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return to_article_out(row)


@router.get("/categories", response_model=list[CategoryCount])
def categories(db: DbSession, days: Days = 2) -> list[CategoryCount]:
    counts = dict(repository.category_counts(db, days=days))
    # Always return every category (even with 0) in a stable order.
    return [CategoryCount(name=name, count=counts.get(name, 0)) for name in CATEGORIES]


@router.get("/topics/trending", response_model=list[TrendingTopic])
def trending(
    db: DbSession,
    days: Days = 2,
    limit: Annotated[int, Query(ge=1, le=30)] = 10,
) -> list[TrendingTopic]:
    return trending_topics(repository.titles_with_scores(db, days=days), limit=limit)
