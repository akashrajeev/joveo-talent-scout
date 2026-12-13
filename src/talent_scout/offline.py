"""Deterministic stand-in for the model.

Why this exists: the graph, the routing, the batched analysis, the brief schema
and the two sample runs must all be reviewable without an API key and without
spending the reviewer's credits. Every model-shaped decision in this file has a
rule-based equivalent: parse the request, spot ambiguity, plan the search,
extract skills, write the prose. The rules are deliberately simple and legible,
and the brief says which mode produced it, so nobody mistakes this for model
output.

The extraction is not a claim about quality. It is a way to exercise the real
code path end to end, and a fallback when a provider is down.
"""

from __future__ import annotations

import re
from datetime import date

from .models import (
    BriefNarrative,
    ClarifyingQuestion,
    Confidence,
    Currency,
    HiringRequest,
    IntakeResult,
    MarketAnalysis,
    OutlookDecision,
    PayPeriod,
    Posting,
    PostingSignal,
    QA,
    SearchPlan,
    WorkMode,
)
from .pay import format_money, parse_pay_text
from .skills import extract_skills

SENIORITY_WORDS = {
    "junior": "junior", "jr": "junior", "trainee": "junior", "intern": "junior", "graduate": "junior",
    "senior": "senior", "sr": "senior", "lead": "lead", "principal": "lead", "staff": "lead",
    "head": "lead", "chief": "lead", "mid": "mid", "ii": "mid",
}

GENERIC_ROLE_OPTIONS = {
    "engineer": ["Software engineer", "Mechanical engineer", "Civil engineer", "Electrical engineer"],
    "developer": ["Frontend developer", "Backend developer", "Full stack developer"],
    "analyst": ["Data analyst", "Business analyst", "Financial analyst"],
    "manager": ["Engineering manager", "Product manager", "Operations manager"],
    "consultant": ["Technology consultant", "Management consultant", "Data consultant"],
    "designer": ["Product designer", "UX designer", "Graphic designer"],
    "scientist": ["Data scientist", "Research scientist", "Applied scientist"],
    "architect": ["Software architect", "Data architect", "Solutions architect"],
    "specialist": ["Support specialist", "Marketing specialist", "Data specialist"],
    "administrator": ["Systems administrator", "Database administrator"],
}

DISCIPLINES = {
    "software", "data", "mechanical", "civil", "electrical", "electronics", "chemical", "product",
    "ux", "ui", "graphic", "financial", "finance", "business", "backend", "frontend", "full",
    "machine", "ml", "ai", "cloud", "devops", "security", "network", "qa", "test", "marketing",
    "sales", "hr", "people", "operations", "research", "systems", "platform", "mobile", "ios",
    "android", "embedded", "hardware", "site", "quality", "support", "growth", "content",
    "analytics", "bi", "insights", "database", "solutions", "safety", "process", "design",
}

BROAD_PLACES: dict[str, list[str]] = {
    "texas": ["Austin", "Dallas", "Houston", "San Antonio", "Whole state"],
    "california": ["San Francisco Bay Area", "Los Angeles", "San Diego", "Whole state"],
    "new york": ["New York City", "Buffalo", "Whole state"],
    "florida": ["Miami", "Orlando", "Tampa", "Whole state"],
    "washington": ["Seattle", "Spokane", "Whole state"],
    "india": ["Bangalore", "Mumbai", "Pune", "Hyderabad", "Delhi NCR", "Whole country"],
    "usa": ["New York", "San Francisco", "Austin", "Remote (US)", "Whole country"],
    "united states": ["New York", "San Francisco", "Austin", "Remote (US)", "Whole country"],
    "uk": ["London", "Manchester", "Edinburgh", "Whole country"],
    "united kingdom": ["London", "Manchester", "Edinburgh", "Whole country"],
    "karnataka": ["Bangalore", "Mysore", "Whole state"],
    "maharashtra": ["Mumbai", "Pune", "Nagpur", "Whole state"],
    "kerala": ["Kochi", "Trivandrum", "Kozhikode", "Whole state"],
    "telangana": ["Hyderabad", "Warangal", "Whole state"],
    "tamil nadu": ["Chennai", "Coimbatore", "Whole state"],
    "germany": ["Berlin", "Munich", "Whole country"],
    "uae": ["Dubai", "Abu Dhabi", "Whole country"],
}

CITY_EXPANSION: dict[str, str] = {
    "austin": "Austin, Texas, United States",
    "dallas": "Dallas, Texas, United States",
    "houston": "Houston, Texas, United States",
    "san antonio": "San Antonio, Texas, United States",
    "new york": "New York, New York, United States",
    "new york city": "New York, New York, United States",
    "san francisco": "San Francisco, California, United States",
    "san francisco bay area": "San Francisco Bay Area, California, United States",
    "los angeles": "Los Angeles, California, United States",
    "seattle": "Seattle, Washington, United States",
    "boston": "Boston, Massachusetts, United States",
    "chicago": "Chicago, Illinois, United States",
    "bangalore": "Bangalore, Karnataka, India",
    "bengaluru": "Bangalore, Karnataka, India",
    "mumbai": "Mumbai, Maharashtra, India",
    "pune": "Pune, Maharashtra, India",
    "hyderabad": "Hyderabad, Telangana, India",
    "chennai": "Chennai, Tamil Nadu, India",
    "delhi": "Delhi, India",
    "delhi ncr": "Delhi NCR, India",
    "kochi": "Kochi, Kerala, India",
    "london": "London, United Kingdom",
    "manchester": "Manchester, United Kingdom",
    "berlin": "Berlin, Germany",
    "munich": "Munich, Germany",
    "dubai": "Dubai, United Arab Emirates",
    "singapore": "Singapore",
}

COUNTRY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "in": ("india", "bangalore", "bengaluru", "mumbai", "pune", "delhi", "hyderabad", "chennai",
           "karnataka", "kerala", "telangana", "maharashtra", "tamil nadu", "noida", "gurgaon",
           "kochi", "kannur", "kolkata", "ahmedabad"),
    "us": ("usa", "united states", "texas", "austin", "dallas", "houston", "california",
           "new york", "seattle", "san francisco", "boston", "chicago", "washington", "florida"),
    "gb": ("uk", "united kingdom", "london", "manchester", "edinburgh"),
    "de": ("germany", "berlin", "munich"),
    "ae": ("uae", "dubai", "abu dhabi"),
    "sg": ("singapore",),
}

COUNTRY_CURRENCY = {"in": Currency.INR, "us": Currency.USD, "gb": Currency.GBP, "de": Currency.EUR,
                    "ae": Currency.AED, "sg": Currency.SGD}

ADJACENT_TITLES: dict[str, list[str]] = {
    "data analyst": ["Business Analyst", "BI Analyst", "Analytics Associate", "Insights Analyst"],
    "software engineer": ["Backend Engineer", "Full Stack Engineer", "Platform Engineer", "Software Developer"],
    "backend engineer": ["Software Engineer", "Full Stack Engineer", "Platform Engineer"],
    "business analyst": ["Data Analyst", "BI Analyst", "Systems Analyst"],
    "data scientist": ["Machine Learning Engineer", "Applied Scientist", "Data Analyst"],
    "product manager": ["Technical Product Manager", "Product Owner", "Program Manager"],
    "devops engineer": ["Site Reliability Engineer", "Platform Engineer", "Cloud Engineer"],
}

VAGUE_ANSWERS = {"", "not sure", "unsure", "idk", "dont know", "don't know", "whatever", "any",
                 "anywhere", "you decide", "your call", "doesn't matter", "doesnt matter", "skip",
                 "n/a", "na", "no idea", "either"}


def _title_case(text: str) -> str:
    keep_upper = {"bi", "qa", "ux", "ui", "ml", "ai", "ios", "sql", "it", "hr"}
    words = []
    for word in text.split():
        words.append(word.upper() if word.lower() in keep_upper else word.capitalize())
    return " ".join(words)


def _country_for(location: str) -> str:
    lowered = location.lower()
    for code, keywords in COUNTRY_KEYWORDS.items():
        if any(word in lowered for word in keywords):
            return code
    return "us"


def split_request(text: str) -> tuple[str, str]:
    """Split "Data Analyst, Bangalore" / "Data Analyst in Bangalore" into role and place."""
    cleaned = text.strip().strip(".")
    for separator in (",", " in ", " - ", " at "):
        if separator in cleaned:
            role, location = cleaned.split(separator, 1)
            return role.strip(), location.strip()
    return cleaned, ""


def parse_request(text: str, preferences: dict | None = None) -> IntakeResult:
    preferences = preferences or {}
    role_raw, location = split_request(text)

    seniority = None
    role_words = []
    for word in role_raw.split():
        key = word.lower().strip(".,")
        if key in SENIORITY_WORDS and seniority is None:
            seniority = SENIORITY_WORDS[key]
            continue
        role_words.append(word)
    role = _title_case(" ".join(role_words)) or _title_case(role_raw)

    if not location:
        stored = preferences.get("default_location")
        if stored:
            location = stored
            assumed_location = True
        else:
            assumed_location = False
    else:
        assumed_location = False

    questions: list[ClarifyingQuestion] = []
    ambiguity_notes: list[str] = []

    role_lower = role.lower()
    role_parts = [w for w in re.split(r"[\s/-]+", role_lower) if w]
    generic = bool(role_parts) and role_parts[-1] in GENERIC_ROLE_OPTIONS
    qualified = any(part in DISCIPLINES for part in role_parts[:-1]) or len(role_parts) > 2
    if generic and not qualified:
        options = GENERIC_ROLE_OPTIONS[role_parts[-1]]
        questions.append(
            ClarifyingQuestion(
                id="role_discipline",
                question=f"Which kind of {role_parts[-1]} do you mean?",
                why_it_matters="The title changes which postings are relevant and what the pay band looks like.",
                options=options,
                default_if_unanswered=options[0],
            )
        )
        ambiguity_notes.append(f"'{role}' names a discipline-agnostic role")

    place_key = location.lower().strip()
    if not location:
        questions.append(
            ClarifyingQuestion(
                id="location",
                question="Which location should I search?",
                why_it_matters="Posting volume and pay differ sharply by market, so the search needs a place.",
                options=[],
                default_if_unanswered="",
            )
        )
        ambiguity_notes.append("no location given")
    elif place_key in BROAD_PLACES:
        options = BROAD_PLACES[place_key]
        questions.append(
            ClarifyingQuestion(
                id="location_scope",
                question=f"{_title_case(location)} could mean the whole area or one city. Which should I search?",
                why_it_matters="A state-wide search mixes metros with very different pay and competition.",
                options=options,
                default_if_unanswered=options[-1],
            )
        )
        ambiguity_notes.append(f"'{location}' is a region, not a city")

    country = _country_for(location) if location else "us"
    # A currency the location implies beats a remembered one; memory only fills a gap.
    remembered = preferences.get("currency")
    currency = COUNTRY_CURRENCY.get(country) or (Currency(remembered) if remembered else None)
    request = HiringRequest(
        role_title=role,
        location=location,
        seniority=seniority,
        work_mode=WorkMode.any,
        currency=currency,
        country_code=country,
        details=None,
        is_clear=not questions,
        ambiguity_notes=ambiguity_notes,
    )
    if assumed_location:
        request.ambiguity_notes.append(f"used remembered location '{location}'")
    return IntakeResult(request=request, questions=questions)


def _clean_answer(answer: str) -> str:
    return (answer or "").strip().strip(".")


def _is_vague(answer: str) -> bool:
    return _clean_answer(answer).lower() in VAGUE_ANSWERS or len(_clean_answer(answer)) < 2


def apply_answers(request: HiringRequest, answers: list[QA], questions: list[ClarifyingQuestion]) -> HiringRequest:
    """Merge the user's answers into the request, defaulting anything vague."""
    by_id = {q.id: q for q in questions}
    updated = request.model_copy(deep=True)
    assumptions: list[str] = []

    for qa in answers:
        question = by_id.get(getattr(qa, "id", "") or "")
        raw = _clean_answer(qa.answer)
        if question is None:
            # Match by question text when ids were not echoed back.
            question = next((q for q in questions if q.question == qa.question), None)
        qid = question.id if question else ""
        vague = _is_vague(raw)

        if qid == "role_discipline":
            choice = question.default_if_unanswered if vague else raw
            chosen = _match_option(choice, question.options) or choice
            updated.role_title = _title_case(chosen)
            if vague:
                assumptions.append(
                    f"role answer was vague ('{raw or 'blank'}'); assumed {updated.role_title}"
                )
        elif qid in {"location", "location_scope"}:
            if vague:
                choice = question.default_if_unanswered if question else ""
                if not choice:
                    choice = "India" if updated.country_code == "in" else "United States"
            else:
                choice = raw
            updated.location = _resolve_location(choice, updated.location)
            updated.country_code = _country_for(updated.location)
            updated.currency = updated.currency or COUNTRY_CURRENCY.get(updated.country_code)
            if vague:
                assumptions.append(
                    f"location answer was vague ('{raw or 'blank'}'); searched {updated.location}"
                )
        else:
            if raw and not vague:
                updated.details = f"{updated.details}; {qa.question} -> {raw}" if updated.details else f"{qa.question} -> {raw}"

    updated.is_clear = True
    updated.ambiguity_notes = list(updated.ambiguity_notes) + assumptions
    return updated


def _match_option(answer: str, options: list[str]) -> str | None:
    lowered = answer.lower()
    for option in options:
        if option.lower() == lowered:
            return option
    for option in options:
        if lowered in option.lower() or option.lower() in lowered:
            return option
    return None


def _resolve_location(answer: str, previous: str) -> str:
    text = _clean_answer(answer)
    lowered = text.lower()
    if lowered in {"whole state", "whole country", "whole area", "anywhere in the state"}:
        return previous
    if lowered.startswith("remote"):
        return text if "," in text else f"{text}, {previous.split(',')[-1].strip()}"
    if "," in text:
        return text
    if lowered in CITY_EXPANSION:
        return CITY_EXPANSION[lowered]
    region = previous.split(",")[-1].strip() if "," in previous else ""
    country = previous.split(",")[-1].strip() if "," in previous else previous
    if region and region.lower() != lowered:
        return f"{_title_case(text)}, {country}" if country else _title_case(text)
    return _title_case(text)


def plan(request: HiringRequest, broaden_level: int = 0, feedback: str | None = None) -> SearchPlan:
    """Rule-based search plan. Each level widens titles, window, then geography."""
    base_title = request.role_title
    key = base_title.lower()
    titles = [base_title]
    for adjacent in ADJACENT_TITLES.get(key, []):
        if adjacent not in titles:
            titles.append(adjacent)

    location = request.location
    days_back = 30
    target = 50
    rationale = f"Search {base_title} in {location} over the last 30 days, plus close title variants."

    if broaden_level == 1:
        days_back = 60
        target = 80
        rationale = "First pass returned too few relevant postings: widen to 60 days and more title variants."
    elif broaden_level >= 2:
        days_back = 90
        target = 120
        parts = [p.strip() for p in location.split(",") if p.strip()]
        if len(parts) >= 3:
            location = ", ".join(parts[1:])
        elif len(parts) == 2:
            location = parts[-1]
        rationale = (
            "Second pass still thin: widen to 90 days, drop to the wider region, and include "
            "adjacent titles. This is the last retry."
        )

    if feedback:
        rationale = f"{rationale} User feedback on the previous plan: {feedback}"
        # Pull short noun phrases out of the feedback and put them up front, so a
        # title the user asked for is not lost to the five-title cap.
        extra = [w.strip() for w in re.findall(r"[A-Za-z][A-Za-z+.#/ ]{2,30}", feedback) if len(w.split()) <= 3]
        for candidate in extra[:2]:
            if candidate and candidate.lower() not in {t.lower() for t in titles}:
                titles.insert(1, candidate)

    return SearchPlan(
        titles=titles[:5],
        location=location,
        country_code=request.country_code or "us",
        days_back=days_back,
        target_postings=target,
        rationale=rationale,
        broaden_level=broaden_level,
    )


def signals(posting: Posting) -> PostingSignal:
    """Extract skills, seniority and stated pay from one posting with regex rules."""
    text = f"{posting.title}. {posting.description}"
    skills = extract_skills(text)
    title_lower = posting.title.lower()
    seniority = None
    for word, level in SENIORITY_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", title_lower):
            seniority = level
            break
    if seniority is None:
        seniority = "mid"
    stated = posting.description if parse_pay_text(posting.description, posting.salary_currency or Currency.USD) else None
    return PostingSignal(posting_id=posting.id, skills=skills, seniority=seniority, stated_pay=stated)


def narrative(
    analysis: MarketAnalysis,
    request: HiringRequest,
    outlook: OutlookDecision,
    insight_specs: list[dict],
) -> BriefNarrative:
    """Templated prose built only from computed numbers."""
    pay = analysis.pay
    demand = analysis.demand
    currency = pay.currency
    top_skills = [s.skill for s in analysis.skills[:5]]

    if pay.median is None:
        pay_sentence = "Too few postings stated pay to quote a reliable band."
    else:
        pay_sentence = (
            f"The middle 50% of disclosed pay runs {format_money(pay.p25, currency)} to "
            f"{format_money(pay.p75, currency)} a year, with a median of {format_money(pay.median, currency)}."
        )

    summary = (
        f"There are {demand.relevant_postings} relevant postings for {request.role_title} in "
        f"{request.location}, from {demand.distinct_employers} distinct employers. {pay_sentence} "
        f"{outlook.outlook.value} market: {outlook.reason}"
    )

    texts: dict[str, str] = {}
    for spec in insight_specs:
        texts[spec["id"]] = spec.get("fallback_text", "")

    band_note = (
        "Band set at the observed interquartile range so the advert is competitive without leading the market."
        if pay.median is not None
        else "No band recommended: too few postings disclosed pay to support one."
    )
    return BriefNarrative(
        summary=summary,
        insight_texts=texts,
        title_recommendation=request.role_title,
        salary_band_note=band_note,
        skills_to_lead=top_skills[:5],
        rationale=(
            f"Titles are being searched as {', '.join([request.role_title])}, so the advert should match the "
            "title candidates actually search for. Skills listed are the ones most often required in the "
            "postings collected."
        ),
        outlook_reason=outlook.reason,
    )
