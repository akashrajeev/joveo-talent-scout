"""The model-failure paths: retries, fallback model, and graceful degradation."""

from __future__ import annotations

from dataclasses import replace

import pytest

from talent_scout.llm import ScoutLLM, StructuredOutputError
from talent_scout.models import BriefNarrative, ModelRetry
from talent_scout.service import ScoutService
from talent_scout.store import JsonFileStore

from conftest import run_to_completion


def _llm_settings(settings):
    return replace(
        settings,
        llm_provider="openai",
        llm_model="primary-model",
        llm_fallback_provider="google",
        llm_fallback_model="fallback-model",
        llm_attempts_per_model=2,
    )


def test_every_attempt_is_tried_then_it_gives_up(monkeypatch, settings):
    calls: list[str] = []

    def always_bad(model, schema, messages):
        calls.append("call")
        raise ValueError("unparseable output")

    monkeypatch.setattr(ScoutLLM, "_invoke_structured", staticmethod(always_bad))
    monkeypatch.setattr(ScoutLLM, "primary", property(lambda self: object()))
    monkeypatch.setattr(ScoutLLM, "fallback", property(lambda self: object()))

    llm = ScoutLLM(_llm_settings(settings))
    with pytest.raises(StructuredOutputError) as excinfo:
        llm.structured(BriefNarrative, "system", "user", stage="narrative")

    assert len(calls) == 4  # two attempts on the primary, two on the fallback
    assert [r.provider for r in excinfo.value.retries] == ["openai", "openai", "google", "google"]
    assert {r.stage for r in excinfo.value.retries} == {"narrative"}


def test_a_retry_that_succeeds_is_still_reported(monkeypatch, settings):
    attempts = {"count": 0}

    def bad_then_good(model, schema, messages):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise ValueError("first reply was not JSON")
        return schema(summary="Recovered on the second attempt.")

    monkeypatch.setattr(ScoutLLM, "_invoke_structured", staticmethod(bad_then_good))
    monkeypatch.setattr(ScoutLLM, "primary", property(lambda self: object()))
    monkeypatch.setattr(ScoutLLM, "fallback", property(lambda self: object()))

    llm = ScoutLLM(_llm_settings(settings))
    result = llm.structured(BriefNarrative, "system", "user", stage="narrative")

    assert result.value.summary.startswith("Recovered")
    assert len(result.retries) == 1
    assert result.retries[0].attempt == 1


def test_model_failure_degrades_to_rules_and_the_brief_says_so(monkeypatch, settings):
    """If the provider is unreachable the run still finishes, and the notes admit why."""
    retry = ModelRetry(stage="intake", provider="openai", model="primary-model", attempt=1, error="quota exceeded")

    def broken(model, schema, messages):
        raise StructuredOutputError("no parseable output", [retry])

    monkeypatch.setattr(ScoutLLM, "_invoke_structured", staticmethod(broken))
    monkeypatch.setattr(ScoutLLM, "primary", property(lambda self: object()))
    monkeypatch.setattr(ScoutLLM, "fallback", property(lambda self: object()))

    llm_settings = _llm_settings(settings)
    service = ScoutService(llm_settings, store=JsonFileStore(llm_settings.store_path))
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")

    assert view.brief is not None
    assert view.brief.insights
    assert any("deterministic fallback used" in note for note in view.brief.run_notes.assumptions)
    # The failed attempts themselves are kept, not just a count of them.
    recorded = view.brief.run_notes.model_retries
    assert recorded and recorded[0].stage == "intake"
    assert {"provider", "model", "attempt", "error"} <= set(recorded[0].model_dump())
