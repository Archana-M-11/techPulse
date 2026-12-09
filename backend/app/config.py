"""Application settings.

Values come from environment variables (or a local `.env` file), with safe
defaults so the app runs out of the box. pydantic-settings validates the types
for us: if you set HN_MAX_CONCURRENCY=abc the app refuses to start.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Used only when LLM_MODEL is empty. Model names change often, so the safe habit
# is to set LLM_MODEL in .env yourself; these are just sensible starting points.
DEFAULT_MODELS: dict[str, str] = {
    "groq": "llama-3.3-70b-versatile",
    "gemini": "gemini-2.5-flash",
    "anthropic": "claude-haiku-5-5",
    "openai_compatible": "gpt-4o-mini",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    # ---- Database -------------------------------------------------------
    database_url: str

    # ---- Web server -----------------------------------------------------
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # If set, POST /api/admin/refresh requires header `X-Admin-Token: <value>`.
    admin_token: str | None = None

    # ---- Hacker News ----------------------------------------------------
    hn_base_url: str = "https://hacker-news.firebaseio.com/v0"
    hn_item_url: str = "https://news.ycombinator.com/item?id={id}"
    hn_request_timeout: float = 10.0  # seconds, per HTTP request
    hn_max_concurrency: int = 10  # how many item requests run at once
    hn_max_limit: int = 100  # upper bound for the ?limit= query param
    hn_collect_limit: int = 40  # stories fetched per scheduled run

    # ---- RSS ------------------------------------------------------------
    rss_request_timeout: float = 15.0
    rss_items_per_feed: int = 15

    # ---- GitHub ---------------------------------------------------------
    # Optional. Without a token GitHub allows ~10 search requests/minute.
    github_token: str | None = None
    github_days: int = 7  # "new repos created in the last N days"
    github_min_stars: int = 50
    github_limit: int = 20

    # ---- Scheduler ------------------------------------------------------
    scheduler_enabled: bool = True
    collect_interval_minutes: int = Field(default=30, ge=5)
    run_pipeline_on_startup: bool = True

    # ---- LLM / summaries --------------------------------------------------
    # "none" disables summaries (the dashboard still shows headlines).
    llm_provider: Literal["none", "gemini", "groq", "openai_compatible", "anthropic"] = "none"
    llm_api_key: str | None = None
    llm_model: str | None = None  # provider default is used when empty
    llm_base_url: str | None = None  # only for openai_compatible (e.g. Ollama)
    llm_timeout: float = 60.0
    # Retries INSIDE one call for temporary problems (timeouts, 5xx, bad JSON).
    # Waits llm_retry_base_seconds, then x2, x2... (exponential backoff).
    llm_max_attempts: int = Field(default=3, ge=1, le=6)
    llm_retry_base_seconds: float = Field(default=2.0, ge=0)
    # Retries ACROSS pipeline runs for an article whose summary failed.
    # The wait before the next try is summary_retry_base_minutes, x2, x2...
    summary_max_retries: int = Field(default=3, ge=0, le=10)
    summary_retry_base_minutes: int = Field(default=15, ge=1)
    summaries_per_run: int = Field(default=15, ge=0, le=100)
    llm_delay_seconds: float = 4.0  # pause between calls (free tiers rate limit)
    article_fetch_timeout: float = 10.0
    # Articles older than this are never summarized/shown by default.
    max_article_age_days: int = 7


@lru_cache
def get_settings() -> Settings:
    """Create Settings once and reuse it (cached)."""
    return Settings()
