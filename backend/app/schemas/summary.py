"""The structured summary the LLM must produce."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# How much source material the summary was based on. We set this ourselves
# (the LLM does not get to claim it), so the UI can be honest about it.
SummaryBasis = Literal["article_text", "description"]


class SummaryDraft(BaseModel):
    """A point-wise summary of one technology news article, using ONLY the supplied source.

    This is the shape we ask the LLM to return (LangChain structured output). The
    field descriptions are sent to the model, so they double as instructions. It is
    deliberately lenient: harmless deviations (a 6th bullet, a slightly long
    sentence) are tidied in code, then the strict `Summary` below validates the result.
    """

    what_happened: str = Field(
        description="1-2 sentences: the main event. 'Not stated in the source.' if unknown."
    )
    what_is_new: str = Field(
        description="1 sentence: what is new or different. 'Not stated in the source.' if unknown."
    )
    key_points: list[str] = Field(
        description="3 to 5 short, distinct bullet points as plain strings (fewer if thin)."
    )
    why_it_matters: str = Field(
        description="1-2 sentences grounded in the source. 'Not stated in the source.' if unknown."
    )
    who_should_care: str = Field(
        description="1 sentence naming the people or industries affected, grounded in the source."
    )


class Summary(BaseModel):
    what_happened: str = Field(min_length=1, max_length=600)
    what_is_new: str = Field(min_length=1, max_length=600)
    key_points: list[str] = Field(min_length=1, max_length=5)
    why_it_matters: str = Field(min_length=1, max_length=600)
    who_should_care: str = Field(min_length=1, max_length=400)
    based_on: SummaryBasis = "description"

    @field_validator("key_points")
    @classmethod
    def _clean_points(cls, points: list[str]) -> list[str]:
        cleaned = [p.strip() for p in points if isinstance(p, str) and p.strip()]
        if not cleaned:
            raise ValueError("key_points must contain at least one non-empty point")
        return cleaned
