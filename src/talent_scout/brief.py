"""Assemble the brief, and render it as Markdown.

The Brief is a Pydantic model from top to bottom: the JSON is
``brief.model_dump_json()`` and the Markdown is a pure function of the same
object. Nothing is parsed back out of prose.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .insights import build_insight_specs, build_insights, decide_outlook
from .pay import format_money
from .models import (
    Brief,
    BriefNarrative,
    HiringRequest,
    MarketAnalysis,
    OutlookDecision,
    Recommendations,
    RunNotes,
    SalaryBand,
)


def compose_brief(
    analysis: MarketAnalysis,
    request: HiringRequest,
    narrative: BriefNarrative,
    notes: RunNotes,
    *,
    specs: list[dict] | None = None,
    outlook: OutlookDecision | None = None,
) -> Brief:
    specs = specs if specs is not None else build_insight_specs(analysis, request)
    outlook = outlook if outlook is not None else decide_outlook(analysis)
    insights = build_insights(analysis, specs, narrative.insight_texts)

    pay = analysis.pay
    has_band = pay.p25 is not None and pay.p75 is not None
    band = SalaryBand(
        currency=pay.currency,
        period=pay.period,
        low=pay.p25 if has_band else None,
        high=pay.p75 if has_band else None,
        display=(
            f"{format_money(pay.p25, pay.currency)} to {format_money(pay.p75, pay.currency)} a year"
            if has_band
            else "not recommended"
        ),
        note=narrative.salary_band_note,
    )

    skills = narrative.skills_to_lead or [s.skill for s in analysis.skills[:5]]
    recommendations = Recommendations(
        job_title=narrative.title_recommendation or request.role_title,
        salary_band=band,
        skills_to_lead=skills[:6],
        rationale=narrative.rationale,
    )

    if narrative.outlook_reason:
        outlook.reason = narrative.outlook_reason

    return Brief(
        role_title=request.role_title,
        location=request.location,
        generated_at=datetime.now(timezone.utc),
        currency=pay.currency,
        postings_analysed=analysis.postings_analysed,
        summary=narrative.summary,
        insights=insights,
        recommendations=recommendations,
        hiring_outlook=outlook,
        run_notes=notes,
    )
