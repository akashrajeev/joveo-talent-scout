"""Turn postings plus extracted signals into the numbers the brief quotes.

Every figure in the brief is computed here, in plain Python, from the postings
that were actually collected. The model's contribution is limited to extraction
(which skills a posting mentions, what it pays, how senior it is); it never does
arithmetic, so no number in the brief can be a hallucination.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import Iterable

from .models import (
    BatchSignals,
    Currency,
    DemandStats,
    EmployerCount,
    MarketAnalysis,
    PayPeriod,
    PayStats,
    Posting,
    PostingSignal,
    SkillStat,
)
from .pay import PERIODS_PER_YEAR, is_plausible_annual, parse_pay_text, posting_annual_range, quantile
from .skills import canonicalise, variants_for


def _median_age_days(postings: list[Posting], today: date) -> float | None:
    ages = [(today - p.created_at).days for p in postings if p.created_at]
    if not ages:
        return None
    ages.sort()
    return float(quantile([float(a) for a in ages], 0.5) or 0.0)


def demand_stats(postings: list[Posting], today: date | None = None) -> DemandStats:
    today = today or date.today()
    employer_counts = Counter(p.company for p in postings if p.company)
    top = [EmployerCount(employer=name, postings=count) for name, count in employer_counts.most_common(5)]
    total = len(postings)
    top3 = sum(count for _, count in employer_counts.most_common(3))
    recent_cutoff = today - timedelta(days=14)
    recent = sum(1 for p in postings if p.created_at and p.created_at >= recent_cutoff)
    dates = [p.created_at for p in postings if p.created_at]
    return DemandStats(
        relevant_postings=total,
        distinct_employers=len(employer_counts),
        top_employers=top,
        top3_share=round(top3 / total, 3) if total else 0.0,
        postings_last_14_days=recent,
        newest_posting=max(dates) if dates else None,
        oldest_posting=min(dates) if dates else None,
        median_age_days=_median_age_days(postings, today),
    )


def _predicted_range(posting: Posting, currency: Currency) -> tuple[float, float] | None:
    """The job board's own estimate, used only when too few employers state pay."""
    if not posting.salary_is_predicted or posting.salary_min is None or posting.salary_max is None:
        return None
    period = posting.salary_period or PayPeriod.year
    from .pay import PayMention  # local import keeps the module graph simple

    mention = PayMention(
        low=posting.salary_min,
        high=posting.salary_max,
        period=period,
        currency=posting.salary_currency or currency,
    )
    return mention.annual_range(currency)


def pay_stats(postings: list[Posting], currency: Currency, analysed: int) -> PayStats:
    values: list[float] = []
    predicted_values: list[float] = []
    disclosed = 0
    predicted_only = 0
    implausible = 0
    outliers = 0
    period_mix: Counter[str] = Counter()

    for posting in postings:
        annual = posting_annual_range(posting, currency)
        if annual is None:
            estimate = _predicted_range(posting, currency)
            if estimate is not None:
                midpoint = (estimate[0] + estimate[1]) / 2
                if is_plausible_annual(midpoint, currency):
                    predicted_only += 1
                    predicted_values.append(midpoint)
            continue
        midpoint = (annual[0] + annual[1]) / 2
        if not is_plausible_annual(midpoint, currency):
            implausible += 1
            continue
        # posting_annual_range only returns a figure the employer or the advert
        # itself stated (job-board estimates are filtered out), so it counts as
        # disclosed pay.
        disclosed += 1
        values.append(midpoint)

        period = posting.salary_period
        if period is None and posting.salary_text:
            mention = parse_pay_text(posting.salary_text, posting.salary_currency or currency)
            period = mention.period if mention else None
        period_mix[(period or PayPeriod.year).value] += 1

    values.sort()
    median = quantile(values, 0.5)
    outliers += implausible
    if median and len(values) >= 4:
        kept = [v for v in values if median / 3 <= v <= median * 3]
        outliers += len(values) - len(kept)
        values = kept

    predicted_values.sort()
    basis = "none"
    if len(values) >= 4:
        basis = "disclosed"
    elif len(predicted_values) >= 4:
        basis = "predicted"

    return PayStats(
        currency=currency,
        period=PayPeriod.year,
        band_basis=basis,
        predicted_median=round(quantile(predicted_values, 0.5), 2) if predicted_values else None,
        predicted_p25=round(quantile(predicted_values, 0.25), 2) if predicted_values else None,
        predicted_p75=round(quantile(predicted_values, 0.75), 2) if predicted_values else None,
        median=round(quantile(values, 0.5), 2) if values else None,
        p25=round(quantile(values, 0.25), 2) if values else None,
        p75=round(quantile(values, 0.75), 2) if values else None,
        disclosed_count=disclosed,
        analysed_count=analysed,
        disclosure_share=round(disclosed / analysed, 3) if analysed else 0.0,
        predicted_only_count=predicted_only,
        outliers_excluded=outliers,
        period_mix=dict(period_mix),
    )


def merge_signals(batch_results: Iterable[BatchSignals]) -> dict[str, PostingSignal]:
    merged: dict[str, PostingSignal] = {}
    for batch in batch_results:
        for signal in batch.postings:
            merged[signal.posting_id] = signal
    return merged


def skill_stats(signals: dict[str, PostingSignal], analysed: int) -> list[SkillStat]:
    counts: Counter[str] = Counter()
    seen_variants: dict[str, set[str]] = {}
    for signal in signals.values():
        # A posting counts once per skill, however many spellings it used.
        canonical: set[str] = set()
        for raw in signal.skills:
            name = canonicalise(raw)
            if not name:
                continue
            canonical.add(name)
            if name != raw.strip():
                seen_variants.setdefault(name, set()).add(raw.strip())
        counts.update(canonical)

    stats = [
        SkillStat(
            skill=name,
            postings=count,
            share=round(count / analysed, 3) if analysed else 0.0,
            variants=sorted(set(variants_for(name)) | seen_variants.get(name, set()))[:6],
        )
        for name, count in counts.items()
    ]
    stats.sort(key=lambda s: (-s.postings, s.skill))
    return stats


def analyse(
    postings: list[Posting],
    batch_results: list[BatchSignals],
    currency: Currency,
    *,
    extraction: str,
    today: date | None = None,
) -> MarketAnalysis:
    signals = merge_signals(batch_results)
    analysed = len(postings)
    seniority_mix = Counter((s.seniority or "unspecified") for s in signals.values())
    return MarketAnalysis(
        postings_analysed=analysed,
        demand=demand_stats(postings, today),
        pay=pay_stats(postings, currency, analysed),
        skills=skill_stats(signals, analysed),
        seniority_mix=dict(seniority_mix),
        skill_extraction=extraction,  # type: ignore[arg-type]
        batches=len(batch_results),
    )
