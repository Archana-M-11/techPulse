"""The LLM provider contract and the errors every provider maps its failures to.

The rest of the app only knows about `LLMProvider`. A provider takes a
`SummaryRequest` and returns a validated `SummaryDraft` (structured output),
or raises one of the errors below. The summarizer decides what to do about each:

    LLMRateLimitError    HTTP 429. Stop this run, try the article again next run.
    LLMAuthError         Bad/missing key. Stop this run; the article is not to blame.
    LLMTransientError    Timeout, network problem, 5xx. Retry with exponential backoff.
    LLMInvalidOutputError  Reply was malformed / failed validation. Retry once, with a nudge.
    LLMError             Anything else (e.g. 400 bad request). Not retried inside one call.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.schemas.summary import SummaryDraft


class LLMError(Exception):
    """The provider failed (network error, bad response, auth problem...)."""


class LLMRateLimitError(LLMError):
    """The provider said 'slow down' (HTTP 429). Retry later, don't keep hammering."""


class LLMAuthError(LLMError):
    """The API key is missing, wrong or not allowed. Retrying cannot help."""


class LLMTransientError(LLMError):
    """A temporary problem (timeout, connection reset, HTTP 5xx). Worth retrying."""


class LLMInvalidOutputError(LLMError):
    """The model replied, but not with a valid structured summary."""


@dataclass(frozen=True)
class SummaryRequest:
    """Everything the prompt needs. `material` is the (untrusted) source text."""

    title: str
    publisher: str
    published: str
    source_type: str
    material: str

    def as_variables(self, correction: str = "") -> dict[str, str]:
        return {
            "title": self.title,
            "publisher": self.publisher,
            "published": self.published,
            "source_type": self.source_type,
            "material": self.material,
            "correction": correction,
        }


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    async def generate_summary(
        self, request: SummaryRequest, *, correction: str = ""
    ) -> SummaryDraft:
        """Return a structured summary, or raise one of the LLM*Error classes above."""
