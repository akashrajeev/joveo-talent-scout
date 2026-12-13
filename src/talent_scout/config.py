"""Runtime settings, loaded once from the environment (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is a declared dependency, but keep the import soft for tests
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - dotenv missing
    pass


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _str(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


@dataclass(frozen=True)
class Settings:
    """Everything the agent needs to run. One place to see every knob."""

    llm_provider: str = "offline"
    llm_model: str = "gpt-4o-mini"
    llm_fallback_provider: str = ""
    llm_fallback_model: str = ""
    llm_temperature: float = 0.0
    llm_attempts_per_model: int = 2

    jobs_source: str = "fixture"
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    adzuna_country: str = "in"

    min_postings: int = 15
    max_postings: int = 300
    batch_size: int = 25
    max_broaden_retries: int = 2
    fetch_timeout_seconds: int = 20

    store_path: Path = field(default_factory=lambda: Path(".data/store.json"))
    review_plan: bool = False

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        base = dict(
            llm_provider=_str("LLM_PROVIDER", "offline").lower(),
            llm_model=_str("LLM_MODEL", "gpt-4o-mini"),
            llm_fallback_provider=_str("LLM_FALLBACK_PROVIDER").lower(),
            llm_fallback_model=_str("LLM_FALLBACK_MODEL"),
            jobs_source=_str("JOBS_SOURCE", "fixture").lower(),
            adzuna_app_id=_str("ADZUNA_APP_ID"),
            adzuna_app_key=_str("ADZUNA_APP_KEY"),
            adzuna_country=_str("ADZUNA_COUNTRY", "in"),
            min_postings=_int("MIN_POSTINGS", 15),
            max_postings=_int("MAX_POSTINGS", 300),
            batch_size=_int("BATCH_SIZE", 25),
            max_broaden_retries=_int("MAX_BROADEN_RETRIES", 2),
            fetch_timeout_seconds=_int("FETCH_TIMEOUT_SECONDS", 20),
            store_path=Path(_str("SCOUT_STORE_PATH", ".data/store.json")),
        )
        base.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**base)

    @property
    def offline(self) -> bool:
        return self.llm_provider == "offline"

    def describe(self) -> dict:
        """Safe-to-log view of the settings. Never includes keys."""
        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model if not self.offline else "deterministic-offline",
            "llm_fallback": f"{self.llm_fallback_provider}:{self.llm_fallback_model}"
            if self.llm_fallback_provider
            else None,
            "jobs_source": self.jobs_source,
            "min_postings": self.min_postings,
            "batch_size": self.batch_size,
            "max_broaden_retries": self.max_broaden_retries,
        }
