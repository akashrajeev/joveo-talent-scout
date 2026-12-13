"""Job data sources.

One interface, several providers, so nothing above this file knows or cares which
board answered:

* ``RemotiveSource``, ``JobicySource``, ``HimalayasSource``, ``ArbeitnowSource``
  - public endpoints that need no key, no account and no card. They carry real
  postings and are the primary path for a live run.
* ``AdzunaSource`` - real and preferred when its key is present (it searches by
  city), used as a secondary source because the card-free tier is capped at 25
  hits a month.
* ``FixtureSource`` - synthetic postings in the same shape, used only by tests.
* ``MultiSource`` - tries providers in order, dedupes across them and reports
  which ones served the run, so the brief's run notes can name them.

Every response is cached on disk keyed by the query, so a re-run or a demo replay
costs no calls.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Protocol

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

# Words that make a posting eligible for a country, used when a board reports a
# free-text location instead of a country code.
# Words that make a posting eligible for a country, used when a board reports a
# free-text location instead of a country code. "remote" is deliberately absent:
# a US-only remote role is not an India role.
COUNTRY_ELIGIBILITY: dict[str, tuple[str, ...]] = {
    "in": ("india", "apac", "asia", "bengaluru", "bangalore", "mumbai", "pune", "delhi",
           "gurgaon", "noida", "hyderabad", "chennai"),
    "us": ("united states", "usa", "u.s.", "us remote", "americas", "north america",
           "new york", "san francisco", "austin", "seattle", "boston", "chicago"),
    "gb": ("united kingdom", "uk", "london", "manchester", "edinburgh"),
    "de": ("germany", "berlin", "munich"),
    "ae": ("uae", "united arab emirates", "dubai", "abu dhabi"),
    "sg": ("singapore",),
}

GLOBAL_ELIGIBILITY = ("worldwide", "anywhere", "global", "any location", "fully remote")

# Country names, short codes and the cities that give a country away, matched with
# word boundaries so "us" does not match "Austria" and "ny" does not match "many".
OTHER_PLACES = (
    "united states", "usa", "canada", "united kingdom", "germany", "japan", "singapore",
    "australia", "france", "netherlands", "poland", "brazil", "mexico", "spain", "ireland",
    "israel", "uae", "sweden", "switzerland", "india", "china", "korea", "argentina", "colombia",
    "dublin", "london", "tokyo", "sao paulo", "berlin", "sydney", "toronto", "vancouver",
    "paris", "amsterdam", "warsaw", "tel aviv", "madrid", "milan", "zurich", "stockholm",
    # US metros, so a bare city list is not read as "unknown, therefore eligible"
    "new york", "seattle", "san francisco", "south san francisco", "chicago", "boston",
    "austin", "dallas", "houston", "denver", "atlanta", "los angeles", "mountain view",
    "palo alto", "sunnyvale", "redwood city", "bellevue", "taipei", "tokyo", "seoul",
)
_OTHER_PLACE_PATTERNS = tuple(
    re.compile(rf"(?<![\w.]){re.escape(place)}(?![\w])", re.IGNORECASE) for place in OTHER_PLACES
) + (
    re.compile(r"(?<![\w.])u\.?s\.?(?![\w])", re.IGNORECASE),
    re.compile(r"(?<![\w.])u\.?k\.?(?![\w])", re.IGNORECASE),
    re.compile(r"(?<![\w.])nyc?(?![\w])", re.IGNORECASE),
    re.compile(r"(?<![\w.])sf(?![\w])", re.IGNORECASE),
)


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
# Small helpers
# ---------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = _TAG_RE.sub(" ", raw)
    return " ".join(html.unescape(text).split())


def _date_from_epoch(value: Any) -> date | None:
    try:
        return datetime.utcfromtimestamp(int(value)).date()
    except (TypeError, ValueError):
        return None


def _date_from_iso(value: Any) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def eligible_for_country(place_text: str, country_code: str) -> bool:
    """True when a posting's own location text does not exclude the target country.

    Order matters: a named target country or region wins, then a genuinely global
    posting, then any explicitly different country excludes it. Text that names no
    country at all is kept, because unknown is not the same as excluded.
    """
    text = (place_text or "").strip().lower()
    if not text:
        return True
    target_words = COUNTRY_ELIGIBILITY.get(country_code.lower(), ())
    if any(word in text for word in target_words):
        return True
    if any(word in text for word in GLOBAL_ELIGIBILITY):
        return True
    if any(pattern.search(text) for pattern in _OTHER_PLACE_PATTERNS):
        return False
    return True


_TITLE_STOPWORDS = {"the", "and", "for", "with", "job", "role", "remote"}


def title_matches(title: str, query: str) -> bool:
    """Keep postings whose title actually carries the search, not just one word of it.

    A two-word query needs both words: "Data Analyst" must not match "Data Center
    Design Lead". Longer queries tolerate one missing word so "senior data analyst"
    still matches "Data Analyst, Senior".
    """
    words = [
        w for w in re.split(r"[^a-z0-9+#]+", query.lower())
        if len(w) > 2 and w not in _TITLE_STOPWORDS
    ]
    if not words:
        return True
    lowered = title.lower()
    hits = sum(1 for word in words if word in lowered)
    if len(words) <= 2:
        return hits == len(words)
    return hits >= len(words) - 1


def relevance(title: str, query: str) -> int:
    """Order matches so the most on-title postings survive the limit."""
    words = [w for w in re.split(r"[^a-z0-9+#]+", query.lower()) if len(w) > 2]
    lowered = title.lower()
    return sum(1 for word in words if word in lowered)


# ---------------------------------------------------------------------------
# Response cache
# ---------------------------------------------------------------------------


class ResponseCache:
    """Raw responses on disk, keyed by source and query.

    A cached run costs no API calls, which matters for a demo replay and for
    boards with a monthly cap.
    """

    def __init__(self, root: Path | str | None):
        self.root = Path(root) if root else None
        self.hits = 0
        self.misses = 0

    def _path(self, source: str, params: dict[str, Any]) -> Path | None:
        if self.root is None:
            return None
        digest = hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:16]
        return self.root / source / f"{digest}.json"

    def get(self, source: str, params: dict[str, Any]) -> Any | None:
        path = self._path(source, params)
        if path is None or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return None
        self.hits += 1
        return payload

    def put(self, source: str, params: dict[str, Any], payload: Any) -> None:
        path = self._path(source, params)
        if path is None:
            return
        self.misses += 1
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload))
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Shared HTTP base
# ---------------------------------------------------------------------------


class HttpSource:
    """Base for the public boards: one JSON GET, cached, with retries."""

    name = "http"
    BASE = ""

    def __init__(
        self,
        cache: ResponseCache | None = None,
        *,
        timeout: int = 20,
        max_attempts: int = 3,
        client: httpx.Client | None = None,
    ):
        self.cache = cache or ResponseCache(None)
        self.max_attempts = max_attempts
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=True)

    def _get_json(self, url: str, params: dict[str, Any]) -> Any:
        cache_params = {"url": url, **params}
        cached = self.cache.get(self.name, cache_params)
        if cached is not None:
            return cached
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self._client.get(url, params=params, headers={"accept": "application/json"})
            except httpx.HTTPError as exc:
                last_error = exc
                time.sleep(0.5 * attempt)
                continue
            if response.status_code == 200:
                payload = response.json()
                self.cache.put(self.name, cache_params, payload)
                return payload
            if response.status_code == 429 or response.status_code >= 500:
                last_error = JobsAPIError(
                    f"{self.name} returned HTTP {response.status_code}",
                    status=response.status_code,
                    retryable=True,
                )
                time.sleep(1.0 * attempt)
                continue
            raise JobsAPIError(f"{self.name} returned HTTP {response.status_code}: {response.text[:160]}",
                               status=response.status_code)
        raise JobsAPIError(f"{self.name} unavailable after {self.max_attempts} attempts: {last_error}",
                           retryable=True)


# ---------------------------------------------------------------------------
# Public, key-free boards
# ---------------------------------------------------------------------------


class RemotiveSource(HttpSource):
    """Remotive: https://remotive.com/api/remote-jobs?search=... (no key, no card).

    Searchable by role, and each posting reports the location a candidate must be
    in, which is what lets an India search stay honest about remote roles.
    """

    name = "remotive"
    BASE = "https://remotive.com/api/remote-jobs"

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        payload = self._get_json(self.BASE, {"search": query, "limit": max(50, limit)})
        currency = COUNTRY_CURRENCY.get(country_code.lower(), Currency.USD)
        postings: list[Posting] = []
        for raw in payload.get("jobs", []):
            title = (raw.get("title") or "").strip()
            if not title or not title_matches(title, query):
                continue
            place = (raw.get("candidate_required_location") or "").strip()
            if not eligible_for_country(place, country_code):
                continue
            salary_text = (raw.get("salary") or "").strip()
            mention = parse_pay_text(salary_text, currency) if salary_text else None
            postings.append(
                Posting(
                    id=f"remotive-{raw.get('id')}",
                    source=self.name,
                    title=title,
                    company=(raw.get("company_name") or "Unknown employer").strip(),
                    location=place or "Remote",
                    description=strip_html(raw.get("description")),
                    url=raw.get("url"),
                    created_at=_date_from_iso(raw.get("publication_date")),
                    contract_time=raw.get("job_type"),
                    salary_min=mention.low if mention else None,
                    salary_max=mention.high if mention else None,
                    salary_currency=mention.currency if mention else None,
                    salary_period=mention.period if mention else None,
                    salary_text=salary_text or None,
                )
            )
        postings.sort(key=lambda p: -relevance(p.title, query))
        return postings[:limit]


class JobicySource(HttpSource):
    """Jobicy: https://jobicy.com/api/v2/remote-jobs (no key, no card), filterable by geo."""

    name = "jobicy"
    BASE = "https://jobicy.com/api/v2/remote-jobs"
    GEO = {"in": "india", "us": "usa", "gb": "uk", "de": "germany", "ae": "uae", "sg": "singapore"}

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        params: dict[str, Any] = {"count": max(20, min(limit, 50))}
        geo = self.GEO.get(country_code.lower())
        if geo:
            params["geo"] = geo
        payload = self._get_json(self.BASE, params)
        postings: list[Posting] = []
        for raw in payload.get("jobs", []):
            title = (raw.get("jobTitle") or "").strip()
            if not title or not title_matches(title, query):
                continue
            place = (raw.get("jobGeo") or "").strip()
            if not eligible_for_country(place, country_code):
                continue
            postings.append(
                Posting(
                    id=f"jobicy-{raw.get('id')}",
                    source=self.name,
                    title=title,
                    company=(raw.get("companyName") or "Unknown employer").strip(),
                    location=place or "Remote",
                    description=strip_html(raw.get("jobDescription") or raw.get("jobExcerpt")),
                    url=raw.get("url"),
                    created_at=_date_from_iso(raw.get("pubDate")),
                    contract_time=", ".join(raw.get("jobType") or []) or None,
                )
            )
        postings.sort(key=lambda p: -relevance(p.title, query))
        return postings[:limit]


class HimalayasSource(HttpSource):
    """Himalayas: https://himalayas.app/jobs/api (no key, no card).

    Paged, not searchable, so it is filtered client-side by title and by the
    countries each posting accepts. It is the only key-free board here that
    reports structured salary, which is worth the extra pages.
    """

    name = "himalayas"
    BASE = "https://himalayas.app/jobs/api"
    PAGE = 20
    MAX_PAGES = 5

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        currency = COUNTRY_CURRENCY.get(country_code.lower(), Currency.USD)
        postings: list[Posting] = []
        for page in range(self.MAX_PAGES):
            payload = self._get_json(self.BASE, {"limit": self.PAGE, "offset": page * self.PAGE})
            jobs = payload.get("jobs", []) if isinstance(payload, dict) else []
            if not jobs:
                break
            for raw in jobs:
                title = (raw.get("title") or "").strip()
                if not title or not title_matches(title, query):
                    continue
                restrictions = raw.get("locationRestrictions") or []
                place = ", ".join(restrictions) if isinstance(restrictions, list) else str(restrictions)
                if not eligible_for_country(place, country_code):
                    continue
                low, high, period, cur = _himalayas_salary(raw)
                postings.append(
                    Posting(
                        id=f"himalayas-{(raw.get('guid') or title)[-40:]}",
                        source=self.name,
                        title=title,
                        company=(raw.get("companyName") or "Unknown employer").strip(),
                        location=place or "Remote",
                        description=strip_html(raw.get("description") or raw.get("excerpt")),
                        url=raw.get("applicationLink") or raw.get("guid"),
                        created_at=_date_from_epoch(raw.get("pubDate")),
                        contract_time=raw.get("employmentType"),
                        salary_min=low,
                        salary_max=high,
                        salary_currency=cur,
                        salary_period=period,
                    )
                )
            if len(postings) >= limit:
                break
        postings.sort(key=lambda p: -relevance(p.title, query))
        return postings[:limit]


def _himalayas_salary(raw: dict) -> tuple[float | None, float | None, PayPeriod | None, Currency | None]:
    try:
        low = float(raw.get("minSalary")) if raw.get("minSalary") not in (None, "", "0") else None
        high = float(raw.get("maxSalary")) if raw.get("maxSalary") not in (None, "", "0") else None
    except (TypeError, ValueError):
        return None, None, None, None
    if low is None and high is None:
        return None, None, None, None
    try:
        currency = Currency(str(raw.get("currency") or "USD").upper())
    except ValueError:
        currency = Currency.USD
    period_word = str(raw.get("salaryPeriod") or "yearly").lower()
    period = {
        "hourly": PayPeriod.hour,
        "daily": PayPeriod.day,
        "monthly": PayPeriod.month,
        "yearly": PayPeriod.year,
        "annual": PayPeriod.year,
    }.get(period_word, PayPeriod.year)
    return low, high if high is not None else low, period, currency


class ArbeitnowSource(HttpSource):
    """Arbeitnow: https://www.arbeitnow.com/api/job-board-api (no key, no card).

    A full board, not a search: filtered here by title and location. Europe-heavy,
    which makes it a useful third opinion rather than a primary source.
    """

    name = "arbeitnow"
    BASE = "https://www.arbeitnow.com/api/job-board-api"
    MAX_PAGES = 3

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        postings: list[Posting] = []
        for page in range(1, self.MAX_PAGES + 1):
            payload = self._get_json(self.BASE, {"page": page})
            rows = payload.get("data", []) if isinstance(payload, dict) else []
            if not rows:
                break
            for raw in rows:
                title = (raw.get("title") or "").strip()
                if not title or not title_matches(title, query):
                    continue
                place = (raw.get("location") or "").strip()
                if not eligible_for_country(place, country_code):
                    continue
                postings.append(
                    Posting(
                        id=f"arbeitnow-{raw.get('slug')}",
                        source=self.name,
                        title=title,
                        company=(raw.get("company_name") or "Unknown employer").strip(),
                        location=place or ("Remote" if raw.get("remote") else ""),
                        description=strip_html(raw.get("description")),
                        url=raw.get("url"),
                        created_at=_date_from_epoch(raw.get("created_at")),
                        contract_time=", ".join(raw.get("job_types") or []) or None,
                    )
                )
            if len(postings) >= limit:
                break
        postings.sort(key=lambda p: -relevance(p.title, query))
        return postings[:limit]


class CompanyBoardsSource(HttpSource):
    """Company career boards on Greenhouse, Lever and Ashby (no key, no card).

    These are the employers' own public job-board APIs, not a scraper: full
    descriptions, real India locations, and no account needed. A handful of boards
    covers a city better than any remote-only aggregator, which is why this source
    exists: the Indian data-analyst query was thin on skill text before it.
    """

    name = "company-boards"
    # provider:slug. Override with COMPANY_BOARDS=a,b,c
    DEFAULT_BOARDS: tuple[str, ...] = (
        "greenhouse:stripe",
        "greenhouse:databricks",
        "greenhouse:gitlab",
        "greenhouse:twilio",
        "lever:meesho",
        "lever:cred",
        "ashby:atlan",
    )
    URLS = {
        "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        "lever": "https://api.lever.co/v0/postings/{slug}",
        "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
    }

    def __init__(self, boards: list[str] | None = None, cache: ResponseCache | None = None, *,
                 timeout: int = 20, max_attempts: int = 2, client: httpx.Client | None = None):
        super().__init__(cache=cache, timeout=timeout, max_attempts=max_attempts, client=client)
        self.boards = boards or list(self.DEFAULT_BOARDS)

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        postings: list[Posting] = []
        for entry in self.boards:
            provider, _, slug = entry.partition(":")
            if not slug:
                continue
            url = self.URLS.get(provider)
            if url is None:
                continue
            params = {"content": "true"} if provider == "greenhouse" else (
                {"mode": "json"} if provider == "lever" else {"includeCompensation": "true"}
            )
            try:
                payload = self._get_json(url.format(slug=slug), params)
            except JobsAPIError:
                continue  # one dead board must not stop the others
            jobs = payload.get("jobs") if isinstance(payload, dict) else payload
            if not isinstance(jobs, list):
                continue
            for raw in jobs:
                posting = _normalise_board_posting(provider, slug, raw, country_code)
                if posting is None:
                    continue
                if not title_matches(posting.title, query):
                    continue
                postings.append(posting)
            if len(postings) >= limit * 3:
                break
        postings.sort(key=lambda p: -relevance(p.title, query))
        return postings[:limit]


def _normalise_board_posting(provider: str, slug: str, raw: dict, country_code: str) -> Posting | None:
    """One board record -> one Posting. Returns None when it is not in the target country."""
    if provider == "greenhouse":
        title = (raw.get("title") or "").strip()
        place = ((raw.get("location") or {}).get("name") or "").strip()
        description = strip_html(html.unescape(raw.get("content") or ""))
        company = (raw.get("company_name") or slug).strip()
        url = raw.get("absolute_url")
        created = _date_from_iso(raw.get("updated_at"))
        contract = None
        job_id = f"gh-{slug}-{raw.get('id')}"
    elif provider == "lever":
        title = (raw.get("text") or "").strip()
        categories = raw.get("categories") or {}
        place = (categories.get("location") or "").strip()
        description = (raw.get("descriptionPlain") or strip_html(raw.get("description") or "")).strip()
        company = slug.capitalize()
        url = raw.get("hostedUrl")
        created = _date_from_epoch(int(raw["createdAt"]) // 1000) if str(raw.get("createdAt") or "").isdigit() else None
        contract = categories.get("commitment")
        job_id = f"lever-{slug}-{raw.get('id')}"
    elif provider == "ashby":
        title = (raw.get("title") or "").strip()
        secondary = raw.get("secondaryLocations") or []
        places = [str(raw.get("location") or "")] + [
            str(item.get("location") or item) for item in secondary if item
        ]
        place = ", ".join(p for p in places if p).strip(", ")
        description = (raw.get("descriptionPlain") or strip_html(raw.get("descriptionHtml") or "")).strip()
        company = slug.capitalize()
        url = raw.get("jobUrl")
        created = _date_from_iso(raw.get("publishedAt"))
        contract = raw.get("employmentType")
        job_id = f"ashby-{slug}-{raw.get('id')}"
    else:  # pragma: no cover - unknown provider
        return None

    if not title:
        return None
    if not eligible_for_country(place, country_code):
        return None
    return Posting(
        id=job_id,
        source="company-boards",
        title=title,
        company=company,
        location=place or "Unspecified",
        description=description,
        url=url,
        created_at=created,
        contract_time=contract,
        salary_text=description if parse_pay_text(description[:4000], COUNTRY_CURRENCY.get(country_code, Currency.USD)) else None,
    )


# ---------------------------------------------------------------------------
# Adzuna (real, keyed, capped on the free tier)
# ---------------------------------------------------------------------------


class AdzunaSource(HttpSource):
    """Adzuna search API: https://developer.adzuna.com/docs/search

    The only source here that searches by city, which is why it is preferred when
    its key is present. The card-free tier allows 25 hits a month, so it is used
    as a secondary source and every response is cached.
    """

    name = "adzuna"
    BASE = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"

    def __init__(self, app_id: str, app_key: str, *, country_code: str = "in", timeout: int = 20,
                 max_attempts: int = 3, client: httpx.Client | None = None, cache: ResponseCache | None = None):
        if not app_id or not app_key:
            raise JobsAPIError("Adzuna credentials missing: set ADZUNA_APP_ID and ADZUNA_APP_KEY")
        super().__init__(cache=cache, timeout=timeout, max_attempts=max_attempts, client=client)
        self.app_id = app_id
        self.app_key = app_key
        self.country_code = country_code.lower()

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        country = (country_code or self.country_code).lower()
        currency = COUNTRY_CURRENCY.get(country, Currency.USD)
        per_page = min(50, max(1, limit))
        pages = max(1, min(6, (limit + per_page - 1) // per_page))
        postings: list[Posting] = []
        for page in range(1, pages + 1):
            params: dict[str, Any] = {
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
            payload = self._get_json(self.BASE.format(country=country, page=page), params)
            results = payload.get("results", []) if isinstance(payload, dict) else []
            for raw in results:
                posting = normalise_adzuna_result(raw, currency)
                if posting and title_matches(posting.title, query):
                    postings.append(posting)
            if len(results) < per_page:
                break
        postings.sort(key=lambda p: -relevance(p.title, query))
        return postings[:limit]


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
    period = _guess_salary_period(float(salary_min), default_currency) if salary_min is not None else None
    mention = parse_pay_text(description, default_currency)

    return Posting(
        id=f"adzuna-{raw.get('id')}",
        source="adzuna",
        title=title,
        company=company,
        location=location,
        description=description,
        url=raw.get("redirect_url"),
        created_at=_date_from_iso(raw.get("created")),
        contract_time=raw.get("contract_time"),
        salary_min=float(salary_min) if salary_min is not None else None,
        salary_max=float(salary_max) if salary_max is not None else None,
        salary_currency=default_currency if salary_min is not None else None,
        salary_period=period,
        salary_is_predicted=predicted,
        salary_text=description if mention else None,
    )


# ---------------------------------------------------------------------------
# Fixtures (tests only)
# ---------------------------------------------------------------------------


class FixtureSource:
    """Serves synthetic postings from JSON that mimics an Adzuna response.

    Kept for the test suite only: the live path never falls back to it. It
    filters by title keyword and location the same way a search would, so routing
    and the broaden loop can be tested without the network.
    """

    name = "fixture"

    def __init__(self, fixture_dir: Path | None = None, *, scenario: str | None = None):
        self.dir = fixture_dir or FIXTURE_DIR
        self.scenario = scenario

    def _files(self) -> list[Path]:
        if self.scenario:
            return [self.dir / f"{self.scenario}.json"]
        return sorted(self.dir.glob("*.json"))

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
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


# ---------------------------------------------------------------------------
# Multi-source
# ---------------------------------------------------------------------------


@dataclass
class SourceReport:
    served: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    cache_hits: int = 0
    remote_first: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "served": self.served,
            "skipped": self.skipped,
            "cache_hits": self.cache_hits,
            "remote_first": self.remote_first,
        }

    def summary(self) -> str:
        served = ", ".join(f"{name} {count}" for name, count in self.served.items()) or "nothing"
        text = f"served by {served}"
        if self.skipped:
            text += "; skipped " + ", ".join(f"{name} ({reason})" for name, reason in self.skipped.items())
        if self.cache_hits:
            text += f"; {self.cache_hits} cached response(s) reused"
        return text


class MultiSource:
    """Ask every source, then interleave their results round-robin.

    Why interleave rather than exhaust one source first: the sources are good at
    different things. Adzuna searches a city directly but returns short snippets;
    the key-free boards return full descriptions but are remote-first. Taking one
    from each in turn gives a corpus that is both city-accurate and text-rich, and
    it stops any single source from dominating the market picture. A source that
    returns nothing simply contributes nothing, and every source's contribution is
    reported for the run notes.
    """

    name = "multi"

    def __init__(self, sources: list[JobsSource], *, cache: ResponseCache | None = None):
        self.sources = sources
        self.cache = cache
        self.report = SourceReport()

    def search(self, *, query, location, country_code, days_back, limit) -> list[Posting]:
        report = SourceReport()
        buckets: list[list[Posting]] = []
        for source in self.sources:
            try:
                found = source.search(
                    query=query,
                    location=location,
                    country_code=country_code,
                    days_back=days_back,
                    limit=limit,
                )
            except JobsAPIError as exc:
                report.skipped[source.name] = str(exc)
                continue
            except Exception as exc:  # a broken board must not take the run down
                report.skipped[source.name] = f"{type(exc).__name__}: {exc}"[:160]
                continue
            report.served[source.name] = len(found)
            if found:
                buckets.append(list(found))

        collected: list[Posting] = []
        seen: set[tuple[str, str, str]] = set()
        while len(collected) < limit and buckets:
            progressed = False
            for bucket in list(buckets):
                while bucket and len(collected) < limit:
                    posting = bucket.pop(0)
                    key = posting.dedupe_key()
                    if key in seen:
                        continue
                    seen.add(key)
                    collected.append(posting)
                    progressed = True
                    break
            buckets = [b for b in buckets if b]
            if not progressed:
                break

        if self.cache is not None:
            report.cache_hits = self.cache.hits
        report.remote_first = bool(report.served) and all(
            name in {"remotive", "jobicy", "himalayas", "arbeitnow"} for name in report.served
        )
        self.report = report
        return collected[:limit]
