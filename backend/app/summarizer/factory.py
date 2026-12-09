"""Pick the LLM from settings. This is the ONLY place that knows which
providers exist; switching provider = changing LLM_PROVIDER in .env.

groq and gemini use the LangChain packages that are installed by default
(langchain-groq, langchain-google-genai). anthropic and openai_compatible
(Ollama, OpenRouter...) are optional: install the matching package first, e.g.
    uv add langchain-anthropic     or     uv add langchain-openai
"""

import logging

from langchain_core.language_models.chat_models import BaseChatModel

from app.config import DEFAULT_MODELS, Settings
from app.summarizer.base import LLMProvider
from app.summarizer.llm import LangChainSummaryProvider

logger = logging.getLogger(__name__)

TEMPERATURE = 0.2  # low: we want faithful summaries, not creative ones


def _build_chat_model(settings: Settings, model: str) -> BaseChatModel:
    """Create the LangChain chat model for settings.llm_provider.

    SDK-level retries are switched off (max_retries=0): the Summarizer owns the
    retry/backoff logic, so retries are not multiplied behind our back.
    """
    name, key, timeout = settings.llm_provider, settings.llm_api_key, settings.llm_timeout

    if name == "groq":
        from langchain_groq import ChatGroq

        extra = {"base_url": settings.llm_base_url} if settings.llm_base_url else {}
        return ChatGroq(
            model=model,
            api_key=key,
            temperature=TEMPERATURE,
            timeout=timeout,
            max_retries=0,
            **extra,
        )
    if name == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=model, api_key=key, temperature=TEMPERATURE, timeout=timeout, max_retries=0
        )
    if name == "anthropic":
        from langchain_anthropic import ChatAnthropic  # optional dependency

        return ChatAnthropic(
            model=model, api_key=key, temperature=TEMPERATURE, timeout=timeout, max_retries=0
        )
    if name == "openai_compatible":
        from langchain_openai import ChatOpenAI  # optional dependency

        return ChatOpenAI(
            model=model,
            api_key=key or "not-needed",  # local servers like Ollama ignore the key
            base_url=settings.llm_base_url,
            temperature=TEMPERATURE,
            timeout=timeout,
            max_retries=0,
        )
    raise ValueError(f"Unknown LLM provider: {name}")


def create_provider(settings: Settings) -> LLMProvider | None:
    """Return a provider, or None when summaries are disabled/misconfigured."""
    name = settings.llm_provider
    if name == "none":
        return None

    # Ollama and other local servers don't need a key, everything else does.
    needs_key = not (name == "openai_compatible" and settings.llm_base_url)
    if needs_key and not settings.llm_api_key:
        logger.warning("LLM_PROVIDER=%s but LLM_API_KEY is empty: summaries disabled", name)
        return None

    model = settings.llm_model or DEFAULT_MODELS[name]
    try:
        chat_model = _build_chat_model(settings, model)
    except ImportError as exc:
        package = {"anthropic": "langchain-anthropic", "openai_compatible": "langchain-openai"}.get(
            name, "the LangChain package for this provider"
        )
        logger.warning(
            "LLM_PROVIDER=%s needs %s (`uv add %s`): summaries disabled", name, package, package
        )
        logger.debug("Import error: %s", exc)
        return None
    return LangChainSummaryProvider(name, model, chat_model)
