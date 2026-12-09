"""Get the readable text of an article.

RSS and Hacker News usually give only a headline or a short description. A good
summary needs the real article, so we download the page and extract its text.
This is best-effort: many sites block bots, need JavaScript, or sit behind
paywalls. We never try to get around that. Instead we return a clear FAILURE
CODE, so the pipeline can tell "will never work" (skip, don't retry) from
"temporary problem" (try again later).

Extraction strategy for a downloaded page (in this order):
  1. BeautifulSoup: grab the paragraphs of <article>/<main>.  (cheap, predictable)
  2. Trafilatura: a library built for article extraction.     (handles odd layouts)
  3. Validate the text; reject cookie walls, "enable JavaScript" pages and stubs.

Safety, unchanged from before: only public http(s) URLs, every redirect hop is
checked (not just the last one), response size and timeouts are capped.
"""

import asyncio
import base64
import ipaddress
import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura
from bs4 import BeautifulSoup

# Extraction problems are logged under their own name, separate from LLM problems.
logger = logging.getLogger("techpulse.extraction")

MAX_DOWNLOAD_BYTES = 1_500_000
MAX_TEXT_CHARS = 6000
MIN_TEXT_CHARS = 400  # a real article has at least a few paragraphs
MAX_REDIRECTS = 5
_NOISE_TAGS = ["script", "style", "nav", "footer", "aside", "header", "form", "noscript", "figure"]

# ---- failure codes ------------------------------------------------------------------
# Permanent: retrying will not help, so the article is "skipped".
GOOGLE_NEWS = "google_news"
BLOCKED = "blocked"
NOT_FOUND = "not_found"
NON_HTML = "non_html"
UNSAFE_URL = "unsafe_url"
UNREADABLE = "unreadable"  # no readable article text (JavaScript page, stub...)
PAYWALL = "paywall_or_wall"  # a cookie / login / subscribe wall instead of the article
HTTP_ERROR = "http_error"
TOO_MANY_REDIRECTS = "too_many_redirects"
# Temporary: worth trying again later.
TIMEOUT = "timeout"
NETWORK = "network_error"
SERVER_ERROR = "server_error"  # HTTP 5xx or 429 from the publisher

_RETRYABLE = {TIMEOUT, NETWORK, SERVER_ERROR}


@dataclass(frozen=True)
class FetchResult:
    text: str | None = None
    method: str | None = None  # "beautifulsoup" or "trafilatura" when text is set
    failure: str | None = None  # one of the codes above when text is None
    detail: str = ""  # short human-readable reason (goes into summary_note)

    @property
    def retryable(self) -> bool:
        return self.failure in _RETRYABLE


# ---- URL safety ---------------------------------------------------------------------


def is_safe_public_url(url: str) -> bool:
    """Basic guard against fetching internal addresses (SSRF).

    We fetch URLs that come from third-party feeds, so we refuse anything that
    isn't plain http(s) to a public-looking host. This blocks the obvious cases
    (localhost, literal private IPs). It does not resolve DNS, so for a
    production deployment also restrict outbound traffic at the network level.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return False
    if host == "localhost" or host.endswith((".local", ".internal")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True  # a normal domain name
    return ip.is_global


# ---- Google News links --------------------------------------------------------------


def is_google_news_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host == "news.google.com" or host.endswith(".news.google.com")


def resolve_google_news_url(url: str) -> str | None:
    """Try to find the real publisher URL inside a Google News link, offline.

    Google News RSS links are wrappers (news.google.com/rss/articles/<id>) that
    lead to a JavaScript page, not to the article. Older ids simply contain the
    publisher URL, base64-encoded; that we can read without any network call.
    Newer ids ("AU_yqL...") are opaque and can only be resolved through an
    undocumented Google endpoint, which we deliberately do not use. For those we
    return None and the article is skipped with a clear reason.
    """
    segments = [s for s in urlsplit(url).path.split("/") if s]
    if "articles" not in segments:
        return None
    index = segments.index("articles") + 1
    if index >= len(segments):
        return None
    token = segments[index]
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except ValueError:
        return None
    if not raw.startswith(b"\x08\x13\x22") or len(raw) < 5:
        return None  # not the legacy layout
    rest = raw[3:]
    length, offset = rest[0], 1
    if length >= 0x80 and len(rest) > 1:  # two-byte varint length
        length, offset = (length & 0x7F) | (rest[1] << 7), 2
    candidate = rest[offset : offset + length].decode("utf-8", errors="ignore")
    if not candidate.startswith(("http://", "https://")):
        return None  # e.g. the new opaque "AU_yqL..." format
    if is_google_news_url(candidate) or not is_safe_public_url(candidate):
        return None
    return candidate


# ---- text extraction ------------------------------------------------------------------


def extract_text(html: str) -> str | None:
    """Strategy 1: BeautifulSoup. Returns None when there is too little text."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(_NOISE_TAGS):
        tag.decompose()

    container = soup.find("article") or soup.find("main") or soup.body or soup
    paragraphs = [p.get_text(" ", strip=True) for p in container.find_all("p")]
    # Short <p>s are usually captions, buttons or cookie banners.
    text = "\n".join(p for p in paragraphs if len(p) >= 40)
    text = text[:MAX_TEXT_CHARS].strip()
    return text if len(text) >= MIN_TEXT_CHARS else None


def extract_with_trafilatura(html: str, url: str | None = None) -> str | None:
    """Strategy 2: Trafilatura. It only parses the HTML we already downloaded
    (it does not do any downloading of its own), so our safety checks still apply."""
    try:
        text = trafilatura.extract(
            html,
            url=url,
            include_comments=False,
            include_tables=False,
            include_images=False,
            output_format="txt",
        )
    except Exception as exc:  # the library is third-party: never let it crash a run
        logger.info("Trafilatura failed on %s: %s", url, exc)
        return None
    text = (text or "").strip()[:MAX_TEXT_CHARS]
    return text if len(text) >= MIN_TEXT_CHARS else None


_WALL_PHRASES = re.compile(
    r"enable javascript|javascript is (?:disabled|required)|verify you are (?:a )?human|"
    r"captcha|access denied|subscribe to (?:continue|read)|sign in to (?:continue|read)|"
    r"create a free account to (?:continue|read)|accept (?:all )?cookies|"
    r"cookies? (?:are|must be) (?:disabled|enabled)",
    re.IGNORECASE,
)


def looks_like_wall(text: str) -> bool:
    """A short 'page' made mostly of a cookie / login / JavaScript notice."""
    return len(text) < 1200 and bool(_WALL_PHRASES.search(text))


def extract_best(html: str, url: str | None = None) -> tuple[str | None, str | None, str | None]:
    """Run the strategies in order. Returns (text, method, failure_code)."""
    saw_wall = False
    for method, extractor in (
        ("beautifulsoup", lambda: extract_text(html)),
        ("trafilatura", lambda: extract_with_trafilatura(html, url)),
    ):
        text = extractor()
        if not text:
            continue
        if looks_like_wall(text):
            saw_wall = True
            continue
        return text, method, None
    return None, None, (PAYWALL if saw_wall else UNREADABLE)


# ---- how much REAL text does a description hold? ---------------------------------------

_REPO_STATS = re.compile(r"The repository has \d+ stars and \d+ forks\.", re.IGNORECASE)


def substantive_length(
    text: str | None, title: str, publisher: str | None, *, is_repo: bool = False
) -> int:
    """Characters of a description that are NOT just a repeat of the headline.

    Google News descriptions are the headline plus the publisher name. Counting
    them as "a description" made the old code summarize a headline and call it
    an article. For GitHub repos the generic star/fork sentence is not content.
    """
    cleaned = _REPO_STATS.sub(" ", text or "")
    if not is_repo:
        for chunk in (title, publisher):
            if chunk:
                cleaned = re.sub(re.escape(chunk), " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[\W_]+", " ", cleaned)
    return len(cleaned.strip())


# ---- downloading ------------------------------------------------------------------------

_FAILURE_TEXT = {
    GOOGLE_NEWS: "Google News link: the publisher's article could not be located "
    "and the feed only gives a headline.",
    BLOCKED: "The publisher blocked automated access to the article.",
    NOT_FOUND: "The article page no longer exists.",
    NON_HTML: "The link is not a web page (for example a PDF or video).",
    UNSAFE_URL: "The link points to a non-public address, so it was not fetched.",
    UNREADABLE: "No readable article text found (the page may be rendered by JavaScript).",
    PAYWALL: "The page shows a cookie, login or subscription wall instead of the article.",
    HTTP_ERROR: "The publisher's server refused the request.",
    TOO_MANY_REDIRECTS: "The link redirected too many times.",
    TIMEOUT: "Timed out downloading the article page.",
    NETWORK: "Network error downloading the article page.",
    SERVER_ERROR: "The publisher's server had a temporary problem.",
}


def _failure(code: str, extra: str = "") -> FetchResult:
    detail = _FAILURE_TEXT[code] + (f" ({extra})" if extra else "")
    return FetchResult(failure=code, detail=detail)


def _status_failure(status: int) -> FetchResult:
    if status in (401, 403):
        return _failure(BLOCKED, f"HTTP {status}")
    if status in (404, 410):
        return _failure(NOT_FOUND, f"HTTP {status}")
    if status == 429 or status >= 500:
        return _failure(SERVER_ERROR, f"HTTP {status}")
    return _failure(HTTP_ERROR, f"HTTP {status}")


class ArticleTextFetcher:
    def __init__(self, client: httpx.AsyncClient, timeout: float = 10.0) -> None:
        self._client = client
        self._timeout = timeout

    async def fetch(self, url: str) -> str | None:
        """Text only (or None). Kept for simple callers; `fetch_article` says WHY it failed."""
        return (await self.fetch_article(url)).text

    async def fetch_article(self, url: str) -> FetchResult:
        if is_google_news_url(url):
            resolved = resolve_google_news_url(url)
            if resolved is None:
                logger.info("Google News link not resolvable: %s", url[:120])
                return _failure(GOOGLE_NEWS)
            url = resolved

        html, final_url, failed = await self._download(url)
        if failed is not None:
            logger.info("Extraction: could not fetch %s: %s", url[:120], failed.detail)
            return failed
        assert html is not None

        # BeautifulSoup/Trafilatura are CPU-bound: keep them off the event loop.
        text, method, code = await asyncio.to_thread(extract_best, html, final_url)
        if text is None:
            result = _failure(code or UNREADABLE)
            logger.info("Extraction: no usable text from %s: %s", url[:120], result.detail)
            return result
        logger.info("Extraction: %d chars from %s via %s", len(text), url[:120], method)
        return FetchResult(text=text, method=method)

    async def _download(self, url: str) -> tuple[str | None, str, FetchResult | None]:
        """Download one page, following redirects by hand so that EVERY hop is
        checked against the safe-URL rules (not just the final address)."""
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            if not is_safe_public_url(current):
                return None, current, _failure(UNSAFE_URL)
            if is_google_news_url(current):  # redirected into a Google JavaScript page
                return None, current, _failure(GOOGLE_NEWS)
            try:
                async with self._client.stream(
                    "GET",
                    current,
                    timeout=self._timeout,
                    follow_redirects=False,
                    headers={"Accept": "text/html,application/xhtml+xml"},
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            return None, current, _failure(HTTP_ERROR, "redirect without target")
                        current = urljoin(current, location)
                        continue
                    if response.status_code >= 400:
                        return None, current, _status_failure(response.status_code)
                    content_type = response.headers.get("content-type", "").lower()
                    if "html" not in content_type:
                        return None, current, _failure(NON_HTML)

                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_DOWNLOAD_BYTES:
                            break  # enough to find the article; don't download a giant page
                    encoding = response.encoding or "utf-8"
                    return bytes(body).decode(encoding, errors="replace"), current, None
            except httpx.TimeoutException:
                return None, current, _failure(TIMEOUT)
            except httpx.HTTPError as exc:
                return None, current, _failure(NETWORK, type(exc).__name__)
        return None, current, _failure(TOO_MANY_REDIRECTS)
