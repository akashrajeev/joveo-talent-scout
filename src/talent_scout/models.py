"""Every data shape the agent passes around, plus the graph state.

Two kinds of model live here:

* Pydantic models - everything that crosses a boundary: the LLM's structured
  output, the tool result, the brief written to disk. Pydantic gives us
  validation for free, which is most of the "never return garbage" requirement.
* One ``TypedDict`` - the LangGraph state. LangGraph merges node return values
  into it, so it has to be a plain dict shape with explicit reducers.
"""

from __future__ import annotations

import operator
from datetime import date, datetime
from enum import Enum
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class Currency(str, Enum):
    INR = "INR"
    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    AED = "AED"
    SGD = "SGD"


class WorkMode(str, Enum):
    onsite = "onsite"
    hybrid = "hybrid"
    remote = "remote"
    any = "any"


class PayPeriod(str, Enum):
    year = "year"
    month = "month"
    day = "day"
    hour = "hour"


class Confidence(str, Enum):
    high = "High"
    medium = "Medium"
    low = "Low"


class Outlook(str, Enum):
    favourable = "Favourable"
    competitive = "Competitive"
    hard_to_fill = "Hard to fill"


class Dimension(str, Enum):
    demand = "demand"
    compensation = "compensation"
    skills = "skills"


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------


class HiringRequest(BaseModel):
    """What the user asked for, after intake. Every later node reads this."""

    role_title: str = Field(description="Canonical job title, e.g. 'Data Analyst'")
    location: str = Field(description="Where the role sits, e.g. 'Bangalore, Karnataka, India'")
    seniority: str | None = Field(default=None, description="junior / mid / senior / lead, if stated")
    work_mode: WorkMode = WorkMode.any
    currency: Currency | None = None
    country_code: str | None = Field(default=None, description="ISO-3166 alpha-2 for the jobs API")
    details: str | None = Field(default=None, description="Any other constraint the user gave")
    is_clear: bool = Field(
        default=True,
        description="False when the role or the location could mean more than one thing",
    )
    ambiguity_notes: list[str] = Field(default_factory=list)


class ClarifyingQuestion(BaseModel):
    id: str
    question: str
    why_it_matters: str
    options: list[str] = Field(default_factory=list)
    default_if_unanswered: str = ""


class IntakeResult(BaseModel):
    """One structured call does both jobs: parse the request, decide if it needs asking."""

    request: HiringRequest
    questions: list[ClarifyingQuestion] = Field(
        default_factory=list, description="0-3 questions. Empty when the request is already clear."
    )

    @field_validator("questions")
    @classmethod
    def at_most_three(cls, v: list[ClarifyingQuestion]) -> list[ClarifyingQuestion]:
        return v[:3]


class QA(BaseModel):
    id: str = ""
    question: str
    answer: str


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


class SearchPlan(BaseModel):
    titles: list[str] = Field(description="Title variants to search for")
    location: str
    country_code: str = "in"
    days_back: int = 30
    target_postings: int = 50
    rationale: str = ""
    broaden_level: int = Field(default=0, description="0 = original plan, 1-2 = widened by the retry loop")


# ---------------------------------------------------------------------------
# Postings
# ---------------------------------------------------------------------------


class Posting(BaseModel):
    """One normalised job posting, whatever API it came from."""

    id: str
    source: str = "adzuna"
    title: str
    company: str
    location: str
    description: str = ""
    url: str | None = None
    created_at: date | None = None
    contract_time: str | None = None

    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: Currency | None = None
    salary_period: PayPeriod | None = None
    salary_is_predicted: bool = Field(
        default=False,
        description="True when the API estimated pay instead of the employer disclosing it",
    )
    salary_text: str | None = Field(default=None, description="Pay as written in the description, if any")

    def dedupe_key(self) -> tuple[str, str, str]:
        """Same role, same employer, same place = same posting.

        Job boards syndicate the same advert under different ids, so the API id
        alone is not enough.
        """
        def norm(value: str) -> str:
            return " ".join(value.lower().replace("(", " ").replace(")", " ").split())

        return (norm(self.title), norm(self.company), norm(self.location))


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


class PostingSignal(BaseModel):
    """What one posting says, as extracted by the model (or the offline rules)."""

    posting_id: str
    skills: list[str] = Field(default_factory=list)
    seniority: str | None = None
    stated_pay: str | None = Field(default=None, description="Pay as written, e.g. 'Rs 60,000 per month'")


class BatchSignals(BaseModel):
    """Structured output of one analysis batch."""

    batch_index: int = 0
    model: str = Field(default="", description="Which model extracted this batch")
    postings: list[PostingSignal] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class EmployerCount(BaseModel):
    employer: str
    postings: int


class DemandStats(BaseModel):
    relevant_postings: int
    distinct_employers: int
    top_employers: list[EmployerCount] = Field(default_factory=list)
    top3_share: float = 0.0
    postings_last_14_days: int = 0
    newest_posting: date | None = None
    oldest_posting: date | None = None
    median_age_days: float | None = None


class PayStats(BaseModel):
    currency: Currency
    period: PayPeriod = PayPeriod.year
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    disclosed_count: int = 0
    analysed_count: int = 0
    disclosure_share: float = 0.0
    predicted_only_count: int = 0
    outliers_excluded: int = 0
    period_mix: dict[str, int] = Field(default_factory=dict)
    # When too few employers state pay, the job board's own estimates are used for
    # the band instead, and the brief says which basis it used.
    band_basis: str = Field(default="none", description="disclosed | predicted | none")
    predicted_median: float | None = None
    predicted_p25: float | None = None
    predicted_p75: float | None = None


class SkillStat(BaseModel):
    skill: str
    postings: int
    share: float
    variants: list[str] = Field(default_factory=list)


class MarketAnalysis(BaseModel):
    """All the numbers the brief is built from. Pure computation, no prose."""

    postings_analysed: int
    demand: DemandStats
    pay: PayStats
    skills: list[SkillStat]
    seniority_mix: dict[str, int] = Field(default_factory=dict)
    skill_extraction: Literal["model", "offline-rules", "mixed"] = "offline-rules"
    batches: int = 0


# ---------------------------------------------------------------------------
# Brief
# ---------------------------------------------------------------------------


class Insight(BaseModel):
    id: str
    dimension: Dimension
    text: str
    confidence: Confidence
    evidence_count: int = Field(description="Postings behind this insight")
    agreement: float = Field(description="Share of analysed postings supporting it, 0-1")
    confidence_reason: str


class SalaryBand(BaseModel):
    currency: Currency
    period: PayPeriod = PayPeriod.year
    low: float | None = None
    high: float | None = None
    display: str = ""
    note: str = ""


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand
    skills_to_lead: list[str] = Field(default_factory=list)
    rationale: str = ""


class OutlookDecision(BaseModel):
    outlook: Outlook
    reason: str
    rule: str = Field(description="Which rule fired, so the call can be checked")


class ModelRetry(BaseModel):
    stage: str
    provider: str
    model: str
    attempt: int
    error: str


class RunNotes(BaseModel):
    """The audit trail. If a number in the brief is questioned, the answer is here."""

    source_mode: str = ""
    sources: dict[str, Any] = Field(default_factory=dict)
    llm_provider: str = ""
    llm_model: str = ""
    questions_asked: list[QA] = Field(default_factory=list)
    answers_given: list[QA] = Field(default_factory=list)
    postings_fetched: int = 0
    postings_after_dedupe: int = 0
    duplicates_removed: int = 0
    batches: int = 0
    batch_routing: list[str] = Field(default_factory=list)
    fetch_attempts: int = 0
    broaden_notes: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    api_errors: list[str] = Field(default_factory=list)
    model_retries: list[ModelRetry] = Field(default_factory=list)
    preferences_used: dict[str, Any] = Field(default_factory=dict)
    preferences_saved: dict[str, Any] = Field(default_factory=dict)
    plan: SearchPlan | None = None
    duration_seconds: float | None = None


class Brief(BaseModel):
    """The deliverable: JSON and Markdown are both rendered from this object."""

    role_title: str
    location: str
    generated_at: datetime
    currency: Currency
    postings_analysed: int
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: OutlookDecision
    run_notes: RunNotes


class BriefNarrative(BaseModel):
    """The only prose the model writes. Every number stays in code."""

    summary: str = Field(description="2-3 sentences on the market for this role and location")
    insight_texts: dict[str, str] = Field(
        default_factory=dict, description="insight id -> one sentence, using only the numbers given"
    )
    title_recommendation: str = ""
    salary_band_note: str = ""
    skills_to_lead: list[str] = Field(default_factory=list)
    rationale: str = ""
    outlook_reason: str = ""


# ---------------------------------------------------------------------------
# Graph state
# ---------------------------------------------------------------------------


class ScoutState(TypedDict, total=False):
    """The graph state, field by field.

    Input:            request_text, user_id, review_plan
    Intake:           request, questions_asked, answers_given
    Planning:         plan, plan_approved, plan_feedback, plan_revisions
    Fetching:         postings, fetch_attempts, fetch_errors, broaden_notes, duplicates_removed
    Analysis:         batch_results (reduced), analysis
    Output:           brief, assumptions, model_retries, preferences
    Always:           messages, status
    """

    request_text: str
    user_id: str
    review_plan: bool
    started_at: str

    request: HiringRequest
    questions: list[ClarifyingQuestion]
    questions_asked: list[QA]
    answers_given: list[QA]

    plan: SearchPlan
    plan_approved: bool
    plan_feedback: str
    plan_revisions: int

    postings: list[Posting]
    source_report: dict[str, Any]
    fetch_attempts: int
    fetch_errors: list[str]
    broaden_notes: list[str]
    duplicates_removed: int

    # Reducers: parallel analysis batches append here instead of overwriting.
    batch_results: Annotated[list[BatchSignals], operator.add]
    analysis: MarketAnalysis

    brief: Brief
    assumptions: Annotated[list[str], operator.add]
    model_retries: Annotated[list[ModelRetry], operator.add]
    preferences: dict[str, Any]

    messages: Annotated[list[AnyMessage], add_messages]
    status: str
