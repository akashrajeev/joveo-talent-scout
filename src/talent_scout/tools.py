"""The jobs API as a LangChain tool.

The model decides when and how to call this. The tool itself returns a compact
JSON summary (titles, employers, pay, a description snippet) because that is what
a model needs to judge relevance, while the full ``Posting`` objects are kept
aside for the analysis step. Keeping the two apart means the model never has to
see 200 full job descriptions, and the analysis never depends on what the model
chose to repeat back.
"""

from __future__ import annotations

import json
from contextvars import ContextVar

from langchain_core.tools import tool

from .models import Posting
from .sources import JobsAPIError, JobsSource

_ACTIVE_SOURCE: ContextVar[JobsSource | None] = ContextVar("active_jobs_source", default=None)
# The cache is a mutable list on purpose. LangChain runs a tool in a copied
# context, so rebinding a ContextVar inside the tool would not be visible to the
# caller; appending to a shared list object is.
_RESULT_CACHE: ContextVar[list[Posting] | None] = ContextVar("job_result_cache", default=None)


def activate_source(source: JobsSource) -> None:
    """Point the tool at a source for this run (fixture or Adzuna)."""
    _ACTIVE_SOURCE.set(source)
    _RESULT_CACHE.set([])


def take_tool_results() -> list[Posting]:
    """Hand the full postings from the last tool call to the graph, then clear them."""
    cache = _RESULT_CACHE.get()
    if cache is None:
        return []
    results = list(cache)
    cache.clear()
    return results


@tool
def fetch_job_postings(
    query: str,
    location: str,
    country_code: str = "in",
    days_back: int = 30,
    limit: int = 50,
) -> str:
    """Search a jobs API for open postings and return a compact JSON summary.

    Use this for every batch of postings you need. Call it again with different
    arguments if the first call returns too few relevant postings - for example a
    broader job title, a wider location, or a longer date range.

    Args:
        query: Job title or keywords to search for, e.g. "Data Analyst".
        location: Where to search, e.g. "Bangalore, Karnataka, India".
        country_code: ISO-3166 alpha-2 country code for the jobs API, e.g. "in" or "us".
        days_back: How many days of postings to include.
        limit: Maximum number of postings to return (1-300).

    Returns:
        JSON with a count, the postings, and an error field if the API failed.
    """
    source = _ACTIVE_SOURCE.get()
    if source is None:
        return json.dumps({"error": "no jobs source configured", "postings": [], "count": 0})
    limit = max(1, min(int(limit), 300))
    try:
        postings = source.search(
            query=query,
            location=location,
            country_code=country_code,
            days_back=int(days_back),
            limit=limit,
        )
    except JobsAPIError as exc:
        return json.dumps({"error": str(exc), "postings": [], "count": 0})
    except Exception as exc:  # a broken board must degrade, not end the run
        return json.dumps({"error": f"{type(exc).__name__}: {exc}"[:200], "postings": [], "count": 0})

    cache = _RESULT_CACHE.get()
    if cache is not None:
        cache.extend(postings)

    report = getattr(source, "report", None)
    summary = {
        "count": len(postings),
        "query": query,
        "location": location,
        "sources": report.as_dict() if report is not None and hasattr(report, "as_dict") else {},
        "postings": [
            {
                "id": p.id,
                "title": p.title,
                "company": p.company,
                "location": p.location,
                "created": p.created_at.isoformat() if p.created_at else None,
                "contract_time": p.contract_time,
                "salary": (
                    f"{p.salary_min:g}-{p.salary_max:g} {p.salary_currency.value}/{p.salary_period.value}"
                    if p.salary_min is not None and p.salary_max is not None
                    else (p.salary_text[:60] if p.salary_text else None)
                ),
                "snippet": p.description[:220],
            }
            for p in postings
        ],
    }
    return json.dumps(summary)


JOBS_TOOLS = [fetch_job_postings]
