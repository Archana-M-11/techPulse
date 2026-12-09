"""Show WHY summaries are (not) being made: counts per status and the most common notes.

uv run python -m scripts.summary_report
"""

from collections import Counter

from sqlalchemy import func, select

from app.config import get_settings
from app.db.models import Article
from app.db.session import make_engine, make_session_factory


def main() -> None:
    engine = make_engine(get_settings().database_url)
    with make_session_factory(engine)() as session:
        print("Articles by summary status:")
        for status, count in session.execute(
            select(Article.summary_status, func.count()).group_by(Article.summary_status)
        ):
            print(f"  {status:8} {count}")

        notes = Counter(
            (note or "")[:90]
            for (note,) in session.execute(
                select(Article.summary_note).where(
                    Article.summary_status.in_(["skipped", "failed"])
                )
            )
        )
        print("\nMost common reasons (skipped / failed):")
        for note, count in notes.most_common(10):
            print(f"  {count:4}  {note}")

        waiting = session.scalar(
            select(func.count()).where(
                Article.summary_status == "failed", Article.next_retry_at.is_not(None)
            )
        )
        print(f"\nFailed articles still scheduled for an automatic retry: {waiting}")


if __name__ == "__main__":
    main()
