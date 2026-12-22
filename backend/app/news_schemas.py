"""
Request / response schemas for the /news endpoints (app/routers/news_router.py,
not registered in main.py yet). Kept apart from app/schemas.py (YouTube).

Wording rules: news results describe how article text frames a target;
they are not public opinion. Sentiment confidence is the model's own
score; stance_rule_score is a fixed keyword-rule weight, not a
probability. Missing analysis is null ("not analysed"), never 0.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

SentimentLabel = Literal["Positive", "Neutral", "Negative"]
StanceLabel = Literal["Support", "Oppose", "Neutral", "Uncertain", "No Political Stance"]

MAX_FETCH_RESULTS = 10
MAX_PAGE_SIZE = 50


# -----------------------------------------
# REQUESTS
# -----------------------------------------

class NewsFetchRequest(BaseModel):
    """POST /news/fetch: search GNews for one target and analyse the results."""

    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=1, max_length=100, description="One leader or party, e.g. KCR or Congress.")
    max_results: int = Field(default=MAX_FETCH_RESULTS, ge=1, le=MAX_FETCH_RESULTS)
    language: Literal["en"] = Field(default="en", description="Only English is analysed in this phase.")

    @field_validator("target")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A target is required.")
        return value


class NewsArticlesQuery(BaseModel):
    """GET /news/articles query parameters."""

    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=1, max_length=100)
    published_from: Optional[datetime] = None
    published_to: Optional[datetime] = None
    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=20, ge=1, le=MAX_PAGE_SIZE)

    @field_validator("published_from", "published_to")
    @classmethod
    def _aware(cls, value):
        if value is not None and value.tzinfo is None:
            raise ValueError("Times must include a time zone, e.g. 2026-01-01T00:00:00Z.")
        return value


# -----------------------------------------
# RESPONSES
# -----------------------------------------

class NewsAnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    target: str
    target_mentioned: bool
    sentiment: Optional[SentimentLabel] = Field(description="Null when not analysed.")
    sentiment_confidence: Optional[float] = Field(
        ge=0, le=1, description="Sentiment model score for its label; null when not analysed.")
    stance: Optional[StanceLabel] = Field(description="Null when not analysed.")
    # The database column is news_analyses.stance_confidence (unchanged:
    # migration 0002). The API names it stance_rule_score because it is a
    # fixed keyword-rule weight, NOT a probability. Reading from an ORM row
    # takes stance_confidence; the response always says stance_rule_score.
    stance_rule_score: Optional[float] = Field(
        validation_alias=AliasChoices("stance_rule_score", "stance_confidence"),
        ge=0, le=1, description="Fixed keyword-rule weight. NOT a probability.")
    stance_reason: Optional[str] = None
    sentiment_model: Optional[str] = None
    stance_method: Optional[str] = None
    analyzed_at: datetime


class NewsArticleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    source_name: Optional[str] = None
    source_url: Optional[str] = None
    title: str
    description: Optional[str] = None
    article_url: str
    language: Optional[str] = None
    published_at: Optional[datetime] = None
    fetched_at: datetime
    analysis: Optional[NewsAnalysisOut] = None


class NewsArticlesPage(BaseModel):
    target: str
    page: int
    page_size: int
    total: int = Field(ge=0)
    articles: list[NewsArticleOut]


class NewsFetchResponse(BaseModel):
    target: str
    provider: Literal["gnews"] = "gnews"
    received: int = Field(ge=0, description="Articles returned by the provider.")
    rejected: int = Field(ge=0, description="Provider articles dropped as malformed or unsafe.")
    created: int = Field(ge=0)
    updated: int = Field(ge=0)
    analyzed: int = Field(ge=0)
    not_analyzed: int = Field(ge=0, description="Stored without sentiment/stance (unsupported language).")
    scope: str


class NewsSummaryOut(BaseModel):
    """Counts of ARTICLES (never mixed with comment counts)."""

    target: str
    articles: int = Field(ge=0)
    articles_mentioning_target: int = Field(ge=0)
    analyzed_mentioning_target: int = Field(
        ge=0, description="Base of the sentiment and stance counts.")
    not_analyzed: int = Field(ge=0)
    sentiment: dict[SentimentLabel, int]
    stance: dict[StanceLabel, int]
    scope: str
    definitions: dict[str, str]


class NewsError(BaseModel):
    """Safe error body. Never contains provider URLs or keys."""

    error: Literal["invalid_request", "rate_limited", "cooldown", "provider_unavailable",
                   "provider_auth", "invalid_provider_response", "not_configured",
                   "news_storage_unavailable", "fetch_not_allowed"]
    message: str
    retry_after_seconds: Optional[float] = None
