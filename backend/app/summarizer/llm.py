"""LangChain-based LLM provider.

LangChain does three jobs for us here, replacing hand-written HTTP and JSON code:
  1. ChatPromptTemplate   builds the system + user messages.
  2. A chat model         (ChatGroq, ChatGoogleGenerativeAI, ...) talks to the API.
  3. with_structured_output(SummaryDraft)  makes the model return data that already
     matches our Pydantic schema (using the provider's native tool/JSON mode).

The chain is a plain pipeline (LCEL):   prompt | structured_model
There is no agent and no graph: one fixed step, one answer.

LLM problems are logged under "techpulse.llm", separate from extraction problems.
"""

import json
import logging
from typing import Any

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import Runnable
from pydantic import ValidationError

from app.schemas.summary import SummaryDraft
from app.summarizer.base import (
    LLMAuthError,
    LLMError,
    LLMInvalidOutputError,
    LLMProvider,
    LLMRateLimitError,
    LLMTransientError,
    SummaryRequest,
)
from app.summarizer.prompts import build_summary_prompt

logger = logging.getLogger("techpulse.llm")


def build_chain(chat_model: BaseChatModel) -> tuple[Runnable, str]:
    """prompt | model-with-structured-output. Returns (chain, mode) for logging.

    Preferred: the model's NATIVE structured output (with_structured_output).
    Fallback: models that cannot do it raise NotImplementedError; then we put
    format instructions in the prompt and parse the reply with a Pydantic parser.
    """
    try:
        structured = chat_model.with_structured_output(SummaryDraft)
        return build_summary_prompt() | structured, "native"
    except NotImplementedError:
        parser = PydanticOutputParser(pydantic_object=SummaryDraft)
        prompt = build_summary_prompt(parser.get_format_instructions())
        return prompt | chat_model | parser, "parser"


# ---- turning SDK exceptions into our own small set of errors -------------------------------


def _status_code(exc: BaseException) -> int | None:
    """Find an HTTP status on the exception or on whatever it wraps."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < 6:
        seen.add(id(current))
        for attr in ("status_code", "code", "http_status"):
            value = getattr(current, attr, None)
            if isinstance(value, int) and 100 <= value <= 599:
                return value
        response = getattr(current, "response", None)
        value = getattr(response, "status_code", None)
        if isinstance(value, int):
            return value
        current = current.__cause__ or current.__context__
    return None


def translate_llm_exception(exc: Exception, provider: str) -> LLMError:
    """Map whatever a LangChain / vendor SDK raised to one of our errors."""
    if isinstance(exc, LLMError):
        return exc

    name = type(exc).__name__
    message = str(exc).lower()
    status = _status_code(exc)

    if isinstance(exc, OutputParserException | ValidationError | json.JSONDecodeError):
        return LLMInvalidOutputError(f"{provider}: reply did not match the summary schema")
    if status == 429 or "ratelimit" in name.lower() or "resourceexhausted" in name.lower():
        return LLMRateLimitError(f"{provider}: rate limit reached")
    if "quota" in message and "exceed" in message:
        return LLMRateLimitError(f"{provider}: quota exceeded")
    if (
        status in (401, 403)
        or "authentication" in name.lower()
        or "permissiondenied" in name.lower()
    ):
        return LLMAuthError(f"{provider}: authentication failed (check LLM_API_KEY)")
    # Groq/OpenAI-style tool-calling hiccup: the model produced a malformed tool call.
    if status == 400 and ("tool_use_failed" in message or "json_validate_failed" in message):
        return LLMInvalidOutputError(f"{provider}: model produced a malformed structured reply")
    if (status is not None and status >= 500) or isinstance(exc, TimeoutError | ConnectionError):
        return LLMTransientError(f"{provider}: temporary server problem (HTTP {status or 'n/a'})")
    lowered = name.lower()
    if any(word in lowered for word in ("timeout", "connection", "unavailable", "deadline")):
        return LLMTransientError(f"{provider}: {name}")
    if status is not None:
        return LLMError(f"{provider}: HTTP {status}")
    # Don't include the exception text: some SDKs echo parts of the prompt.
    return LLMError(f"{provider}: unexpected error ({name})")


class LangChainSummaryProvider(LLMProvider):
    def __init__(self, name: str, model: str, chat_model: BaseChatModel) -> None:
        self.name = name
        self.model = model
        self._chain, self.mode = build_chain(chat_model)
        logger.info("LLM provider %s / %s ready (structured output: %s)", name, model, self.mode)

    async def generate_summary(
        self, request: SummaryRequest, *, correction: str = ""
    ) -> SummaryDraft:
        try:
            result: Any = await self._chain.ainvoke(request.as_variables(correction))
            if isinstance(result, dict):  # some models return a plain dict
                result = SummaryDraft.model_validate(result)
        except Exception as exc:
            error = translate_llm_exception(exc, self.name)
            logger.warning("LLM call failed (%s): %s", type(error).__name__, error)
            raise error from exc
        if not isinstance(result, SummaryDraft):
            # with_structured_output returns None when the model gave no structured reply.
            raise LLMInvalidOutputError(f"{self.name}: model returned no structured summary")
        return result
