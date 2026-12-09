"""GitHub collector: popular NEW repositories.

GitHub has no official "trending" API. The closest free approach is the search
API: repositories created in the last N days, sorted by stars. That surfaces
brand-new projects that are gaining attention quickly.

Rate limits: ~10 search requests/minute without a token, 30 with a free
personal access token (GITHUB_TOKEN in .env). We make only one request per run.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.collectors.base import BaseCollector, CollectionResult, CollectorError
from app.config import Settings
from app.schemas.article import RawArticle

logger = logging.getLogger(__name__)

SEARCH_URL = "https://api.github.com/search/repositories"


class GitHubCollector(BaseCollector):
    source_name = "github"

    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        self._client = client
        self._settings = settings

    async def collect(self, limit: int | None = None) -> CollectionResult:
        limit = limit or self._settings.github_limit
        since = (datetime.now(UTC) - timedelta(days=self._settings.github_days)).date()
        params = {
            "q": f"created:>{since.isoformat()} stars:>{self._settings.github_min_stars}",
            "sort": "stars",
            "order": "desc",
            "per_page": min(limit, 100),
        }
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._settings.github_token:
            headers["Authorization"] = f"Bearer {self._settings.github_token}"

        try:
            response = await self._client.get(
                SEARCH_URL, params=params, headers=headers, timeout=15.0
            )
        except httpx.TimeoutException as exc:
            raise CollectorError("Timed out calling the GitHub API") from exc
        except httpx.HTTPError as exc:
            raise CollectorError(f"Network error calling the GitHub API: {exc}") from exc

        if response.status_code in (403, 429):
            # GitHub signals rate limiting with 403/429 and remaining == 0.
            if response.headers.get("x-ratelimit-remaining") == "0" or response.status_code == 429:
                raise CollectorError(
                    "GitHub rate limit reached. Set GITHUB_TOKEN in .env for a higher limit."
                )
        if response.status_code >= 400:
            raise CollectorError(f"GitHub API returned HTTP {response.status_code}")

        try:
            data = response.json()
        except ValueError as exc:
            raise CollectorError("GitHub API returned invalid JSON") from exc
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise CollectorError("Unexpected response format from the GitHub API")

        result = CollectionResult()
        for item in items[:limit]:
            article = self._to_article(item) if isinstance(item, dict) else None
            if article is None:
                result.skipped += 1
            else:
                result.articles.append(article)
        return result

    def _to_article(self, repo: dict[str, Any]) -> RawArticle | None:
        full_name = repo.get("full_name")
        html_url = repo.get("html_url")
        repo_id = repo.get("id")
        if not full_name or not html_url or repo_id is None or repo.get("private"):
            return None

        description = (repo.get("description") or "").strip()
        title = f"{full_name}: {description}" if description else full_name

        # Build the "text" the summarizer will see. Only real facts from the API.
        facts = [description] if description else []
        if repo.get("language"):
            facts.append(f"Primary language: {repo['language']}.")
        facts.append(
            f"The repository has {repo.get('stargazers_count', 0)} stars and "
            f"{repo.get('forks_count', 0)} forks."
        )
        topics = repo.get("topics") or []
        if topics:
            facts.append("Topics: " + ", ".join(str(t) for t in topics[:10]) + ".")

        created = repo.get("created_at")
        try:
            published_at = (
                datetime.fromisoformat(created.replace("Z", "+00:00")) if created else None
            )
        except ValueError:
            published_at = None

        try:
            return RawArticle(
                title=title[:300],
                url=html_url,
                source=self.source_name,
                source_id=str(repo_id),
                publisher="GitHub",
                published_at=published_at,
                score=int(repo.get("stargazers_count") or 0),
                author=(repo.get("owner") or {}).get("login"),
                text=" ".join(facts),
                item_type="repo",
                category_hint="Developer Tools",
            )
        except ValueError as exc:
            logger.warning("Skipping repo %s: %s", full_name, exc)
            return None
