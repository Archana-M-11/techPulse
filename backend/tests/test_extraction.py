"""Getting article text: download, redirects, extraction fallbacks, failure reasons.

All HTTP is mocked with respx, so these run offline.
"""

import base64

import httpx
import pytest
import respx

from app.summarizer import content as c
from app.summarizer.content import (
    ArticleTextFetcher,
    extract_best,
    extract_text,
    extract_with_trafilatura,
    is_safe_public_url,
    resolve_google_news_url,
    substantive_length,
)

SENTENCE = "Researchers released a new open model today and explained how it was trained. "

# A normal article page: BeautifulSoup finds the <p> paragraphs.
HTML = """<html><body><nav><p>Menu menu menu menu menu menu menu menu menu menu menu</p></nav>
<article><p>{p}</p><p>short</p><p>{p}</p><script>var x=1;</script></article>
<footer><p>Footer text that should not be included in the extracted article body ok</p></footer>
</body></html>""".format(p="A real paragraph of the article with enough words to count. " * 4)

# A page whose text is NOT in <p> tags (just <br> separated): BeautifulSoup finds nothing,
# Trafilatura still extracts it. This is the "fallback" case.
HTML_NO_PARAGRAPHS = (
    "<html><body><div class='article-body'>"
    + "<br><br>".join(SENTENCE * 2 for _ in range(4))
    + "</div></body></html>"
)

WALL_HTML = (
    "<html><body><article><p>Please enable JavaScript and accept all cookies to continue "
    "reading this page, we need to verify you are human first.</p></article></body></html>"
)


def google_news_url(target: str | None) -> str:
    """Build a legacy-format Google News wrapper link that contains `target`."""
    payload = b"\x08\x13\x22" + bytes([len(target)]) + target.encode() + b"\xd2\x01\x00"
    token = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"https://news.google.com/rss/articles/{token}?oc=5"


# ---- extraction functions ------------------------------------------------------------


def test_beautifulsoup_keeps_article_paragraphs_only():
    text = extract_text(HTML)
    assert text and "real paragraph" in text
    assert "Menu" not in text and "Footer" not in text and "short" not in text


def test_extract_returns_none_for_thin_pages():
    assert extract_text("<html><body><p>tiny</p></body></html>") is None
    assert extract_best("<html><body><p>tiny</p></body></html>")[2] == c.UNREADABLE


def test_trafilatura_fallback_when_beautifulsoup_finds_nothing():
    assert extract_text(HTML_NO_PARAGRAPHS) is None  # strategy 1 fails...
    assert extract_with_trafilatura(HTML_NO_PARAGRAPHS)  # ...strategy 2 works
    text, method, failure = extract_best(HTML_NO_PARAGRAPHS)
    assert method == "trafilatura" and failure is None
    assert "open model" in text


def test_extract_best_prefers_beautifulsoup_when_it_works():
    assert extract_best(HTML)[1] == "beautifulsoup"


def test_cookie_or_javascript_wall_is_rejected():
    text, method, failure = extract_best(
        "<html><body><article><p>" + WALL_HTML[40:] * 6 + "</p></article></body></html>"
    )
    assert text is None and failure in (c.PAYWALL, c.UNREADABLE)
    assert c.looks_like_wall("Please enable JavaScript to continue. " * 3)
    assert not c.looks_like_wall(SENTENCE * 40)  # long real text is never a "wall"


def test_is_safe_public_url():
    assert is_safe_public_url("https://example.com/x")
    for bad in (
        "ftp://example.com",
        "http://localhost:8000",
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/",
        "http://printer.local/",
        "not a url",
    ):
        assert not is_safe_public_url(bad), bad


def test_substantive_length_ignores_headline_and_publisher_echo():
    title = "OpenAI announces a new reasoning model for enterprise developers"
    echo = f"{title}  Reuters"  # what a Google News description looks like
    assert substantive_length(echo, title, "Reuters") == 0
    assert substantive_length(echo + " " + SENTENCE * 3, title, "Reuters") > 150
    stats = "A fast CLI. The repository has 120 stars and 4 forks."
    assert substantive_length(stats, "owner/repo: A fast CLI", "GitHub", is_repo=True) < 20


# ---- Google News links ------------------------------------------------------------------


def test_google_news_legacy_link_is_resolved_offline():
    url = google_news_url("https://www.publisher.com/story/42")
    assert resolve_google_news_url(url) == "https://www.publisher.com/story/42"


def test_google_news_opaque_or_unsafe_links_are_not_resolved():
    assert resolve_google_news_url("https://news.google.com/rss/articles/CBMiAU_yqLopaque") is None
    assert resolve_google_news_url("https://news.google.com/foo") is None
    assert resolve_google_news_url(google_news_url("http://127.0.0.1/admin")) is None
    assert resolve_google_news_url(google_news_url("https://news.google.com/x")) is None


@respx.mock
async def test_unresolvable_google_news_link_fails_fast_without_any_request():
    # respx raises on any request that has no mock route; so "no failure code other
    # than google_news" proves that nothing was downloaded.
    async with httpx.AsyncClient() as client:
        result = await ArticleTextFetcher(client).fetch_article(
            "https://news.google.com/rss/articles/CBMiAU_yqLopaque"
        )
    assert result.failure == c.GOOGLE_NEWS and not result.retryable
    assert "Google News" in result.detail


@respx.mock
async def test_resolvable_google_news_link_downloads_the_publisher_page():
    respx.get("https://www.publisher.com/story/42").respond(
        text=HTML, headers={"content-type": "text/html"}
    )
    async with httpx.AsyncClient() as client:
        result = await ArticleTextFetcher(client).fetch_article(
            google_news_url("https://www.publisher.com/story/42")
        )
    assert result.text and result.method == "beautifulsoup"


# ---- downloading -------------------------------------------------------------------------


@respx.mock
async def test_fetch_success_reports_the_method_used():
    respx.get("https://example.com/ok").respond(text=HTML, headers={"content-type": "text/html"})
    respx.get("https://example.com/br").respond(
        text=HTML_NO_PARAGRAPHS, headers={"content-type": "text/html; charset=utf-8"}
    )
    async with httpx.AsyncClient() as client:
        fetcher = ArticleTextFetcher(client)
        ok = await fetcher.fetch_article("https://example.com/ok")
        fallback = await fetcher.fetch_article("https://example.com/br")
        assert "real paragraph" in (await fetcher.fetch("https://example.com/ok") or "")
    assert ok.method == "beautifulsoup"
    assert fallback.method == "trafilatura"


@respx.mock
@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (403, c.BLOCKED, False),
        (401, c.BLOCKED, False),
        (404, c.NOT_FOUND, False),
        (410, c.NOT_FOUND, False),
        (418, c.HTTP_ERROR, False),
        (429, c.SERVER_ERROR, True),
        (500, c.SERVER_ERROR, True),
        (503, c.SERVER_ERROR, True),
    ],
)
async def test_http_errors_map_to_permanent_or_temporary_failures(status, code, retryable):
    respx.get("https://example.com/x").respond(status_code=status)
    async with httpx.AsyncClient() as client:
        result = await ArticleTextFetcher(client).fetch_article("https://example.com/x")
    assert result.text is None
    assert (result.failure, result.retryable) == (code, retryable)


@respx.mock
async def test_timeouts_and_network_errors_are_temporary_failures():
    respx.get("https://example.com/slow").mock(side_effect=httpx.ConnectTimeout("slow"))
    respx.get("https://example.com/down").mock(side_effect=httpx.ConnectError("down"))
    async with httpx.AsyncClient() as client:
        fetcher = ArticleTextFetcher(client)
        slow = await fetcher.fetch_article("https://example.com/slow")
        down = await fetcher.fetch_article("https://example.com/down")
    assert (slow.failure, slow.retryable) == (c.TIMEOUT, True)
    assert (down.failure, down.retryable) == (c.NETWORK, True)


@respx.mock
async def test_non_html_and_unreadable_and_wall_pages_are_permanent_failures():
    respx.get("https://example.com/pdf").respond(
        content=b"%PDF", headers={"content-type": "application/pdf"}
    )
    respx.get("https://example.com/js").respond(
        text="<html><body><div id='root'></div><script>app()</script></body></html>",
        headers={"content-type": "text/html"},
    )
    respx.get("https://example.com/wall").respond(
        text=WALL_HTML * 1, headers={"content-type": "text/html"}
    )
    async with httpx.AsyncClient() as client:
        fetcher = ArticleTextFetcher(client)
        pdf = await fetcher.fetch_article("https://example.com/pdf")
        js = await fetcher.fetch_article("https://example.com/js")
        wall = await fetcher.fetch_article("https://example.com/wall")
        private = await fetcher.fetch_article("http://localhost/secret")
    assert pdf.failure == c.NON_HTML
    assert js.failure == c.UNREADABLE and "JavaScript" in js.detail
    assert wall.failure in (c.PAYWALL, c.UNREADABLE) and wall.text is None
    assert private.failure == c.UNSAFE_URL
    assert not any(r.retryable for r in (pdf, js, wall, private))


@respx.mock
async def test_redirects_are_followed_and_every_hop_is_checked():
    respx.get("https://short.example/a").respond(
        status_code=301, headers={"location": "https://example.com/final"}
    )
    respx.get("https://example.com/final").respond(text=HTML, headers={"content-type": "text/html"})
    # A redirect into the internal network must be refused BEFORE any request is made.
    respx.get("https://evil.example/r").respond(
        status_code=302, headers={"location": "http://169.254.169.254/latest/meta-data"}
    )
    internal = respx.get("http://169.254.169.254/latest/meta-data").respond(text="secret")
    # A redirect into Google's JavaScript page is reported as a Google News problem.
    respx.get("https://redirects.example/g").respond(
        status_code=302, headers={"location": "https://news.google.com/consent?x=1"}
    )
    respx.get("https://loop.example/l").respond(
        status_code=302, headers={"location": "https://loop.example/l"}
    )
    async with httpx.AsyncClient() as client:
        fetcher = ArticleTextFetcher(client)
        good = await fetcher.fetch_article("https://short.example/a")
        evil = await fetcher.fetch_article("https://evil.example/r")
        google = await fetcher.fetch_article("https://redirects.example/g")
        loop = await fetcher.fetch_article("https://loop.example/l")
    assert good.text
    assert evil.failure == c.UNSAFE_URL and not internal.called
    assert google.failure == c.GOOGLE_NEWS
    assert loop.failure == c.TOO_MANY_REDIRECTS


@respx.mock
async def test_huge_pages_are_cut_off_but_still_read():
    big = HTML + ("<!-- filler -->" * 200_000)  # ~3 MB
    respx.get("https://example.com/big").respond(text=big, headers={"content-type": "text/html"})
    async with httpx.AsyncClient() as client:
        result = await ArticleTextFetcher(client).fetch_article("https://example.com/big")
    assert result.text and "real paragraph" in result.text
