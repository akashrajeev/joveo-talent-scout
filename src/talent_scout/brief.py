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
    low, high = (pay.p25, pay.p75) if pay.band_basis == "disclosed" else (pay.predicted_p25, pay.predicted_p75)
    has_band = low is not None and high is not None
    band_note = narrative.salary_band_note
    if pay.band_basis == "predicted":
        band_note = (
            "Band built from the job board's own salary estimates: too few employers stated pay for a "
            "disclosed band, so treat it as indicative. " + (band_note or "")
        ).strip()
    elif pay.band_basis == "none":
        band_note = "No band recommended: neither employers nor the job board supplied enough pay data."
    band = SalaryBand(
        currency=pay.currency,
        period=pay.period,
        low=low if has_band else None,
        high=high if has_band else None,
        display=(
            f"{format_money(low, pay.currency)} to {format_money(high, pay.currency)} a year"
            if has_band
            else "not recommended"
        ),
        note=band_note,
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
