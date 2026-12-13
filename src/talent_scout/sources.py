"""Job data sources.

``JobsSource`` is the seam the rest of the agent talks to. Two implementations:

* ``AdzunaSource`` - the real API, with retries on rate limits and timeouts.
* ``FixtureSource`` - recorded-shape JSON, so the graph, routing, batching and
  brief can be run and tested with no key at all.

Both return the same normalised ``Posting`` objects, so nothing downstream knows
or cares which one it is talking to.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

import httpx

from .models import Currency, PayPeriod, Posting
from .pay import parse_pay_text

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "data" / "fixtures"

COUNTRY_CURRENCY: dict[str, Currency] = {
    "in": Currency.INR,
    "us": Currency.USD,
    "gb": Currency.GBP,
    "de": Currency.EUR,
    "ae": Currency.AED,
    "sg": Currency.SGD,
}


class JobsAPIError(RuntimeError):
    """Raised when a source cannot return postings. Callers degrade, never crash."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class JobsSource(Protocol):
    name: str

    def search(
        self, *, query: str, location: str, country_code: str, days_back: int, limit: int
    ) -> list[Posting]: ...


# ---------------------------------------------------------------------------
# Shared parsing
# ---------------------------------------------------------------------------


def _parse_date(raw: str | None) -> date | None:
    """Parse the ISO-8601 timestamps Adzuna returns, and plain dates from fixtures."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _guess_salary_period(amount: float, currency: Currency) -> PayPeriod:
    """Adzuna reports annual figures; a small number is almost certainly monthly."""
    if currency == Currency.INR and amount < 500_000:
        return PayPeriod.month
    if currency != Currency.INR and amount < 12_000:
        return PayPeriod.month
    return PayPeriod.year


def normalise_adzuna_result(raw: dict, default_currency: Currency) -> Posting | None:
    """One API result -> one Posting. Returns None for records with no title."""
    title = (raw.get("title") or "").strip()
    if not title:
        return None
    company = ((raw.get("company") or {}).get("display_name") or "Unknown employer").strip()
    location = ((raw.get("location") or {}).get("display_name") or "").strip()
    description = (raw.get("description") or "").strip()

    salary_min = raw.get("salary_min")
    salary_max = raw.get("salary_max")
    predicted = str(raw.get("salary_is_predicted", "0")) == "1"
    period = None
    if salary_min is not None:
        period = _guess_salary_period(float(salary_min), default_currency)

    stated = None
    mention = parse_pay_text(description, default_currency)
    if mention:
        stated = description

    return Posting(
        id=str(raw.get("id") or f"{company}-{title}-{location}"),
        source="adzuna",
        title=title,
        company=company,
        location=location,
        description=description,
        url=raw.get("redirect_url"),
        created_at=_parse_date(raw.get("created")),
        contract_time=raw.get("contract_time"),
        salary_min=float(salary_min) if salary_min is not None else None,
        salary_max=float(salary_max) if salary_max is not None else None,
        salary_currency=default_currency if salary_min is not None else None,
        salary_period=period,
        salary_is_predicted=predicted,
        salary_text=stated,
    )


# ---------------------------------------------------------------------------
# Adzuna
# ---------------------------------------------------------------------------


class AdzunaSource:
    """Adzuna search API: https://developer.adzuna.com/docs/search

    Rate limits and transient failures are retried with exponential backoff;
    anything still failing is raised as ``JobsAPIError`` so the fetch node can
    record it in the run notes and carry on with what it has.
    """

    name = "adzuna"
    BASE = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"

    def __init__(
        self,
        app_id: str,
        app_key: str,
        *,
        country_code: str = "in",
        timeout: int = 20,
        max_attempts: int = 3,
        client: httpx.Client | None = None,
    ):
        if not app_id or not app_key:
            raise JobsAPIError("Adzuna credentials missing: set ADZUNA_APP_ID and ADZUNA_APP_KEY")
        self.app_id = app_id
        self.app_key = app_key
        self.country_code = country_code.lower()
        self.max_attempts = max_attempts
        self._client = client or httpx.Client(timeout=timeout)

    def search(
        self, *, query: str, location: str, country_code: str, days_back: int, limit: int
    ) -> list[Posting]:
        country = (country_code or self.country_code).lower()
        currency = COUNTRY_CURRENCY.get(country, Currency.USD)
        per_page = min(50, max(1, limit))
        pages = max(1, min(6, (limit + per_page - 1) // per_page))
        postings: list[Posting] = []
        for page in range(1, pages + 1):
            payload = self._get(country, page, query, location, days_back, per_page)
            for raw in payload.get("results", []):
                posting = normalise_adzuna_result(raw, currency)
                if posting:
                    postings.append(posting)
            if len(payload.get("results", [])) < per_page:
                break
        return postings[:limit]

    def _get(self, country: str, page: int, query: str, location: str, days_back: int, per_page: int) -> dict:
        params = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "results_per_page": per_page,
            "what": query,
            "max_days_old": days_back,
            "content-type": "application/json",
            "sort_by": "date",
        }
        if location:
            params["where"] = location
        url = self.BASE.format(country=country, page=page)
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self._client.get(url, params=params)
            except httpx.TimeoutException as exc:
                last_error = exc
                time.sleep(0.5 * attempt)
                continue
            except httpx.HTTPError as exc:
                raise JobsAPIError(f"Adzuna request failed: {exc}") from exc
            if response.status_code == 200:
                return response.json()
            if response.status_code == 429 or response.status_code >= 500:
                last_error = JobsAPIError(
                    f"Adzuna returned HTTP {response.status_code}", status=response.status_code, retryable=True
                )
                time.sleep(0.5 * attempt)
                continue
            raise JobsAPIError(
                f"Adzuna returned HTTP {response.status_code}: {response.text[:200]}",
                status=response.status_code,
            )
        raise JobsAPIError(f"Adzuna unavailable after {self.max_attempts} attempts: {last_error}", retryable=True)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class FixtureSource:
    """Serves postings from a JSON file that mimics an Adzuna response.

    Used for the bundled sample runs and every test, so the whole graph is
    runnable and reviewable without a key. It filters by title keyword and
    location the same way a search would, so routing and the broaden loop behave
    like the real thing.
    """

    name = "fixture"

    def __init__(self, fixture_dir: Path | None = None, *, scenario: str | None = None):
        self.dir = fixture_dir or FIXTURE_DIR
        self.scenario = scenario

    def _files(self) -> list[Path]:
        if self.scenario:
            return [self.dir / f"{self.scenario}.json"]
        return sorted(self.dir.glob("*.json"))

    def search(
        self, *, query: str, location: str, country_code: str, days_back: int, limit: int
    ) -> list[Posting]:
        wanted = [w.lower() for w in query.split() if len(w) > 2]
        place = [p.strip().lower() for p in location.split(",") if p.strip()]
        matches: list[Posting] = []
        for path in self._files():
            payload = json.loads(path.read_text())
            currency = COUNTRY_CURRENCY.get((payload.get("country") or country_code or "us").lower(), Currency.USD)
            for raw in payload.get("results", []):
                posting = normalise_adzuna_result(raw, currency)
                if posting is None:
                    continue
                haystack = f"{posting.title} {posting.description}".lower()
                if wanted and not any(word in haystack for word in wanted):
                    continue
                if place and not any(token in posting.location.lower() for token in place):
                    continue
                matches.append(posting)
        return matches[:limit]
