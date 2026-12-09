"""Give old "skipped" (and optionally "failed") articles another chance.

Articles skipped by the OLD extractor (before BeautifulSoup + Trafilatura) may be
readable now. This puts them back to "pending" so the next pipeline run retries them.
It never touches articles that already have a summary.

    uv run python -m scripts.requeue_summaries            # skipped only
    uv run python -m scripts.requeue_summaries --failed   # also failed
"""

import sys

from sqlalchemy import update

from app.config import get_settings
from app.db.models import Article
from app.db.session import make_engine, make_session_factory


def main() -> None:
    statuses = ["skipped"] + (["failed"] if "--failed" in sys.argv else [])
    engine = make_engine(get_settings().database_url)
    with make_session_factory(engine)() as session:
        result = session.execute(
            update(Article)
            .where(Article.summary_status.in_(statuses))
            .values(summary_status="pending", summary_note=None, retry_count=0, next_retry_at=None)
        )
        session.commit()
        print(f"Re-queued {result.rowcount} article(s) with status {statuses}.")


if __name__ == "__main__":
    main()
