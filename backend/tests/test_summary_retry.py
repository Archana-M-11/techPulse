"""Summary statuses, retry scheduling and persistence (SQLite stands in for PostgreSQL)."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, inspect, text

from app.db import repository
from app.db.migrations import ensure_schema
from app.db.models import Article
from app.processing.normalize import process
from app.summarizer import content as c
from app.summarizer.base import LLMAuthError, LLMError, LLMRateLimitError, LLMTransientError
from app.summarizer.service import Summarizer
from app.utils import utcnow
from tests.conftest import (
    GOOD_SUMMARY,
    FakeFetcher,
    FakeProvider,
    make_raw,
    make_settings,
    no_sleep,
)

DESCRIPTION = "The project shipped version 3 with a faster parser and better docs. " * 4


def setup_pipeline(client, provider, fetcher):
    pipeline = client.app.state.pipeline
    pipeline._summarizer = Summarizer(provider, fetcher, retry_base_seconds=0, sleep=no_sleep)
    pipeline._collectors = []
    return pipeline


def seed(client, *raws):
    with client.app.state.session_factory() as session:
        repository.upsert_articles(session, [process(r) for r in raws])


def row(client, article_id=None) -> Article:
    with client.app.state.session_factory() as session:
        stmt = session.query(Article)
        if article_id:
            stmt = stmt.filter_by(id=article_id)
        return stmt.order_by(Article.id).first()


def run(pipeline):
    return asyncio.run(pipeline.run())


def make_due(client, article_id):
    """Pretend the backoff wait has passed."""
    with client.app.state.session_factory() as session:
        article = session.get(Article, article_id)
        if article.next_retry_at is not None:  # exhausted articles stay exhausted
            article.next_retry_at = utcnow() - timedelta(minutes=1)
        session.commit()


# ---- repository: scheduling ---------------------------------------------------------------


def test_mark_failed_backs_off_exponentially_then_gives_up(client):
    seed(client, make_raw(1, text=DESCRIPTION))
    article_id = row(client).id
    waits = []
    with client.app.state.session_factory() as session:
        for _ in range(4):
            before = utcnow()
            repository.mark_failed(session, article_id, "boom", max_retries=3, base_minutes=10)
            article = session.get(Article, article_id)
            waits.append(
                None
                if article.next_retry_at is None
                else round((article.next_retry_at - before).total_seconds() / 60)
            )
    assert waits == [10, 20, 40, None]  # 10 min, x2, x2, then no more automatic tries
    assert article.retry_count == 4 and article.summary_status == "failed"
    assert "gave up after 4 tries" in article.summary_note


def test_pending_for_summary_selects_only_what_needs_work(client):
    seed(client, *[make_raw(n, text=DESCRIPTION, score=n) for n in range(1, 7)])
    with client.app.state.session_factory() as session:
        ids = {a.score: a.id for a in session.query(Article).all()}
        repository.save_summary(session, ids[2], dict(GOOD_SUMMARY, based_on="description"), "fake")
        repository.mark_summary(session, ids[3], "skipped", "blocked")
        repository.mark_failed(session, ids[4], "x", max_retries=3, base_minutes=15)  # not due yet
        repository.mark_failed(session, ids[5], "x", max_retries=3, base_minutes=15)
        article5 = session.get(Article, ids[5])
        article5.next_retry_at = utcnow() - timedelta(minutes=1)  # due
        article6 = session.get(Article, ids[6])
        article6.summary_status, article6.retry_count, article6.next_retry_at = "failed", 4, None
        session.commit()
        picked = {a.score for a in repository.pending_for_summary(session, 50, 7)}
    # 1 = pending, 5 = failed and due. NOT: 2 done, 3 skipped, 4 waiting, 6 exhausted.
    assert picked == {1, 5}


# ---- pipeline: statuses --------------------------------------------------------------------


def test_success_is_persisted_as_structured_data_and_served_unchanged(client):
    seed(client, make_raw(1, text=DESCRIPTION))
    pipeline = setup_pipeline(client, FakeProvider(), FakeFetcher(None))
    report = run(pipeline)
    assert report.summarized == 1
    stored = row(client)
    assert stored.summary_status == "done" and stored.summary_provider == "fake"
    assert stored.summary["key_points"] == GOOD_SUMMARY["key_points"]
    assert stored.summary["based_on"] == "description"
    api_item = client.get("/api/articles").json()["items"][0]
    assert set(api_item["summary"]) == {
        "what_happened",
        "what_is_new",
        "key_points",
        "why_it_matters",
        "who_should_care",
        "based_on",
    }


def test_done_articles_are_never_sent_to_the_llm_again(client):
    seed(client, make_raw(1, text=DESCRIPTION))
    provider = FakeProvider()
    pipeline = setup_pipeline(client, provider, FakeFetcher(None))
    run(pipeline)
    run(pipeline)
    run(pipeline)
    assert provider.calls == 1


def test_permanent_source_problem_is_skipped_with_a_reason_and_never_retried(client):
    seed(client, make_raw(1, text="tiny"))
    provider = FakeProvider()
    fetcher = FakeFetcher(None, failure=c.BLOCKED, detail=c._FAILURE_TEXT[c.BLOCKED])
    pipeline = setup_pipeline(client, provider, fetcher)
    first = run(pipeline)
    run(pipeline)
    run(pipeline)
    stored = row(client)
    assert first.summaries_skipped == 1
    assert stored.summary_status == "skipped" and "blocked" in stored.summary_note
    assert stored.retry_count == 0 and stored.next_retry_at is None
    assert len(fetcher.urls) == 1 and provider.calls == 0  # one look, never again


def test_temporary_download_problem_is_failed_then_retried_when_due(client):
    seed(client, make_raw(1, text="tiny"))
    provider = FakeProvider()
    pipeline = setup_pipeline(
        client, provider, FakeFetcher(None, failure=c.TIMEOUT, detail=c._FAILURE_TEXT[c.TIMEOUT])
    )
    report = run(pipeline)
    stored = row(client)
    assert report.summaries_failed == 1
    assert stored.summary_status == "failed" and stored.retry_count == 1
    assert stored.next_retry_at is not None and "retrying automatically" in stored.summary_note

    run(pipeline)  # backoff not over yet: nothing is attempted
    assert row(client).retry_count == 1

    pipeline._summarizer = Summarizer(  # the publisher recovered
        provider, FakeFetcher("A real article body about the release. " * 30), sleep=no_sleep
    )
    make_due(client, stored.id)
    run(pipeline)
    final = row(client)
    assert final.summary_status == "done" and final.retry_count == 0
    assert final.next_retry_at is None and final.summary_note is None


def test_llm_failure_after_backoff_attempts_is_failed_and_scheduled(client):
    seed(client, make_raw(1, text=DESCRIPTION))
    provider = FakeProvider([LLMTransientError("502")])
    pipeline = setup_pipeline(client, provider, FakeFetcher(None))
    pipeline._summarizer._max_attempts = 3
    report = run(pipeline)
    stored = row(client)
    assert provider.calls == 3  # attempts inside one run
    assert report.summaries_failed == 1 and stored.summary_status == "failed"
    assert stored.retry_count == 1 and stored.next_retry_at > utcnow()


def test_retries_stop_after_the_configured_limit(client):
    seed(client, make_raw(1, text=DESCRIPTION))
    provider = FakeProvider([LLMError("HTTP 400")])
    pipeline = setup_pipeline(client, provider, FakeFetcher(None))
    article_id = row(client).id
    for _ in range(8):
        run(pipeline)
        make_due(client, article_id)
    stored = row(client)
    # summary_max_retries defaults to 3 -> 1 first try + 3 automatic retries = 4 calls
    assert provider.calls == 4
    assert stored.retry_count == 4


@pytest.mark.parametrize("error", [LLMRateLimitError("429"), LLMAuthError("bad key")])
def test_rate_limit_and_bad_key_stop_the_run_and_blame_no_article(client, error):
    seed(client, make_raw(1, text=DESCRIPTION, score=9), make_raw(2, text=DESCRIPTION, score=8))
    provider = FakeProvider([error])
    pipeline = setup_pipeline(client, provider, FakeFetcher(None))
    report = run(pipeline)
    assert provider.calls == 1 and report.summaries_failed == 0
    with client.app.state.session_factory() as session:
        assert {a.summary_status for a in session.query(Article)} == {"pending"}
        assert all(a.retry_count == 0 for a in session.query(Article))


def test_on_demand_endpoint_reports_auth_and_rate_limit_errors(client):
    seed(client, make_raw(1, text=DESCRIPTION))
    article_id = row(client).id
    setup_pipeline(
        client, FakeProvider([LLMAuthError("gemini: authentication failed")]), FakeFetcher(None)
    )
    res = client.post(f"/api/articles/{article_id}/summarize")
    assert res.status_code == 502 and "authentication" in res.json()["detail"]
    setup_pipeline(client, FakeProvider([LLMRateLimitError("x")]), FakeFetcher(None))
    assert client.post(f"/api/articles/{article_id}/summarize").status_code == 429


def test_headline_only_google_news_item_is_skipped_through_the_whole_pipeline(client):
    title = (
        "OpenAI announces a new reasoning model for enterprise developers and researchers "
        "worldwide, promising lower cost and longer context"
    )
    seed(
        client,
        make_raw(
            1,
            title=title,
            url="https://news.google.com/rss/articles/CBMiAU_yqLopaque",
            source="rss",
            publisher="Reuters",
            text=f'<a href="https://news.google.com/x">{title}</a>&nbsp;&nbsp;<font>Reuters</font>',
        ),
    )
    provider = FakeProvider()
    pipeline = setup_pipeline(
        client,
        provider,
        FakeFetcher(None, failure=c.GOOGLE_NEWS, detail=c._FAILURE_TEXT[c.GOOGLE_NEWS]),
    )
    run(pipeline)
    stored = row(client)
    assert provider.calls == 0
    assert stored.summary_status == "skipped" and "Google News" in stored.summary_note
    item = client.get("/api/articles").json()["items"][0]
    assert item["summary"] is None and item["summary_note"] == stored.summary_note


# ---- schema upgrade -----------------------------------------------------------------------


def test_schema_upgrade_adds_new_columns_to_an_existing_database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:  # the table exactly as the previous version created it
        conn.execute(
            text(
                "CREATE TABLE articles (id INTEGER PRIMARY KEY, dedupe_key TEXT UNIQUE, "
                "source VARCHAR(30), source_id TEXT, title VARCHAR(500), url TEXT, "
                "discussion_url TEXT, publisher VARCHAR(200), text TEXT, author VARCHAR(200), "
                "item_type VARCHAR(20), category VARCHAR(30), score INTEGER, "
                "comments_count INTEGER, "
                "published_at DATETIME, collected_at DATETIME, summary JSON, "
                "summary_status VARCHAR(10), summary_note VARCHAR(300), "
                "summary_provider VARCHAR(50), summarized_at DATETIME)"
            )
        )
        conn.execute(
            text("INSERT INTO articles (id, dedupe_key, title) VALUES (1, 'k', 'Old row')")
        )
    assert ensure_schema(engine) == ["articles.retry_count", "articles.next_retry_at"]
    assert ensure_schema(engine) == []  # idempotent: second run changes nothing
    columns = {col["name"] for col in inspect(engine).get_columns("articles")}
    assert {"retry_count", "next_retry_at"} <= columns
    with engine.connect() as conn:  # existing rows get the default
        assert conn.execute(text("SELECT retry_count FROM articles WHERE id = 1")).scalar() == 0


def test_settings_for_retries_have_safe_defaults():
    s = make_settings()
    assert (s.llm_max_attempts, s.summary_max_retries, s.summary_retry_base_minutes) == (3, 3, 15)


# ---- the whole chain with real components: only the network is faked ----------------------------


def test_full_chain_real_fetcher_real_chatgroq_only_http_mocked(client):
    """HN-style story -> real page download + extraction -> real LangChain/ChatGroq call
    -> structured summary stored in the database."""
    import json

    import httpx
    import respx

    from app.summarizer.content import ArticleTextFetcher
    from app.summarizer.factory import create_provider
    from tests.test_extraction import HTML
    from tests.test_langchain import GROQ_URL, groq_tool_reply

    seed(client, make_raw(1, url="https://news.example.org/story", text=None))
    provider = create_provider(make_settings(llm_provider="groq", llm_api_key="k"))
    with respx.mock:
        respx.get("https://news.example.org/story").respond(
            text=HTML, headers={"content-type": "text/html"}
        )
        groq = respx.post(GROQ_URL).respond(json=groq_tool_reply(GOOD_SUMMARY))

        async def go():
            async with httpx.AsyncClient() as http:
                pipeline = client.app.state.pipeline
                pipeline._summarizer = Summarizer(
                    provider, ArticleTextFetcher(http), sleep=no_sleep
                )
                pipeline._collectors = []
                return await pipeline.run()

        report = asyncio.run(go())

    stored = row(client)
    assert report.summarized == 1 and stored.summary_status == "done"
    assert stored.summary["based_on"] == "article_text"  # real page text was used
    assert stored.summary_provider == "groq"
    sent = json.dumps(json.loads(groq.calls.last.request.content)["messages"])
    assert "real paragraph of the article" in sent  # the extracted text reached the model
