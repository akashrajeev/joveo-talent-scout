"""End-to-end tests of the graph: routing, both pauses, batching, failure paths."""

from __future__ import annotations

from datetime import date, timedelta

from talent_scout.models import Currency, Posting
from talent_scout.service import ScoutService
from talent_scout.sources import JobsAPIError
from talent_scout.store import JsonFileStore

from conftest import run_to_completion


def test_clear_request_goes_straight_through(service):
    view, interrupts = run_to_completion(service, "Data Analyst, Bangalore")
    assert interrupts == []
    assert view.brief is not None
    brief = view.brief
    assert brief.postings_analysed > 0
    assert brief.insights and all(i.confidence for i in brief.insights)
    assert brief.hiring_outlook.outlook is not None
    assert brief.run_notes.questions_asked == []
    assert brief.summary


def test_ambiguous_request_pauses_then_resumes_on_the_same_thread(service):
    view = service.start("Engineer, Texas")
    assert view.awaiting
    assert view.interrupt["type"] == "clarification"
    assert 1 <= len(view.interrupt["questions"]) <= 3
    thread = view.thread_id

    view = service.resume(
        thread,
        {"answers": {"role_discipline": "Software engineer", "location_scope": "Austin"}},
    )
    assert view.thread_id == thread
    assert view.brief is not None
    assert view.brief.role_title == "Software Engineer"
    assert "Austin" in view.brief.location
    assert len(view.brief.run_notes.answers_given) == 2


def test_plan_review_pause_accepts_edits(settings):
    from dataclasses import replace

    review_settings = replace(settings, review_plan=True)
    service = ScoutService(review_settings, store=JsonFileStore(review_settings.store_path))
    view = service.start("Data Analyst, Bangalore", review_plan=True)
    assert view.awaiting and view.interrupt["type"] == "plan_review"
    plan = view.interrupt["plan"]

    edited = {
        "titles": ["Data Analyst", "Business Intelligence Analyst"],
        "location": plan["location"],
        "days_back": 45,
        "target_postings": 40,
        "country_code": plan["country_code"],
    }
    view = service.resume(view.thread_id, {"approved": True, "plan": edited})
    assert view.brief is not None
    assert view.brief.run_notes.plan.titles == ["Data Analyst", "Business Intelligence Analyst"]
    assert view.brief.run_notes.plan.days_back == 45


def test_plan_review_can_be_revised_and_is_capped(settings):
    from dataclasses import replace

    review_settings = replace(settings, review_plan=True)
    service = ScoutService(review_settings, store=JsonFileStore(review_settings.store_path))
    view = service.start("Data Analyst, Bangalore", review_plan=True)
    seen = 0
    while view.awaiting and view.interrupt["type"] == "plan_review" and seen < 5:
        seen += 1
        view = service.resume(view.thread_id, {"approved": False, "feedback": "add data engineer roles"})
    assert seen == 2, "the agent should stop asking after two revisions"
    assert view.brief is not None


class _StubSource:
    name = "stub"

    def __init__(self, postings=None, error=None):
        self._postings = postings or []
        self._error = error

    def search(self, *, query, location, country_code, days_back, limit):
        if self._error:
            raise JobsAPIError(self._error, status=503, retryable=True)
        return list(self._postings)


def _postings(count: int) -> list[Posting]:
    today = date.today()
    out = []
    for index in range(count):
        out.append(
            Posting(
                id=f"p{index}",
                title="Data Analyst",
                company=f"Employer {index}",
                location="Bangalore, Karnataka",
                description="SQL, Python and Power BI. Pay: Rs 60,000 - Rs 90,000 per month.",
                created_at=today - timedelta(days=index % 20),
                salary_currency=Currency.INR,
            )
        )
    return out


def test_large_corpus_is_batched_with_send_api(settings):
    from dataclasses import replace

    settings = replace(settings, fetch_limit=240)  # lift the run cap so 240 survive
    service = ScoutService(settings, store=JsonFileStore(settings.store_path))
    service.source = lambda: _StubSource(_postings(240))
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")
    assert view.brief is not None
    assert view.brief.postings_analysed == 240
    # 240 postings at batch_size 25 -> 10 parallel batches
    assert view.brief.run_notes.batches == 10


def test_api_failure_does_not_crash_the_run(settings):
    service = ScoutService(settings, store=JsonFileStore(settings.store_path))
    service.source = lambda: _StubSource(error="rate limited")
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")
    assert view.brief is not None
    assert view.brief.postings_analysed == 0
    assert view.brief.run_notes.api_errors
    assert any("rate limited" in e for e in view.brief.run_notes.api_errors)
    assert view.brief.insights[0].confidence.value == "Low"


def test_too_few_postings_widens_twice_then_says_so(settings):
    service = ScoutService(settings, store=JsonFileStore(settings.store_path))
    service.source = lambda: _StubSource(_postings(4))
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")
    brief = view.brief
    assert brief is not None
    assert brief.run_notes.fetch_attempts == 3  # first fetch + two retries
    assert len(brief.run_notes.broaden_notes) == 2
    assert any("only 4 postings" in note for note in brief.run_notes.assumptions)


def test_remembered_location_changes_the_next_run(settings):
    store = JsonFileStore(settings.store_path)
    service = ScoutService(settings, store=store)
    first, _ = run_to_completion(service, "Data Analyst, Bangalore")
    assert first.brief is not None
    assert first.brief.run_notes.preferences_saved["default_location"].startswith("Bangalore")

    second, _ = run_to_completion(service, "Data Analyst")
    assert second.brief is not None
    assert second.brief.location.startswith("Bangalore")
    assert any("remembered location" in note for note in second.brief.run_notes.assumptions)
    assert second.brief.run_notes.preferences_saved["run_count"] == 2


def test_batches_are_sized_by_tokens_not_just_count(settings):
    """Long descriptions split into more batches instead of overflowing the token cap."""
    from dataclasses import replace

    tight = replace(settings, batch_token_budget=800, batch_size=25, fetch_limit=50)
    service = ScoutService(tight, store=JsonFileStore(tight.store_path))
    long_description = "We need SQL, Python, Power BI and stakeholder communication. " * 40  # ~600 words
    postings = [
        Posting(
            id=f"long{i}",
            title="Data Analyst",
            company=f"Employer {i}",
            location="Bangalore, Karnataka",
            description=long_description,
            salary_currency=Currency.INR,
        )
        for i in range(12)
    ]
    service.source = lambda: _StubSource(postings)
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")
    assert view.brief is not None
    assert view.brief.postings_analysed == 12
    assert view.brief.run_notes.batches >= 2, "token budget should force more, smaller batches"

    generous = replace(settings, batch_token_budget=50_000, batch_size=25, fetch_limit=50)
    wide = ScoutService(generous, store=JsonFileStore(generous.store_path))
    wide.source = lambda: _StubSource(postings)
    view_wide, _ = run_to_completion(wide, "Data Analyst, Bangalore")
    assert view_wide.brief.run_notes.batches == 1, "a generous budget should keep one batch"


def test_each_run_gets_its_own_graph(service):
    """A run owns its graph, so one run's retries and waits cannot land in another's notes."""
    first = service.start("Data Analyst, Bangalore")
    second = service.start("Data Analyst, Bangalore")

    assert first.thread_id != second.thread_id
    assert service._runs[first.thread_id] is not service._runs[second.thread_id]
    # Each thread still resolves to its own graph, so both can be resumed.
    assert service._find(first.thread_id)[0] is service._runs[first.thread_id]
    assert service._find(second.thread_id)[0] is service._runs[second.thread_id]


def test_a_rejected_tool_call_does_not_end_the_run(settings, monkeypatch):
    """A model that sends an argument the tool cannot accept gets an error back, not a crash."""
    from langchain_core.messages import AIMessage

    from talent_scout.brain import Brain

    def decide(self, messages, plan, turn):
        if turn == 0:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "fetch_job_postings",
                        "args": {"query": "Data Analyst", "location": "Bangalore", "limit": "lots"},
                        "id": "call_bad",
                        "type": "tool_call",
                    }
                ],
            )
        return AIMessage(content="Enough postings collected.")

    monkeypatch.setattr(Brain, "decide", decide)
    service = ScoutService(settings, store=JsonFileStore(settings.store_path))
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")

    assert view.brief is not None
    assert any("tool call rejected" in error for error in view.brief.run_notes.api_errors)


def test_a_source_that_raises_is_recorded_not_fatal(settings):
    class _ExplodingSource:
        name = "exploding"

        def search(self, *, query, location, country_code, days_back, limit):
            raise RuntimeError("upstream board exploded")

    service = ScoutService(settings, store=JsonFileStore(settings.store_path))
    service.source = lambda: _ExplodingSource()
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")

    assert view.brief is not None
    assert any("upstream board exploded" in error for error in view.brief.run_notes.api_errors)


def test_an_edited_plan_is_clamped_to_bounds_the_search_can_survive(settings):
    from dataclasses import replace

    from talent_scout.models import SearchPlan
    from talent_scout.nodes import MAX_PLAN_TITLES, _bounded_plan_edit

    base = SearchPlan(titles=["Data Analyst"], location="Bangalore, Karnataka, India", country_code="in")
    clamped = _bounded_plan_edit(
        {
            "titles": [f"Title {index}" for index in range(40)],
            "days_back": 99_999,
            "target_postings": 100_000,
            "country_code": "IN",
        },
        base,
    )
    assert clamped is not None
    assert len(clamped.titles) == MAX_PLAN_TITLES
    assert clamped.days_back == 365
    assert clamped.target_postings == 300
    assert clamped.country_code == "in"
    # An edit that is not a plan at all keeps the plan the agent had.
    assert _bounded_plan_edit({"titles": "not a list"}, base).titles == ["Data Analyst"]

    review_settings = replace(settings, review_plan=True)
    service = ScoutService(review_settings, store=JsonFileStore(review_settings.store_path))
    view = service.start("Data Analyst, Bangalore", review_plan=True)
    view = service.resume(
        view.thread_id,
        {
            "approved": True,
            "plan": {"titles": ["Data Analyst"], "days_back": 99_999, "target_postings": 100_000},
        },
    )
    plan = view.brief.run_notes.plan
    assert plan.days_back == 365 and plan.target_postings == 300
    assert plan.titles == ["Data Analyst"]


def test_the_fetch_turn_sends_its_system_prompt_to_the_model(settings, monkeypatch):
    """SCOUT_SYSTEM used to be dead code: intake's HumanMessage made the old guard false every time."""
    from dataclasses import replace

    from langchain_core.messages import AIMessage, SystemMessage

    from talent_scout.llm import ScoutLLM
    from talent_scout.nodes import SCOUT_SYSTEM

    seen: list[list] = []

    class _BoundModel:
        def invoke(self, messages):
            seen.append(list(messages))
            return AIMessage(content="Enough postings collected.")

    model_settings = replace(settings, llm_provider="groq", llm_model="test-model")
    monkeypatch.setattr(ScoutLLM, "bind_tools", lambda self, tools: _BoundModel())
    service = ScoutService(model_settings, store=JsonFileStore(model_settings.store_path))
    view, _ = run_to_completion(service, "Data Analyst, Bangalore")

    assert seen, "the model path was never exercised"
    system_prompts = [message.content for message in seen[0] if isinstance(message, SystemMessage)]
    assert SCOUT_SYSTEM in system_prompts
    assert system_prompts.count(SCOUT_SYSTEM) == 1
    assert view.brief is not None
