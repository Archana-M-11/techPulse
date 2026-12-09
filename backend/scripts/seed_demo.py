"""Fill the database with a few clearly-labelled DEMO articles.

Handy for looking at the dashboard without network access or API keys:

    uv run python -m scripts.seed_demo

These are placeholders, not real news. Delete them by dropping the table or
using a fresh database.
"""

from datetime import UTC, datetime, timedelta

from app.config import get_settings
from app.db import repository
from app.db.models import Article
from app.db.session import Base, make_engine, make_session_factory
from app.processing.normalize import process
from app.schemas.article import RawArticle

NOW = datetime.now(UTC)

DEMO = [
    ("[Demo] A new open-source LLM runs on a laptop", "AI", 420, 1, "hackernews", "story"),
    ("[Demo] Python release adds faster startup", "Python", 310, 2, "rss", "news"),
    (
        "[Demo] Critical vulnerability found in a popular library",
        "Cybersecurity",
        260,
        3,
        "rss",
        "news",
    ),
    ("[Demo] Startup raises seed round for developer tooling", "Startups", 95, 5, "rss", "news"),
    ("[Demo] octo/fast-parser: a Rust JSON parser", "Developer Tools", 1800, 8, "github", "repo"),
    ("[Demo] Ask HN: How do you keep up with tech news?", "Other", 60, 10, "hackernews", "ask_hn"),
]

SUMMARY = {
    "what_happened": "This is placeholder demo content, not a real news story.",
    "what_is_new": "Nothing: it only shows how a summary looks in the dashboard.",
    "key_points": [
        "Summaries have 3 to 5 bullet points",
        "They are generated only from the collected source text",
        "Each card links to the original article",
    ],
    "why_it_matters": "It lets you check the layout before real data is collected.",
    "who_should_care": "Anyone setting up TechPulse for the first time.",
    "based_on": "article_text",
}


def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)

    articles = []
    for i, (title, category, score, hours_ago, source, kind) in enumerate(DEMO):
        raw = RawArticle(
            title=title,
            url=None if kind == "ask_hn" else f"https://example.com/demo-{i}",
            discussion_url=f"https://news.ycombinator.com/item?id={9000 + i}",
            source=source,
            source_id=f"demo-{i}",
            publisher="Example News" if source == "rss" else None,
            published_at=NOW - timedelta(hours=hours_ago),
            score=score,
            comments_count=score // 4,
            text="Demo description text. " * 10,
            item_type=kind,
            category_hint=category,
        )
        articles.append(process(raw))
    with factory() as session:
        inserted, _ = repository.upsert_articles(session, articles)
        # Give the first three a summary and leave the rest pending.
        for row in session.query(Article).filter(Article.source_id.like("demo-%")).limit(3):
            repository.save_summary(session, row.id, SUMMARY, "demo")
    print(f"Inserted {inserted} demo articles.")


if __name__ == "__main__":
    main()
