"""Shared fixtures: an offline, fixture-backed service with a temporary store."""

from __future__ import annotations

import pytest

from talent_scout.config import Settings
from talent_scout.service import ScoutService
from talent_scout.store import JsonFileStore


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        llm_provider="offline",
        jobs_source="fixture",
        min_postings=15,
        max_postings=300,
        batch_size=25,
        # Tests must never pace: the token window would sleep for real.
        tpm_limit=10_000_000,
        max_broaden_retries=2,
        store_path=tmp_path / "store.json",
        review_plan=False,
    )


@pytest.fixture
def service(settings) -> ScoutService:
    return ScoutService(settings, store=JsonFileStore(settings.store_path))


def run_to_completion(service: ScoutService, request: str, answers: dict | None = None, **kwargs):
    """Drive a run through every pause, answering as a user would."""
    view = service.start(request, **kwargs)
    seen = []
    while view.awaiting:
        payload = view.interrupt
        seen.append(payload)
        if payload["type"] == "clarification":
            resume = {
                "answers": {
                    q["id"]: (answers or {}).get(q["id"], q["default_if_unanswered"]) for q in payload["questions"]
                }
            }
        else:
            resume = {"approved": True}
        view = service.resume(view.thread_id, resume)
    return view, seen
