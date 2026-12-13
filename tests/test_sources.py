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


def test_company_board_records_normalise_across_providers():
    from talent_scout.sources import _normalise_board_posting

    gh = _normalise_board_posting(
        "greenhouse", "databricks",
        {"id": 1, "title": "Data Analyst", "company_name": "Databricks",
         "location": {"name": "Bengaluru, India"}, "content": "<p>SQL &amp; Python</p>",
         "absolute_url": "https://x/1", "updated_at": "2026-12-01T10:00:00-05:00"},
        "in",
    )
    assert gh is not None and gh.source == "company-boards"
    assert gh.company == "Databricks" and "Bengaluru" in gh.location
    assert "SQL" in gh.description and "<p>" not in gh.description

    lever = _normalise_board_posting(
        "lever", "meesho",
        {"id": "abc", "text": "Business Analyst",
         "categories": {"location": "Bangalore, India", "commitment": "Full Time"},
         "descriptionPlain": "SQL and Tableau", "createdAt": "1757916149833",
         "hostedUrl": "https://jobs.lever.co/meesho/abc"},
        "in",
    )
    assert lever is not None and lever.title == "Business Analyst"
    assert lever.created_at is not None and lever.contract_time == "Full Time"

    ashby = _normalise_board_posting(
        "ashby", "atlan",
        {"id": "z", "title": "Analytics Engineer", "location": "India",
         "descriptionPlain": "dbt and Snowflake", "publishedAt": "2026-10-26T09:57:21+00:00",
         "jobUrl": "https://jobs.ashbyhq.com/atlan/z"},
        "in",
    )
    assert ashby is not None and ashby.location == "India"

    # A posting outside the target country is dropped.
    assert _normalise_board_posting(
        "greenhouse", "stripe",
        {"id": 2, "title": "Data Analyst", "location": {"name": "Tokyo, Japan"}, "content": "SQL"},
        "in",
    ) is None


def test_remote_alone_does_not_make_a_us_role_eligible_for_india():
    from talent_scout.sources import eligible_for_country

    assert not eligible_for_country("Chicago, US Remote, SF, NY", "in")
    assert eligible_for_country("Bengaluru, India", "in")
    assert eligible_for_country("APAC", "in")
    assert eligible_for_country("Worldwide", "in")
    assert eligible_for_country("", "in")
    assert eligible_for_country("Austin, Texas", "us")
