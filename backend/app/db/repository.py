"""All database queries live here, so routes and the pipeline never write SQL.

Every function takes a `Session` as its first argument. The caller decides when
to commit, except where noted.
"""

from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Article
from app.schemas.article import ProcessedArticle
from app.utils import utcnow

# When was the article "created"? Prefer its publish date, else when we saw it.
_article_time = func.coalesce(Article.published_at, Article.collected_at)


def _since(days: int) -> datetime:
    return utcnow() - timedelta(days=days)


# ---- writing ---------------------------------------------------------------


def upsert_articles(session: Session, articles: list[ProcessedArticle]) -> tuple[int, int]:
    """Insert new articles; refresh score/comments of ones we already have.

    Returns (inserted, updated). Commits at the end.
    """
    if not articles:
        return 0, 0

    keys = [a.dedupe_key for a in articles]
    existing = {
        row.dedupe_key: row
        for row in session.scalars(select(Article).where(Article.dedupe_key.in_(keys)))
    }

    inserted = updated = 0
    for item in articles:
        row = existing.get(item.dedupe_key)
        if row is not None:
            # Same story seen again: scores and comment counts change over time.
            row.score = max(row.score, item.score)
            row.comments_count = max(row.comments_count, item.comments_count)
            if not row.text and item.text:
                row.text = item.text
            updated += 1
            continue

        session.add(
            Article(
                dedupe_key=item.dedupe_key,
                source=item.source,
                source_id=item.source_id,
                title=item.title[:500],
                url=str(item.url) if item.url else None,
                discussion_url=str(item.discussion_url) if item.discussion_url else None,
                publisher=item.publisher,
                text=item.text,
                author=item.author,
                item_type=item.item_type,
                category=item.category,
                score=item.score,
                comments_count=item.comments_count,
                published_at=item.published_at,
            )
        )
        inserted += 1

    session.commit()
    return inserted, updated


def save_summary(session: Session, article_id: int, summary: dict, provider: str) -> None:
    article = session.get(Article, article_id)
    if article is None:
        return
    article.summary = summary
    article.summary_status = "done"
    article.summary_note = None
    article.summary_provider = provider
    article.summarized_at = utcnow()
    article.retry_count = 0
    article.next_retry_at = None
    session.commit()


def mark_summary(session: Session, article_id: int, status: str, note: str) -> None:
    """Record that an article was skipped (for good) with a short reason."""
    article = session.get(Article, article_id)
    if article is None:
        return
    article.summary_status = status
    article.summary_note = note[:300]
    article.next_retry_at = None  # skipped articles are never retried automatically
    session.commit()


def mark_failed(
    session: Session, article_id: int, note: str, *, max_retries: int, base_minutes: int
) -> None:
    """Record a failed attempt and schedule the next one (exponential backoff).

    Waits base, base*2, base*4... minutes. After `max_retries` automatic tries
    next_retry_at becomes None: the article stays "failed" until someone clicks
    "Retry summary", so a broken article can never burn the free-tier budget forever.
    """
    article = session.get(Article, article_id)
    if article is None:
        return
    article.retry_count = (article.retry_count or 0) + 1
    article.summary_status = "failed"
    if article.retry_count <= max_retries:
        wait = timedelta(minutes=base_minutes * 2 ** (article.retry_count - 1))
        article.next_retry_at = utcnow() + wait
        note = f"{note} (try {article.retry_count}; retrying automatically)"
    else:
        article.next_retry_at = None
        note = f"{note} (gave up after {article.retry_count} tries)"
    article.summary_note = note[:300]
    session.commit()


# ---- reading ---------------------------------------------------------------


def get_article(session: Session, article_id: int) -> Article | None:
    return session.get(Article, article_id)


def list_articles(
    session: Session,
    *,
    category: str | None = None,
    query: str | None = None,
    days: int = 2,
    sort: str = "recent",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Article], int]:
    conditions = [_article_time >= _since(days)]
    if category:
        conditions.append(Article.category == category)
    if query:
        # icontains = case-insensitive "contains"; autoescape makes a literal
        # % or _ typed by the user match literally instead of acting as a wildcard.
        conditions.append(
            or_(
                Article.title.icontains(query, autoescape=True),
                Article.text.icontains(query, autoescape=True),
            )
        )

    total = session.scalar(select(func.count()).select_from(Article).where(*conditions)) or 0

    stmt = select(Article).where(*conditions)
    if sort == "score":
        stmt = stmt.order_by(Article.score.desc(), _article_time.desc())
    else:
        stmt = stmt.order_by(_article_time.desc(), Article.score.desc())
    rows = session.scalars(stmt.limit(limit).offset(offset)).all()
    return list(rows), total


def category_counts(session: Session, days: int = 2) -> list[tuple[str, int]]:
    rows = session.execute(
        select(Article.category, func.count())
        .where(_article_time >= _since(days))
        .group_by(Article.category)
    ).all()
    return [(name, count) for name, count in rows]


def recent_titles(session: Session, days: int = 3) -> dict[str, str]:
    """{dedupe_key: title} of recent articles, used to catch near-duplicates."""
    rows = session.execute(
        select(Article.dedupe_key, Article.title).where(_article_time >= _since(days))
    ).all()
    return {key: title for key, title in rows}


def titles_with_scores(session: Session, days: int = 2) -> list[tuple[str, int]]:
    rows = session.execute(
        select(Article.title, Article.score).where(_article_time >= _since(days))
    ).all()
    return [(title, score) for title, score in rows]


def pending_for_summary(session: Session, limit: int, max_age_days: int) -> list[Article]:
    """Articles that need a summary now: new ones, plus failed ones whose retry time has come.

    Never returns "done" (we do not pay the LLM twice) or "skipped" (permanent).
    """
    now = utcnow()
    due_retry = (
        (Article.summary_status == "failed")
        & Article.next_retry_at.is_not(None)
        & (Article.next_retry_at <= now)
    )
    stmt = (
        select(Article)
        .where(
            (Article.summary_status == "pending") | due_retry, _article_time >= _since(max_age_days)
        )
        .order_by(Article.score.desc(), _article_time.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def count_articles(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Article)) or 0
