"""Generate the synthetic job-posting fixtures used for offline runs and tests.

The payloads imitate the Adzuna search response shape (``results[]`` with
``title``, ``company.display_name``, ``location.display_name``, ``description``,
``salary_min``/``salary_max``, ``salary_is_predicted``, ``created``, ...) so that
one parser handles both the fixture adapter and the live API.

The postings themselves are invented, not copied from a real job board: company
names are used to make the data look realistic, but every salary, date and
description here is synthetic. Regenerate with ``python scripts/make_fixtures.py``.
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "data" / "fixtures"

SKILL_BANK = {
    "sql": ["SQL"],
    "python": ["Python"],
    "excel": ["Excel", "Advanced Excel"],
    "powerbi": ["Power BI"],
    "tableau": ["Tableau"],
    "postgres": ["PostgreSQL", "Postgres"],
    "pandas": ["pandas", "Pandas"],
    "stats": ["statistics", "statistical analysis"],
    "etl": ["ETL", "ETL pipelines"],
    "looker": ["Looker"],
    "snowflake": ["Snowflake"],
    "airflow": ["Airflow"],
    "dbt": ["dbt"],
    "abtest": ["A/B testing"],
    "comms": ["stakeholder communication", "stakeholder management"],
    "viz": ["data visualisation", "dashboards"],
    "r": ["R"],
    "spark": ["Spark"],
    "aws": ["AWS"],
    "git": ["Git"],
    "java": ["Java"],
    "go": ["Go"],
    "react": ["React"],
    "k8s": ["Kubernetes", "k8s"],
    "ts": ["TypeScript"],
    "docker": ["Docker"],
    "gcp": ["GCP"],
    "kafka": ["Kafka"],
    "ml": ["machine learning"],
    "llm": ["LLM integration", "LangChain"],
    "graphql": ["GraphQL"],
    "ci": ["CI/CD"],
    "node": ["Node.js"],
}


def _skills(rng: random.Random, core: list[str], pool: list[str], extra: int) -> list[str]:
    picked = list(core)
    picked += rng.sample(pool, k=min(extra, len(pool)))
    rng.shuffle(picked)
    return picked


def _desc(title: str, company: str, location: str, skills: list[str], pay_line: str, rng: random.Random) -> str:
    lead = [
        f"{company} is hiring a {title} for our {location} office.",
        f"We are looking for a {title} to join {company} in {location}.",
        f"{title} - {company}, {location}. Hybrid, three days in office.",
    ][rng.randrange(3)]
    body = (
        "You will own reporting and analysis for a product or business line: "
        "turn messy operational data into decisions leadership can act on. "
        f"Day to day you will work with {', '.join(skills[:-1])} and {skills[-1]}."
    )
    tail = [
        "We care about clear written communication more than tool trivia.",
        "You will partner with engineering and finance on shared metrics.",
        "Experience with large datasets and a bias for shipping is a plus.",
    ][rng.randrange(3)]
    return f"{lead} {body} {tail} {pay_line}".strip()


def _jitter(rng: random.Random, lo: int, hi: int, step: int = 5000) -> tuple[int, int]:
    """Vary a band slightly so the corpus is not three identical salary buckets."""
    jitter_lo = int(round(lo * rng.uniform(0.94, 1.04) / step) * step)
    jitter_hi = int(round(hi * rng.uniform(0.96, 1.08) / step) * step)
    return jitter_lo, max(jitter_hi, jitter_lo + step)


def _pay_line(rng: random.Random, currency: str, style: str) -> tuple[str, int | None, int | None]:
    """Return the sentence to put in the description and, when stated, the annual band."""
    if style == "none":
        return "", None, None
    if style == "negotiable":
        return "Compensation: negotiable, discussed at interview.", None, None
    if currency == "INR":
        if style == "monthly":
            lo, hi = _jitter(rng, *rng.choice([(45000, 65000), (60000, 90000), (35000, 50000), (75000, 110000)]), step=1000)
            return f"Pay: Rs {lo:,} - Rs {hi:,} per month.", None, None
        if style == "annual":
            lo, hi = _jitter(rng, *rng.choice([(900000, 1400000), (1200000, 1800000), (700000, 1000000)]))
            return f"CTC: Rs {lo:,} - Rs {hi:,} per annum.", lo, hi
        if style == "lpa":
            lo, hi = _jitter(rng, *rng.choice([(800000, 1200000), (1200000, 1800000), (600000, 900000)]))
            return f"CTC: {lo / 100000:.1f}-{hi / 100000:.1f} LPA depending on experience.", lo, hi
        if style == "hourly":
            rate = rng.choice([600, 750, 900])
            return f"Contract role, Rs {rate} per hour.", None, None
    else:
        if style == "annual":
            lo, hi = _jitter(rng, *rng.choice([(110000, 145000), (130000, 165000), (95000, 120000)]))
            return f"Base salary ${lo:,} - ${hi:,} per year plus equity.", lo, hi
        if style == "hourly":
            lo, hi = rng.choice([(55, 70), (65, 85), (45, 60)])
            return f"Contract: ${lo} - ${hi} per hour, 6 month engagement.", None, None
        if style == "doe":
            return "Compensation: DOE, full benefits from day one.", None, None
    return "", None, None


ANALYST_TITLES = [
    "Data Analyst", "Data Analyst", "Data Analyst", "Business Data Analyst", "Junior Data Analyst",
    "Analytics Associate", "BI Analyst", "Data Analyst II", "Product Analyst", "Insights Analyst",
]
ANALYST_COMPANIES = [
    ("Zeta Analytics", "Bangalore, Karnataka"), ("Nimbus Retail Tech", "Bangalore, Karnataka"),
    ("Fintrail Systems", "Bangalore, Karnataka"), ("HexaPay", "Bangalore, Karnataka"),
    ("CloudKite Labs", "Bangalore, Karnataka"), ("Veritas Health", "Bangalore, Karnataka"),
    ("BigBasket", "Bangalore, Karnataka"), ("Swiggy", "Bangalore, Karnataka"),
    ("Tata Consultancy Services", "Bangalore, Karnataka"), ("Infosys", "Bangalore, Karnataka"),
    ("Accenture", "Bangalore, Karnataka"), ("Mu Sigma", "Bangalore, Karnataka"),
    ("Fractal Analytics", "Bangalore, Karnataka"), ("PhonePe", "Bangalore, Karnataka"),
    ("Cult.fit", "Bangalore, Karnataka"), ("Meesho", "Bangalore, Karnataka"),
]
ANALYST_CORE = [["sql"], ["sql", "excel"], ["sql", "python"], ["sql", "powerbi"], ["sql", "tableau", "excel"]]
ANALYST_POOL = ["python", "excel", "powerbi", "tableau", "postgres", "pandas", "stats", "etl", "looker",
                "snowflake", "airflow", "dbt", "abtest", "comms", "viz", "r", "spark", "aws"]

SWE_TITLES = [
    "Software Engineer", "Software Engineer", "Senior Software Engineer", "Backend Engineer",
    "Full Stack Engineer", "Software Development Engineer", "Platform Engineer", "Software Engineer II",
    "Staff Software Engineer",
]
SWE_COMPANIES = [
    ("Dell Technologies", "Austin, Texas"), ("Oracle", "Austin, Texas"), ("Indeed", "Austin, Texas"),
    ("Whole Foods Market Tech", "Austin, Texas"), ("Tesla", "Austin, Texas"), ("IBM", "Austin, Texas"),
    ("Expedia Group", "Austin, Texas"), ("Cloudflare", "Austin, Texas"), ("Atlassian", "Austin, Texas"),
    ("Saxon AI", "Austin, Texas"), ("Riverbed Labs", "Austin, Texas"), ("Kestra Health", "Austin, Texas"),
    ("Brightline Systems", "Austin, Texas"), ("Nexus Freight", "Austin, Texas"),
]
SWE_CORE = [["python"], ["java"], ["python", "aws"], ["go", "k8s"], ["ts", "react"], ["java", "aws"]]
SWE_POOL = ["python", "java", "go", "react", "k8s", "ts", "docker", "aws", "gcp", "kafka", "postgres",
            "ml", "llm", "graphql", "ci", "node", "spark", "git"]


def build(*, titles, companies, core, pool, count, currency, seed, out, location_label, country):
    rng = random.Random(seed)
    today = date(2026, 12, 13)
    results = []
    pay_styles = (
        ["annual"] * 5 + ["monthly"] * 4 + ["lpa"] * 3 + ["hourly"] + ["none"] * 2 + ["negotiable"]
        if currency == "INR"
        else ["annual"] * 6 + ["hourly"] * 2 + ["doe"] * 2 + ["none"] * 2
    )
    for i in range(count):
        title = titles[rng.randrange(len(titles))]
        company, loc = companies[rng.randrange(len(companies))]
        skills = _skills(rng, core[rng.randrange(len(core))], pool, rng.randrange(2, 6))
        style = pay_styles[rng.randrange(len(pay_styles))]
        pay_line, band_lo, band_hi = _pay_line(rng, currency, style)
        created = today - timedelta(days=rng.randrange(0, 24))
        rec = {
            "id": f"{seed}{i:04d}",
            "title": title,
            "company": {"display_name": company},
            "location": {"display_name": loc},
            "description": _desc(title, company, loc, [SKILL_BANK[s][0] for s in skills], pay_line, rng),
            "created": f"{created.isoformat()}T0{rng.randrange(1,9)}:{rng.randrange(10,59)}:00Z",
            "redirect_url": f"https://www.adzuna.example/details/{seed}{i:04d}",
            "contract_time": "part_time" if rng.random() < 0.08 else "full_time",
            "category": {"label": "IT Jobs"},
            "salary_min": None,
            "salary_max": None,
            "salary_is_predicted": "0",
        }
        if band_lo is not None and band_hi is not None:
            rec["salary_min"], rec["salary_max"] = float(band_lo), float(band_hi)
        elif style in {"hourly", "doe"}:
            rec["salary_is_predicted"] = "1"  # Adzuna-style predicted pay: not employer-disclosed
        results.append(rec)
    payload = {
        "_note": "Synthetic fixture imitating an Adzuna search response. Not real job postings.",
        "count": len(results),
        "query": titles[0],
        "location": location_label,
        "country": country,
        "results": results,
    }
    out.write_text(json.dumps(payload, indent=2) + "\n")
    return len(results)


if __name__ == "__main__":
    FIXTURES.mkdir(parents=True, exist_ok=True)
    n1 = build(
        titles=ANALYST_TITLES, companies=ANALYST_COMPANIES, core=ANALYST_CORE, pool=ANALYST_POOL,
        count=38, currency="INR", seed="da", out=FIXTURES / "data_analyst_bangalore.json",
        location_label="Bangalore, Karnataka, India", country="in",
    )
    n2 = build(
        titles=SWE_TITLES, companies=SWE_COMPANIES, core=SWE_CORE, pool=SWE_POOL,
        count=31, currency="USD", seed="se", out=FIXTURES / "software_engineer_austin.json",
        location_label="Austin, Texas, United States", country="us",
    )
    print(f"wrote {n1} analyst and {n2} engineer postings")
