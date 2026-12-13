"""Markdown rendering of a Brief. One function, no template engine."""

from __future__ import annotations

from .models import Brief, Confidence
from .pay import format_money

_TAG = {
    Confidence.high: "**High**",
    Confidence.medium: "**Medium**",
    Confidence.low: "**Low**",
}


def _money(value: float | None, brief: Brief) -> str:
    return format_money(value, brief.currency)


def brief_to_markdown(brief: Brief) -> str:
    band = brief.recommendations.salary_band
    if band.low is not None and band.high is not None:
        band_text = f"{_money(band.low, brief)} to {_money(band.high, brief)} a year"
    else:
        band_text = "not recommended (too little disclosed pay)"

    lines: list[str] = []
    lines.append(f"# Talent market brief: {brief.role_title}, {brief.location}")
    lines.append("")
    lines.append(
        f"*Generated {brief.generated_at:%d %b %Y %H:%M} UTC from {brief.postings_analysed} job postings. "
        f"All pay figures in {brief.currency.value}, annualised.*"
    )
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(brief.summary)
    lines.append("")

    lines.append("## Insights")
    lines.append("")
    lines.append("| # | Insight | Confidence | Postings | Consistency |")
    lines.append("|---|---|---|---|---|")
    for index, insight in enumerate(brief.insights, start=1):
        text = insight.text.replace("|", "/")
        lines.append(
            f"| {index} | {text} | {_TAG[insight.confidence]} | {insight.evidence_count} | "
            f"{insight.agreement:.0%} |"
        )
    lines.append("")
    lines.append("Why each tag:")
    lines.append("")
    for index, insight in enumerate(brief.insights, start=1):
        lines.append(f"- {index}. {insight.confidence_reason}.")
    lines.append("")

    lines.append("## Recommendations")
    lines.append("")
    lines.append(f"- **Job title to advertise:** {brief.recommendations.job_title}")
    lines.append(f"- **Salary band:** {band_text}")
    if band.note:
        lines.append(f"  {band.note}")
    lines.append(f"- **Lead the job description with:** {', '.join(brief.recommendations.skills_to_lead)}")
    if brief.recommendations.rationale:
        lines.append(f"- **Why:** {brief.recommendations.rationale}")
    lines.append("")

    lines.append("## Hiring outlook")
    lines.append("")
    lines.append(f"**{brief.hiring_outlook.outlook.value}** - {brief.hiring_outlook.reason}")
    lines.append("")
    lines.append(f"*Rule applied: {brief.hiring_outlook.rule}.*")
    lines.append("")

    notes = brief.run_notes
    lines.append("## Run notes")
    lines.append("")
    lines.append(f"- Source: {notes.source_mode}; extraction: {notes.llm_provider} "
                 f"({notes.llm_model}); batches: {notes.batches}")
    if notes.sources:
        served = notes.sources.get("served") or {}
        skipped = notes.sources.get("skipped") or {}
        if served:
            lines.append("- Postings served by: " + ", ".join(f"{k} ({v})" for k, v in served.items()))
        if skipped:
            lines.append("- Sources skipped: " + "; ".join(f"{k}: {v}" for k, v in skipped.items()))
        if notes.sources.get("cache_hits"):
            lines.append(f"- Cached responses reused: {notes.sources['cache_hits']}")
    if notes.batch_routing:
        lines.append("- Batch routing: " + "; ".join(notes.batch_routing))
    lines.append(
        f"- Postings fetched: {notes.postings_fetched}; after dedupe: {notes.postings_after_dedupe}; "
        f"duplicates removed: {notes.duplicates_removed}; fetch attempts: {notes.fetch_attempts}"
    )
    if notes.questions_asked:
        lines.append("- Questions asked:")
        for qa in notes.questions_asked:
            lines.append(f"  - {qa.question}")
    if notes.answers_given:
        lines.append("- Answers given:")
        for qa in notes.answers_given:
            lines.append(f"  - {qa.question} -> {qa.answer}")
    if notes.broaden_notes:
        lines.append("- Search widened:")
        for note in notes.broaden_notes:
            lines.append(f"  - {note}")
    if notes.assumptions:
        lines.append("- Assumptions:")
        for note in notes.assumptions:
            lines.append(f"  - {note}")
    if notes.api_errors:
        lines.append("- API problems:")
        for note in notes.api_errors:
            lines.append(f"  - {note}")
    if notes.model_retries:
        lines.append("- Model retries:")
        for retry in notes.model_retries:
            lines.append(f"  - {retry.stage}: {retry.provider}:{retry.model} attempt {retry.attempt} - {retry.error}")
    if notes.preferences_used:
        lines.append(f"- Preferences used from memory: {notes.preferences_used}")
    if notes.preferences_saved:
        lines.append(f"- Preferences saved for next run: {notes.preferences_saved}")
    if notes.plan:
        lines.append(
            f"- Search plan: titles {notes.plan.titles}; location {notes.plan.location}; "
            f"last {notes.plan.days_back} days; target {notes.plan.target_postings} postings"
        )
    if notes.duration_seconds is not None:
        lines.append(f"- Wall clock: {notes.duration_seconds:.1f}s")
    lines.append("")
    return "\n".join(lines)
