"""Confidence tagging, insight construction and the hiring outlook verdict.

Two design choices worth defending in the interview:

1. Confidence is a function of two numbers only - how many postings stand behind
   a claim, and how consistent they are - so the same rule applies to every
   insight and a reviewer can recompute any tag by hand.
2. The outlook is a decision table over market structure, not a model opinion.
   The model writes the one-line reason; it does not choose the verdict.
"""

from __future__ import annotations

from .models import (
    Confidence,
    Dimension,
    HiringRequest,
    Insight,
    MarketAnalysis,
    Outlook,
    OutlookDecision,
)
from .pay import format_money

# Thresholds, and why these numbers:
# * 20 postings: at n=20 a 70% share has a 95% interval of roughly +/-20 points,
#   so the direction of the claim is safe even if the exact share is not.
# * 70% consistency: below that, "most postings" is a stretch.
# * 8 postings / 45%: enough to say "several postings suggest", clearly marked
#   as directional. Under 8 postings one posting moves a share by more than 12
#   points, which is why that is Low.
HIGH_MIN_EVIDENCE = 20
HIGH_MIN_AGREEMENT = 0.70
MEDIUM_MIN_EVIDENCE = 8
MEDIUM_MIN_AGREEMENT = 0.45


def tag_confidence(evidence: int, agreement: float) -> tuple[Confidence, str]:
    agreement = max(0.0, min(1.0, agreement))
    if evidence >= HIGH_MIN_EVIDENCE and agreement >= HIGH_MIN_AGREEMENT:
        return (
            Confidence.high,
            f"{evidence} postings, {agreement:.0%} consistency: meets the High threshold "
            f"({HIGH_MIN_EVIDENCE}+ postings and {HIGH_MIN_AGREEMENT:.0%}+ consistency)",
        )
    if evidence >= MEDIUM_MIN_EVIDENCE and agreement >= MEDIUM_MIN_AGREEMENT:
        return (
            Confidence.medium,
            f"{evidence} postings, {agreement:.0%} consistency: meets the Medium threshold "
            f"({MEDIUM_MIN_EVIDENCE}+ postings and {MEDIUM_MIN_AGREEMENT:.0%}+ consistency) but not High",
        )
    return (
        Confidence.low,
        f"{evidence} postings, {agreement:.0%} consistency: below the Medium threshold, directional only",
    )


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def build_insight_specs(analysis: MarketAnalysis, request: HiringRequest) -> list[dict]:
    """One spec per insight: the id, the facts, and a plain fallback sentence."""
    demand, pay, currency = analysis.demand, analysis.pay, analysis.pay.currency
    specs: list[dict] = []

    # 1. Volume
    confidence, reason = tag_confidence(demand.relevant_postings, 1.0)
    specs.append(
        {
            "id": "demand_volume",
            "dimension": Dimension.demand.value,
            "evidence_count": demand.relevant_postings,
            "agreement": 1.0,
            "confidence": confidence.value,
            "confidence_reason": reason,
            "facts": {
                "postings": demand.relevant_postings,
                "employers": demand.distinct_employers,
                "role": request.role_title,
                "location": request.location,
            },
            "fallback_text": (
                f"{demand.relevant_postings} relevant postings for {request.role_title} in "
                f"{request.location}, posted by {demand.distinct_employers} distinct employers."
            ),
        }
    )

    # 2. Recency
    recency = demand.postings_last_14_days / demand.relevant_postings if demand.relevant_postings else 0.0
    confidence, reason = tag_confidence(demand.relevant_postings, recency)
    specs.append(
        {
            "id": "demand_recency",
            "dimension": Dimension.demand.value,
            "evidence_count": demand.relevant_postings,
            "agreement": round(recency, 3),
            "confidence": confidence.value,
            "confidence_reason": reason,
            "facts": {
                "recent_postings": demand.postings_last_14_days,
                "postings": demand.relevant_postings,
                "newest_posting": demand.newest_posting.isoformat() if demand.newest_posting else None,
            },
            "fallback_text": (
                f"{demand.postings_last_14_days} of {demand.relevant_postings} postings "
                f"({_pct(recency)}) were created in the last 14 days, so the market is active."
                if recency >= 0.5
                else f"Only {demand.postings_last_14_days} of {demand.relevant_postings} postings "
                f"({_pct(recency)}) are from the last 14 days; much of the market is stale."
            ),
        }
    )

    # 3. Employer concentration
    top = demand.top_employers[:3]
    top_text = ", ".join(f"{e.employer} ({e.postings})" for e in top) or "none"
    confidence, reason = tag_confidence(demand.relevant_postings, demand.top3_share)
    specs.append(
        {
            "id": "demand_employers",
            "dimension": Dimension.demand.value,
            "evidence_count": demand.relevant_postings,
            "agreement": demand.top3_share,
            "confidence": confidence.value,
            "confidence_reason": reason,
            "facts": {
                "top_employers": [e.model_dump() for e in top],
                "top3_share": demand.top3_share,
                "employers": demand.distinct_employers,
            },
            "fallback_text": (
                f"The three largest hirers ({top_text}) account for {_pct(demand.top3_share)} of postings "
                f"across {demand.distinct_employers} employers."
            ),
        }
    )

    # 4. Pay band
    if pay.band_basis == "predicted":
        confidence, reason = tag_confidence(pay.predicted_only_count, 1.0)
        specs.append(
            {
                "id": "compensation_band",
                "dimension": Dimension.compensation.value,
                "evidence_count": pay.predicted_only_count,
                "agreement": 1.0,
                "confidence": confidence.value,
                "confidence_reason": reason
                + "; the band is the job board's estimate, not employer-stated pay",
                "facts": {
                    "currency": currency.value,
                    "period": pay.period.value,
                    "basis": "job board estimate",
                    "median": pay.predicted_median,
                    "p25": pay.predicted_p25,
                    "p75": pay.predicted_p75,
                    "estimated_postings": pay.predicted_only_count,
                    "disclosed_postings": pay.disclosed_count,
                },
                "fallback_text": (
                    f"Too few employers state pay ({pay.disclosed_count} of {pay.analysed_count}), so the "
                    f"indicative band comes from the job board's own estimates: median "
                    f"{format_money(pay.predicted_median, currency)}, middle 50% "
                    f"{format_money(pay.predicted_p25, currency)} to {format_money(pay.predicted_p75, currency)}."
                ),
            }
        )
    elif pay.median is not None and pay.band_basis == "disclosed":
        confidence, reason = tag_confidence(pay.disclosed_count, pay.disclosure_share)
        specs.append(
            {
                "id": "compensation_band",
                "dimension": Dimension.compensation.value,
                "evidence_count": pay.disclosed_count,
                "agreement": pay.disclosure_share,
                "confidence": confidence.value,
                "confidence_reason": reason,
                "facts": {
                    "currency": currency.value,
                    "period": pay.period.value,
                    "median": pay.median,
                    "p25": pay.p25,
                    "p75": pay.p75,
                    "disclosed_postings": pay.disclosed_count,
                    "postings": pay.analysed_count,
                    "outliers_excluded": pay.outliers_excluded,
                },
                "fallback_text": (
                    f"Median disclosed pay is {format_money(pay.median, currency)} a year, with a middle "
                    f"50% of {format_money(pay.p25, currency)} to {format_money(pay.p75, currency)} "
                    f"(from {pay.disclosed_count} of {pay.analysed_count} postings that state pay)."
                ),
            }
        )
    else:
        confidence, reason = tag_confidence(pay.disclosed_count, 0.0)
        specs.append(
            {
                "id": "compensation_band",
                "dimension": Dimension.compensation.value,
                "evidence_count": pay.disclosed_count,
                "agreement": 0.0,
                "confidence": Confidence.low.value,
                "confidence_reason": reason,
                "facts": {"disclosed_postings": pay.disclosed_count, "postings": pay.analysed_count},
                "fallback_text": (
                    "Too few postings stated pay to quote a band; the brief recommends a band only when "
                    f"at least 4 postings disclose it (found {pay.disclosed_count})."
                ),
            }
        )

    # 5. Pay transparency
    confidence, reason = tag_confidence(pay.analysed_count, pay.disclosure_share)
    specs.append(
        {
            "id": "compensation_disclosure",
            "dimension": Dimension.compensation.value,
            "evidence_count": pay.analysed_count,
            "agreement": pay.disclosure_share,
            "confidence": confidence.value,
            "confidence_reason": reason,
            "facts": {
                "disclosed_postings": pay.disclosed_count,
                "postings": pay.analysed_count,
                "disclosure_share": pay.disclosure_share,
                "predicted_only": pay.predicted_only_count,
            },
            "fallback_text": (
                f"{pay.disclosed_count} of {pay.analysed_count} postings ({_pct(pay.disclosure_share)}) "
                f"state pay; {pay.predicted_only_count} carry only an estimate by the job board."
            ),
        }
    )

    # 6. Top skills
    if analysis.skills:
        top_skill = analysis.skills[0]
        listed = analysis.skills[:5]
        confidence, reason = tag_confidence(top_skill.postings, top_skill.share)
        specs.append(
            {
                "id": "skills_top",
                "dimension": Dimension.skills.value,
                "evidence_count": top_skill.postings,
                "agreement": top_skill.share,
                "confidence": confidence.value,
                "confidence_reason": reason,
                "facts": {
                    "skills": [
                        {"skill": s.skill, "postings": s.postings, "share": s.share} for s in listed
                    ],
                    "postings": analysis.postings_analysed,
                },
                "fallback_text": (
                    "Most requested skills: "
                    + ", ".join(f"{s.skill} ({_pct(s.share)})" for s in listed)
                    + f", counted once per posting across {analysis.postings_analysed} postings."
                ),
            }
        )

        # 7. Differentiators: present, but not universal
        middling = [s for s in analysis.skills if 0.10 <= s.share < 0.45][:5]
        if middling:
            mean_share = sum(s.share for s in middling) / len(middling)
            confidence, reason = tag_confidence(analysis.postings_analysed, mean_share)
            specs.append(
                {
                    "id": "skills_differentiators",
                    "dimension": Dimension.skills.value,
                    "evidence_count": analysis.postings_analysed,
                    "agreement": round(mean_share, 3),
                    "confidence": confidence.value,
                    "confidence_reason": reason,
                    "facts": {
                        "skills": [
                            {"skill": s.skill, "postings": s.postings, "share": s.share} for s in middling
                        ]
                    },
                    "fallback_text": (
                        "Skills that separate candidates without being universal: "
                        + ", ".join(f"{s.skill} ({_pct(s.share)})" for s in middling)
                        + "."
                    ),
                }
            )

    return specs


def decide_outlook(analysis: MarketAnalysis) -> OutlookDecision:
    """Decision table over market structure. First matching rule wins."""
    demand = analysis.demand
    n = demand.relevant_postings
    employers = demand.distinct_employers
    top3 = demand.top3_share

    if n < 8:
        return OutlookDecision(
            outlook=Outlook.hard_to_fill,
            reason=(
                f"Only {n} comparable postings, so either the role is rare in this market or it is hired "
                "outside job boards; either way expect a bespoke search and a long time-to-hire."
            ),
            rule="thin_market (n < 8)",
        )
    if top3 >= 0.60:
        top = ", ".join(f"{e.employer} ({e.postings})" for e in demand.top_employers[:3])
        return OutlookDecision(
            outlook=Outlook.competitive,
            reason=(
                f"{_pct(top3)} of postings come from three employers ({top}), so the same handful of "
                "buyers are competing for the profile; pay and ad quality decide."
            ),
            rule="concentrated_demand (top-3 share >= 60%)",
        )
    if n >= 25 and employers >= 10:
        return OutlookDecision(
            outlook=Outlook.competitive,
            reason=(
                f"{n} postings from {employers} employers means many buyers chasing the same profile, "
                "so a standard advert will not stand out."
            ),
            rule="crowded_market (n >= 25 and employers >= 10)",
        )
    if n >= 12:
        return OutlookDecision(
            outlook=Outlook.favourable,
            reason=(
                f"{n} postings from {employers} employers is enough depth for candidates to find the role, "
                "and no small group of employers dominates it."
            ),
            rule="healthy_supply (n >= 12)",
        )
    return OutlookDecision(
        outlook=Outlook.competitive,
        reason=(
            f"{n} postings from {employers} employers is a thin but real market; expect a competitive "
            "advert to be needed rather than a premium."
        ),
        rule="moderate_market (default)",
    )


def build_insights(analysis: MarketAnalysis, specs: list[dict], narrative_texts: dict[str, str]) -> list[Insight]:
    insights: list[Insight] = []
    for spec in specs:
        text = (narrative_texts.get(spec["id"]) or "").strip() or spec["fallback_text"]
        insights.append(
            Insight(
                id=spec["id"],
                dimension=Dimension(spec["dimension"]),
                text=text,
                confidence=Confidence(spec["confidence"]),
                evidence_count=spec["evidence_count"],
                agreement=spec["agreement"],
                confidence_reason=spec["confidence_reason"],
            )
        )
    return insights
