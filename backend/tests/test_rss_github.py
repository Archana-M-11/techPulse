import httpx
import pytest
import respx

from app.collectors.base import CollectorError
from app.collectors.github import SEARCH_URL, GitHubCollector
from app.collectors.rss import FeedSpec, RSSCollector
from tests.conftest import make_settings

GOOGLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Google News</title>
<item>
  <title>Hackers breach big bank - Reuters</title>
  <link>https://news.google.com/rss/articles/abc123</link>
  <guid>abc123</guid>
  <pubDate>Wed, 25 Nov 2026 10:30:00 GMT</pubDate>
  <description>&lt;a href="x"&gt;Hackers breach big bank&lt;/a&gt;</description>
  <source url="https://reuters.com">Reuters</source>
</item>
<item><title>No link here</title></item>
<item>
  <title>Second story - Wired</title>
  <link>https://news.google.com/rss/articles/def456</link>
  <pubDate>Wed, 25 Nov 2026 09:00:00 GMT</pubDate>
  <source url="https://wired.com">Wired</source>
</item>
</channel></rss>"""

DIRECT_RSS = """<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item>
  <title>Startup X launches tool</title>
  <link>https://techcrunch.com/2026/11/25/startup-x/</link>
  <pubDate>Wed, 25 Nov 2026 08:00:00 +0000</pubDate>
  <description>Short teaser</description>
  <content:encoded><![CDATA[<p>The full article body with <b>details</b>.</p>]]></content:encoded>
</item></channel></rss>"""

FEED_A = FeedSpec("A", "https://feeds.test/a", category_hint="Cybersecurity")
FEED_B = FeedSpec("B", "https://feeds.test/b", publisher="TechCrunch")


@respx.mock
async def test_rss_parses_google_news_and_skips_entries_without_link():
    respx.get(FEED_A.url).respond(text=GOOGLE_RSS)
    async with httpx.AsyncClient() as client:
        result = await RSSCollector(client, make_settings(), feeds=[FEED_A]).collect()

    assert len(result.articles) == 2
    assert result.skipped == 1
    first = result.articles[0]
    assert first.title == "Hackers breach big bank"  # publisher suffix removed
    assert first.publisher == "Reuters"
    assert first.category_hint == "Cybersecurity"
    assert first.published_at is not None and first.published_at.year == 2026
    assert first.item_type == "news"


@respx.mock
async def test_rss_prefers_full_content_over_summary():
    respx.get(FEED_B.url).respond(text=DIRECT_RSS)
    async with httpx.AsyncClient() as client:
        result = await RSSCollector(client, make_settings(), feeds=[FEED_B]).collect()

    article = result.articles[0]
    assert article.publisher == "TechCrunch"
    assert "full article body" in article.text


@respx.mock
async def test_rss_one_failing_feed_does_not_stop_others():
    respx.get(FEED_A.url).respond(status_code=500)
    respx.get(FEED_B.url).respond(text=DIRECT_RSS)
    async with httpx.AsyncClient() as client:
        result = await RSSCollector(client, make_settings(), feeds=[FEED_A, FEED_B]).collect()
    assert len(result.articles) == 1


@respx.mock
async def test_rss_all_feeds_failing_raises():
    respx.get(FEED_A.url).mock(side_effect=httpx.ConnectTimeout("slow"))
    respx.get(FEED_B.url).respond(text="this is not xml at all")
    async with httpx.AsyncClient() as client:
        with pytest.raises(CollectorError):
            await RSSCollector(client, make_settings(), feeds=[FEED_A, FEED_B]).collect()


@respx.mock
async def test_rss_respects_per_feed_limit():
    respx.get(FEED_A.url).respond(text=GOOGLE_RSS)
    async with httpx.AsyncClient() as client:
        result = await RSSCollector(client, make_settings(), feeds=[FEED_A]).collect(limit=1)
    assert len(result.articles) == 1


# ---- GitHub -----------------------------------------------------------------------

REPO = {
    "id": 99,
    "full_name": "octo/cool-lib",
    "html_url": "https://github.com/octo/cool-lib",
    "description": "A cool library for parsing things",
    "stargazers_count": 1234,
    "forks_count": 56,
    "language": "Rust",
    "topics": ["parser", "cli"],
    "created_at": "2026-11-20T10:11:12Z",
    "owner": {"login": "octo"},
}


@respx.mock
async def test_github_maps_repos_and_sends_token():
    route = respx.get(SEARCH_URL).respond(
        json={"items": [REPO, {"id": 1, "full_name": "x/private", "private": True}, {}]}
    )
    async with httpx.AsyncClient() as client:
        collector = GitHubCollector(client, make_settings(github_token="tok"))
        result = await collector.collect()

    assert route.calls.last.request.headers["authorization"] == "Bearer tok"
    assert len(result.articles) == 1 and result.skipped == 2
    repo = result.articles[0]
    assert repo.score == 1234
    assert repo.item_type == "repo"
    assert repo.published_at is not None
    assert "Primary language: Rust" in repo.text
    assert "parser" in repo.text


@respx.mock
async def test_github_rate_limit_gives_helpful_error():
    respx.get(SEARCH_URL).respond(status_code=403, headers={"x-ratelimit-remaining": "0"})
    async with httpx.AsyncClient() as client:
        with pytest.raises(CollectorError, match="GITHUB_TOKEN"):
            await GitHubCollector(client, make_settings()).collect()


@respx.mock
async def test_github_bad_payloads_raise_collector_error():
    async with httpx.AsyncClient() as client:
        collector = GitHubCollector(client, make_settings())
        respx.get(SEARCH_URL).respond(status_code=500)
        with pytest.raises(CollectorError):
            await collector.collect()

        respx.get(SEARCH_URL).respond(content=b"<html>nope</html>")
        with pytest.raises(CollectorError):
            await collector.collect()

        respx.get(SEARCH_URL).respond(json={"unexpected": True})
        with pytest.raises(CollectorError):
            await collector.collect()
