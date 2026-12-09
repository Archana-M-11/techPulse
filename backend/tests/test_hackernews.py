"""Tests use `respx` to fake the Hacker News API, so they run offline and fast."""

import httpx
import pytest
import respx

from app.collectors.base import CollectorError
from app.collectors.hackernews import HackerNewsCollector

BASE = "https://hacker-news.firebaseio.com/v0"


def story(item_id: int, **overrides) -> dict:
    data = {
        "id": item_id,
        "type": "story",
        "title": f"Story {item_id}",
        "url": f"https://example.com/{item_id}",
        "score": 100,
        "by": "alice",
        "time": 1_700_000_000,
        "descendants": 5,
    }
    data.update(overrides)
    return data


@respx.mock
async def test_collects_valid_stories(settings):
    respx.get(f"{BASE}/topstories.json").respond(json=[1, 2])
    respx.get(f"{BASE}/item/1.json").respond(json=story(1))
    respx.get(f"{BASE}/item/2.json").respond(json=story(2, score=7))

    async with httpx.AsyncClient() as client:
        result = await HackerNewsCollector(client, settings).collect(limit=2)

    assert [a.source_id for a in result.articles] == ["1", "2"]  # order preserved
    assert result.articles[1].score == 7
    assert result.articles[0].published_at is not None
    assert result.skipped == 0


@respx.mock
async def test_skips_deleted_dead_null_and_non_story_items(settings):
    respx.get(f"{BASE}/topstories.json").respond(json=[1, 2, 3, 4, 5])
    respx.get(f"{BASE}/item/1.json").respond(json=story(1))
    respx.get(f"{BASE}/item/2.json").respond(json={"id": 2, "deleted": True})
    respx.get(f"{BASE}/item/3.json").respond(json=story(3, dead=True))
    respx.get(f"{BASE}/item/4.json").respond(content=b"null")
    respx.get(f"{BASE}/item/5.json").respond(json=story(5, type="job"))

    async with httpx.AsyncClient() as client:
        result = await HackerNewsCollector(client, settings).collect(limit=5)

    assert len(result.articles) == 1
    assert result.skipped == 4


@respx.mock
async def test_missing_url_is_allowed_and_typed(settings):
    ask = story(1, title="Ask HN: Best Python book?", text="<p>Thoughts?</p>")
    del ask["url"]
    respx.get(f"{BASE}/topstories.json").respond(json=[1])
    respx.get(f"{BASE}/item/1.json").respond(json=ask)

    async with httpx.AsyncClient() as client:
        result = await HackerNewsCollector(client, settings).collect(limit=1)

    article = result.articles[0]
    assert article.url is None
    assert article.item_type == "ask_hn"
    assert "news.ycombinator.com/item?id=1" in str(article.discussion_url)


@respx.mock
async def test_malformed_url_skips_only_that_story(settings):
    respx.get(f"{BASE}/topstories.json").respond(json=[1, 2])
    respx.get(f"{BASE}/item/1.json").respond(json=story(1, url="not a url"))
    respx.get(f"{BASE}/item/2.json").respond(json=story(2))

    async with httpx.AsyncClient() as client:
        result = await HackerNewsCollector(client, settings).collect(limit=2)

    assert [a.source_id for a in result.articles] == ["2"]
    assert result.skipped == 1


@respx.mock
async def test_one_failing_item_does_not_break_the_rest(settings):
    respx.get(f"{BASE}/topstories.json").respond(json=[1, 2])
    respx.get(f"{BASE}/item/1.json").respond(status_code=500)
    respx.get(f"{BASE}/item/2.json").respond(json=story(2))

    async with httpx.AsyncClient() as client:
        result = await HackerNewsCollector(client, settings).collect(limit=2)

    assert len(result.articles) == 1
    assert result.skipped == 1


@respx.mock
async def test_story_list_failure_raises_collector_error(settings):
    respx.get(f"{BASE}/topstories.json").respond(status_code=503)

    async with httpx.AsyncClient() as client:
        with pytest.raises(CollectorError):
            await HackerNewsCollector(client, settings).collect(limit=5)


@respx.mock
async def test_timeout_raises_collector_error(settings):
    respx.get(f"{BASE}/topstories.json").mock(side_effect=httpx.ConnectTimeout("slow"))

    async with httpx.AsyncClient() as client:
        with pytest.raises(CollectorError):
            await HackerNewsCollector(client, settings).collect(limit=5)


@respx.mock
async def test_all_items_failing_raises_collector_error(settings):
    respx.get(f"{BASE}/topstories.json").respond(json=[1, 2])
    respx.get(f"{BASE}/item/1.json").respond(status_code=500)
    respx.get(f"{BASE}/item/2.json").respond(status_code=500)

    async with httpx.AsyncClient() as client:
        with pytest.raises(CollectorError):
            await HackerNewsCollector(client, settings).collect(limit=2)


# ---- endpoint tests (through FastAPI) ------------------------------------


@respx.mock
def test_endpoint_returns_structured_json(client):
    respx.get(f"{BASE}/topstories.json").respond(json=[1])
    respx.get(f"{BASE}/item/1.json").respond(json=story(1))

    response = client.get("/news/hackernews?limit=1")

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "hackernews"
    assert body["count"] == 1
    assert body["articles"][0]["title"] == "Story 1"


@respx.mock
def test_endpoint_returns_502_when_hn_is_down(client):
    respx.get(f"{BASE}/topstories.json").respond(status_code=500)

    response = client.get("/news/hackernews")

    assert response.status_code == 502


def test_endpoint_validates_query_params(client):
    assert client.get("/news/hackernews?limit=0").status_code == 422
    assert client.get("/news/hackernews?limit=1000").status_code == 422
    assert client.get("/news/hackernews?feed=bogus").status_code == 422
