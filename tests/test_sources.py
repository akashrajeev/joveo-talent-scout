"""Multi-source behaviour: interleaving, skipping, dedupe, reporting."""

from __future__ import annotations

from talent_scout.models import Posting
from talent_scout.sources import JobsAPIError, MultiSource


def _posting(source: str, index: int, title: str = "Data Analyst") -> Posting:
    return Posting(
        id=f"{source}-{index}",
        source=source,
        title=title,
        company=f"{source} employer {index}",
        location="Bangalore",
        description="SQL and Python.",
    )


class _Stub:
    def __init__(self, name, postings=None, error=None):
        self.name = name
        self._postings = postings or []
        self._error = error

    def search(self, *, query, location, country_code, days_back, limit):
        if self._error:
            raise JobsAPIError(self._error)
        return self._postings[:limit]


def test_sources_are_interleaved_not_exhausted_in_order():
    a = _Stub("adzuna", [_posting("adzuna", i) for i in range(10)])
    b = _Stub("remotive", [_posting("remotive", i) for i in range(10)])
    multi = MultiSource([a, b])
    result = multi.search(query="Data Analyst", location="Bangalore", country_code="in", days_back=30, limit=6)
    assert [p.source for p in result] == ["adzuna", "remotive"] * 3
    # Each stub honours the limit it is given, so served reflects that, not its full list.
    assert multi.report.served == {"adzuna": 6, "remotive": 6}


def test_a_failing_source_is_recorded_and_the_run_continues():
    a = _Stub("adzuna", error="rate limited")
    b = _Stub("remotive", [_posting("remotive", i) for i in range(3)])
    multi = MultiSource([a, b])
    result = multi.search(query="Data Analyst", location="Bangalore", country_code="in", days_back=30, limit=10)
    assert len(result) == 3
    assert multi.report.skipped["adzuna"] == "rate limited"
    assert "adzuna (rate limited)" in multi.report.summary()


def test_duplicates_across_sources_are_dropped():
    same = Posting(id="x1", source="adzuna", title="Data Analyst", company="Acme", location="Bangalore")
    same2 = Posting(id="x2", source="remotive", title="Data Analyst", company="Acme", location="Bangalore")
    multi = MultiSource([_Stub("adzuna", [same]), _Stub("remotive", [same2])])
    result = multi.search(query="Data Analyst", location="Bangalore", country_code="in", days_back=30, limit=10)
    assert len(result) == 1
