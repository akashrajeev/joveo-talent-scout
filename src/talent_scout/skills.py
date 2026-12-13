"""Skill taxonomy and canonicalisation.

Job ads spell the same skill several ways - "Postgres", "PostgreSQL", "psql" -
and the brief has to count it once per posting. Matching is word-boundary regex
against the description, so "Go" does not match "go to market" and "R" does not
match every word starting with r.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Skill:
    name: str
    variants: tuple[str, ...]
    pattern: re.Pattern


def _build(name: str, variants: tuple[str, ...]) -> Skill:
    # Longest variant first so "node.js" wins over "node".
    ordered = sorted(variants, key=len, reverse=True)
    alternation = "|".join(re.escape(v) for v in ordered)
    pattern = re.compile(rf"(?<![\w+#.])(?:{alternation})(?![\w+#])", re.IGNORECASE)
    return Skill(name=name, variants=variants, pattern=pattern)


# Order matters only for reporting; every skill is matched independently.
TAXONOMY: tuple[Skill, ...] = (
    _build("SQL", ("sql", "t-sql", "pl/sql")),
    _build("Python", ("python", "python3")),
    _build("R", ("r programming", "rstudio", "r language")),
    _build("Excel", ("excel", "advanced excel", "ms excel", "spreadsheets")),
    _build("Power BI", ("power bi", "powerbi", "power-bi")),
    _build("Tableau", ("tableau",)),
    _build("Looker", ("looker", "looker studio", "google data studio")),
    _build("PostgreSQL", ("postgresql", "postgres", "psql")),
    _build("MySQL", ("mysql", "mariadb")),
    _build("Snowflake", ("snowflake",)),
    _build("BigQuery", ("bigquery", "big query")),
    _build("dbt", ("dbt", "data build tool")),
    _build("Airflow", ("airflow", "apache airflow")),
    _build("ETL", ("etl", "elt", "etl pipelines", "data pipelines")),
    _build("Spark", ("spark", "pyspark", "apache spark")),
    _build("Kafka", ("kafka",)),
    _build("pandas", ("pandas", "polars")),
    _build("NumPy", ("numpy",)),
    _build("Statistics", ("statistics", "statistical analysis", "statistical modelling")),
    _build("A/B testing", ("a/b testing", "ab testing", "split testing", "experimentation")),
    _build("Data visualisation", ("data visualisation", "data visualization", "dashboards", "dashboarding")),
    _build("Stakeholder communication", ("stakeholder communication", "stakeholder management", "stakeholder engagement")),
    _build("Machine learning", ("machine learning", "ml models", "scikit-learn")),
    _build("LLM integration", ("llm integration", "langchain", "llm", "rag pipeline", "prompt engineering")),
    _build("Java", ("java",)),
    _build("Go", ("golang", "go lang")),
    _build("JavaScript", ("javascript", "js", "es6")),
    _build("TypeScript", ("typescript", "ts")),
    _build("React", ("react", "react.js", "reactjs")),
    _build("Node.js", ("node.js", "nodejs", "node")),
    _build("Kubernetes", ("kubernetes", "k8s")),
    _build("Docker", ("docker", "containers")),
    _build("AWS", ("aws", "amazon web services")),
    _build("GCP", ("gcp", "google cloud platform", "google cloud")),
    _build("Azure", ("azure",)),
    _build("Git", ("git", "github", "gitlab")),
    _build("CI/CD", ("ci/cd", "cicd", "continuous integration", "continuous delivery")),
    _build("GraphQL", ("graphql",)),
    _build("REST APIs", ("rest api", "rest apis", "restful")),
    _build("Terraform", ("terraform",)),
    _build("dbt Cloud", ("dbt cloud",)),
)

_BY_NAME = {s.name: s for s in TAXONOMY}


def canonicalise(raw: str) -> str | None:
    """Map any spelling onto the taxonomy name, or None if it is not a known skill."""
    text = raw.strip()
    if not text:
        return None
    if text in _BY_NAME:
        return text
    for skill in TAXONOMY:
        if skill.pattern.fullmatch(text):
            return skill.name
    # Unknown but plausible skill: keep it, title-cased, so nothing is silently dropped.
    if 1 <= len(text) <= 40 and re.fullmatch(r"[A-Za-z0-9 .+/#-]+", text):
        return text if any(c.isupper() for c in text) else text.title()
    return None


def extract_skills(text: str) -> list[str]:
    """Every taxonomy skill mentioned in a block of text, deduplicated."""
    found: list[str] = []
    for skill in TAXONOMY:
        if skill.pattern.search(text):
            found.append(skill.name)
    return found


def variants_for(name: str) -> list[str]:
    skill = _BY_NAME.get(name)
    return list(skill.variants) if skill else []
