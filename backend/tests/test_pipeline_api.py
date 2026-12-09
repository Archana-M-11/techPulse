"""Pipeline + database + dashboard API, tested together with SQLite."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import repository
from app.main import create_app
from app.processing.normalize import process
from app.summarizer.base import LLMError, LLMRateLimitError
from app.summarizer.service import Summarizer
from tests.conftest import (
    GOOD_SUMMARY,
    FakeCollector,
    FakeFetcher,
    FakeProvider,
    make_raw,
    make_settings,
    no_sleep,
)

LONG = "Real descriptive text about this story and what it says. " * 5


def seed(client: TestClient, *raws) -> None:
    with client.app.state.session_factory() as session:
        repository.upsert_articles(session, [process(r) for r in raws])


def use_summarizer(client: TestClient, provider: FakeProvider, fetch_text: str | None = None):
    pipeline = client.app.state.pipeline
    pipeline._summarizer = Summarizer(
        provider, FakeFetcher(fetch_text), retry_base_seconds=0, sleep=no_sleep
    )
    return pipeline


# ---- Pipeline ---------------------------------------------------------------------------


def test_pipeline_collects_dedupes_stores_and_reports(client):
    pipeline = client.app.state.pipeline
    a = make_raw(1, title="Rust compiler gets faster", url="https://a.com/1", score=50)
    dup_url = make_raw(2, title="Totally other title", url="https://www.a.com/1/?utm_source=x")
    dup_title = make_raw(3, title="Rust compiler gets faster!", url="https://b.com/2")
    other = make_raw(4, title="New ransomware campaign discovered", url="https://c.com/3")
    pipeline._collectors = [
        FakeCollector("hackernews", [a, dup_url, other]),
        FakeCollector("rss", [dup_title]),
        FakeCollector("github", error=RuntimeError("github is down")),
    ]

    import asyncio

    report = asyncio.run(pipeline.run())

    assert report.collected == {"hackernews": 3, "rss": 1}
    assert "github" in report.errors  # one source failing didn't stop the rest
    assert report.duplicates_removed == 2
    assert report.inserted == 2
    assert client.get("/api/status").json()["articles"] == 2


def test_pipeline_second_run_updates_instead_of_duplicating(client):
    import asyncio

    pipeline = client.app.state.pipeline
    pipeline._collectors = [FakeCollector("hackernews", [make_raw(1, score=10)])]
    asyncio.run(pipeline.run())
    pipeline._collectors = [FakeCollector("hackernews", [make_raw(1, score=99)])]
    report = asyncio.run(pipeline.run())

    assert (report.inserted, report.updated) == (0, 1)
    items = client.get("/api/articles").json()["items"]
    assert len(items) == 1 and items[0]["score"] == 99


def test_pipeline_summarizes_pending_and_skips_thin_sources(client):
    import asyncio

    seed(client, make_raw(1, text=LONG, score=100), make_raw(2, text="tiny", score=50))
    pipeline = use_summarizer(client, FakeProvider())
    pipeline._collectors = []
    report = asyncio.run(pipeline.run())

    assert (report.summarized, report.summaries_skipped) == (1, 1)
    items = {i["score"]: i for i in client.get("/api/articles").json()["items"]}
    assert items[100]["summary_status"] == "done"
    assert items[100]["summary"]["key_points"] == GOOD_SUMMARY["key_points"]
    assert items[50]["summary_status"] == "skipped" and items[50]["summary_note"]


def test_pipeline_stops_on_rate_limit_and_leaves_articles_pending(client):
    import asyncio

    seed(client, make_raw(1, text=LONG, score=100), make_raw(2, text=LONG, score=50))
    provider = FakeProvider([LLMRateLimitError("429")])
    pipeline = use_summarizer(client, provider)
    pipeline._collectors = []
    report = asyncio.run(pipeline.run())

    assert provider.calls == 1  # stopped after the first 429
    assert report.summarized == 0
    statuses = {i["summary_status"] for i in client.get("/api/articles").json()["items"]}
    assert statuses == {"pending"}


def test_pipeline_marks_failed_summaries_and_continues(client):
    import asyncio

    seed(client, make_raw(1, text=LONG, score=100), make_raw(2, text=LONG, score=50))
    provider = FakeProvider([LLMError("boom"), dict(GOOD_SUMMARY)])
    pipeline = use_summarizer(client, provider)
    pipeline._collectors = []
    report = asyncio.run(pipeline.run())

    assert (report.summaries_failed, report.summarized) == (1, 1)


# ---- Dashboard API ------------------------------------------------------------------------


@pytest.fixture
def seeded(client):
    now = datetime.now(UTC)
    seed(
        client,
        make_raw(1, title="OpenAI ships new ChatGPT model", score=300, published_at=now),
        make_raw(
            2,
            title="Critical CVE exploited in the wild",
            score=50,
            published_at=now - timedelta(hours=3),
        ),
        make_raw(
            3,
            title="Python 3.15 released with speedups",
            score=120,
            published_at=now - timedelta(hours=1),
        ),
        make_raw(
            4, title="Old OpenAI story from last month", published_at=now - timedelta(days=20)
        ),
        make_raw(5, title="Discount 100% off_sale", score=1, published_at=now),
    )
    return client


def test_list_articles_defaults_to_recent_and_hides_old(seeded):
    body = seeded.get("/api/articles").json()
    titles = [i["title"] for i in body["items"]]
    assert body["total"] == 4
    assert "Old OpenAI story from last month" not in titles


def test_list_articles_sort_by_score_and_paginate(seeded):
    page1 = seeded.get("/api/articles?sort=score&limit=2").json()
    assert [i["score"] for i in page1["items"]] == [300, 120]
    page2 = seeded.get("/api/articles?sort=score&limit=2&offset=2").json()
    assert [i["score"] for i in page2["items"]] == [50, 1]


def test_list_articles_filter_by_category_and_days(seeded):
    ai = seeded.get("/api/articles?category=AI").json()
    assert [i["title"] for i in ai["items"]] == ["OpenAI ships new ChatGPT model"]
    wide = seeded.get("/api/articles?days=30&q=openai").json()
    assert wide["total"] == 2


def test_search_is_case_insensitive_and_treats_wildcards_literally(seeded):
    assert seeded.get("/api/articles?q=PYTHON").json()["total"] == 1
    assert seeded.get("/api/articles?q=100%25").json()["total"] == 1  # literal "%"
    assert seeded.get("/api/articles?q=%25%25").json()["total"] == 0  # not "match everything"
    assert seeded.get("/api/articles?q=off_sale").json()["total"] == 1
    assert seeded.get("/api/articles?q=off_sal_").json()["total"] == 0  # "_" is not a wildcard
    assert seeded.get("/api/articles?q=zzzz-nothing").json()["total"] == 0


def test_list_articles_validation(seeded):
    assert seeded.get("/api/articles?category=Bogus").status_code == 422
    assert seeded.get("/api/articles?limit=500").status_code == 422
    assert seeded.get("/api/articles?q=a").status_code == 422
    assert seeded.get("/api/articles?sort=weird").status_code == 422
    assert seeded.get("/api/articles?days=0").status_code == 422


def test_get_single_article_and_404(seeded):
    first = seeded.get("/api/articles").json()["items"][0]
    assert seeded.get(f"/api/articles/{first['id']}").json()["title"] == first["title"]
    assert seeded.get("/api/articles/99999").status_code == 404


def test_categories_returns_all_with_counts(seeded):
    body = {c["name"]: c["count"] for c in seeded.get("/api/categories").json()}
    assert body["AI"] == 1 and body["Cybersecurity"] == 1 and body["Python"] == 1
    assert "Other" in body and "Startups" in body and body["Startups"] == 0


def test_trending_endpoint(client):
    now = datetime.now(UTC)
    seed(
        client,
        make_raw(1, title="Kubernetes 2.0 announced", score=100, published_at=now),
        make_raw(2, title="Why Kubernetes won", score=40, published_at=now),
    )
    topics = client.get("/api/topics/trending").json()
    assert any(t["topic"] == "kubernetes" and t["mentions"] == 2 for t in topics)


# ---- On-demand summary & admin -----------------------------------------------------------------


def test_summarize_endpoint_requires_provider(client):
    seed(client, make_raw(1, text=LONG))
    article_id = client.get("/api/articles").json()["items"][0]["id"]
    assert client.post(f"/api/articles/{article_id}/summarize").status_code == 503


def test_summarize_endpoint_generates_and_caches(client):
    seed(client, make_raw(1, text=LONG))
    provider = FakeProvider()
    use_summarizer(client, provider)
    article_id = client.get("/api/articles").json()["items"][0]["id"]

    first = client.post(f"/api/articles/{article_id}/summarize")
    assert first.status_code == 200 and first.json()["summary_status"] == "done"
    client.post(f"/api/articles/{article_id}/summarize")
    assert provider.calls == 1  # second call served from the database
    client.post(f"/api/articles/{article_id}/summarize?force=true")
    assert provider.calls == 2


def test_summarize_endpoint_error_mapping(client):
    seed(client, make_raw(1, text=LONG), make_raw(2, text=LONG), make_raw(3, text="tiny"))
    ids = [i["id"] for i in client.get("/api/articles?sort=score").json()["items"]]
    # 3 articles; score order is 30, 20, 10 -> ids for n=3, n=2, n=1
    use_summarizer(client, FakeProvider([LLMRateLimitError("x")]))
    assert client.post(f"/api/articles/{ids[1]}/summarize").status_code == 429
    use_summarizer(client, FakeProvider([LLMError("provider down")]))
    assert client.post(f"/api/articles/{ids[2]}/summarize").status_code == 502
    # thin source -> 200 with status "skipped" (not an error)
    res = client.post(f"/api/articles/{ids[0]}/summarize")
    assert res.status_code == 200 and res.json()["summary_status"] == "skipped"
    assert client.post("/api/articles/99999/summarize").status_code == 404


def test_status_endpoint(client):
    body = client.get("/api/status").json()
    assert body["summaries_enabled"] is False
    assert body["articles"] == 0 and body["last_run"] is None


def test_admin_refresh_requires_token_when_configured():
    settings = make_settings(admin_token="secret")
    with TestClient(create_app(settings)) as client:
        client.app.state.pipeline._collectors = []
        assert client.post("/api/admin/refresh").status_code == 401
        assert (
            client.post("/api/admin/refresh", headers={"X-Admin-Token": "wrong"}).status_code == 401
        )
        ok = client.post("/api/admin/refresh", headers={"X-Admin-Token": "secret"})
        assert ok.status_code == 202


def test_health_and_cors(client):
    assert client.get("/health").json() == {"status": "ok"}
    res = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert res.headers["access-control-allow-origin"] == "http://localhost:5173"
