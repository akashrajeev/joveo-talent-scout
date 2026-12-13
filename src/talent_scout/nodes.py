"""The graph's nodes. Each one does a single step and returns only what it changed.

Reading order matches the brief's flow: intake, clarify (the first pause), plan,
plan review (the second pause), fetch (tool calling), assess (routing), broaden
(the retry loop), analyse (batched, fanned out with Send), write the brief.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.runtime import Runtime
from langgraph.types import Send, interrupt

from . import analysis as analysis_mod
from .brain import Brain
from .brief import compose_brief
from .config import Settings
from .insights import build_insight_specs, decide_outlook
from .models import (
    BatchSignals,
    ClarifyingQuestion,
    Currency,
    Posting,
    QA,
    RunNotes,
    ScoutState,
    SearchPlan,
)
from .ratelimit import estimate_tokens
from .store import load_preferences, save_preferences
from .tools import fetch_job_postings, take_tool_results

MAX_TOOL_TURNS = 2
MAX_PLAN_TITLES = 6
PLAN_BOUNDS = {"days_back": (1, 365), "target_postings": (5, 300)}


def debug(message: str) -> None:
    """Progress lines on stderr when SCOUT_DEBUG is set. Never used for results."""
    if os.getenv("SCOUT_DEBUG"):
        print(f"[scout] {message}", file=sys.stderr, flush=True)

SCOUT_SYSTEM = """You are a talent market research agent. You gather real job postings \
for a role and location using the fetch_job_postings tool, then the run continues to analysis.

Rules:
- Call fetch_job_postings with the titles and location in the search plan.
- You may call it more than once in a turn, for example once per title variant.
- Do not call it more than three times in total, and do not invent postings.
- When you have enough postings, reply with a short sentence and no tool calls."""


def _answers_from_resume(value: Any, questions: list[ClarifyingQuestion]) -> dict[str, str]:
    """Accept the several shapes a resume value can take and return id -> answer."""
    if isinstance(value, str):
        return {questions[0].id: value} if questions else {}
    if isinstance(value, dict):
        nested = value.get("answers")
        if isinstance(nested, dict):
            return {str(k): str(v) for k, v in nested.items()}
        known = {q.id for q in questions}
        direct = {str(k): str(v) for k, v in value.items() if k in known}
        if direct:
            return direct
        by_text = {q.question: q.id for q in questions}
        return {by_text[k]: str(v) for k, v in value.items() if k in by_text}
    if isinstance(value, list):
        return {q.id: str(v) for q, v in zip(questions, value, strict=False)}
    return {}


def _bounded_plan_edit(edited: dict[str, Any], plan: SearchPlan) -> SearchPlan | None:
    """Apply a user's edits to the plan, inside bounds the search can survive.

    The edit arrives from a browser form or an answers file, so it is checked here
    rather than trusted: an unbounded title list would be pasted into the next
    prompt, and an unbounded date window would be sent to the jobs API. Values
    outside the bounds are clamped; a value that is not a valid plan at all
    returns None and the caller keeps the plan it had.
    """
    merged = plan.model_dump()
    titles = edited.get("titles")
    if isinstance(titles, list):
        cleaned = [str(title).strip() for title in titles if str(title).strip()]
        if cleaned:
            merged["titles"] = cleaned[:MAX_PLAN_TITLES]
    location = edited.get("location")
    if isinstance(location, str) and location.strip():
        merged["location"] = location.strip()[:120]
    for key, (low, high) in PLAN_BOUNDS.items():
        value = edited.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            merged[key] = max(low, min(int(value), high))
    country = edited.get("country_code")
    if isinstance(country, str) and re.fullmatch(r"[A-Za-z]{2}", country.strip()):
        merged["country_code"] = country.strip().lower()
    try:
        return SearchPlan.model_validate(merged)
    except Exception:
        return None


class Nodes:
    def __init__(self, settings: Settings, brain: Brain, store):
        self.settings = settings
        self.brain = brain
        self.store = store

    # -- helpers -----------------------------------------------------------
    def _notes_from_brain(self) -> dict:
        retries = self.brain.drain_retries()
        notes = self.brain.drain_degradations()
        notes += [f"pacing: {line}" for line in self.brain.drain_pacing()]
        out: dict[str, Any] = {}
        if retries:
            out["model_retries"] = retries
        if notes:
            out["assumptions"] = notes
        return out

    def _merge(self, base: dict, extra: dict) -> dict:
        base.update(extra)
        return base

    @staticmethod
    def _call_jobs_tool(args: dict, errors: list[str]) -> str:
        """Run the jobs tool, returning a result the model can read either way.

        A model can send an argument the tool cannot accept (``"limit": "lots"``).
        Letting that raise would end a run that has already planned its search, so
        the rejection goes back to the model as the tool result - it gets another
        turn to correct itself - and into the run notes.
        """
        try:
            return fetch_job_postings.invoke(args)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"[:200]
            errors.append(f"tool call rejected: {message}")
            return json.dumps({"error": message, "postings": [], "count": 0})

    # -- 1. intake ---------------------------------------------------------
    def intake(self, state: ScoutState, runtime: Runtime) -> dict:
        debug("intake: parsing request")
        store = getattr(runtime, "store", None) or self.store
        user_id = state.get("user_id", "local")
        prefs = load_preferences(store, user_id)

        result = self.brain.parse_request(state["request_text"], prefs)
        request = result.request
        assumptions: list[str] = []
        used: dict[str, Any] = {}

        if not request.location.strip() and prefs.get("default_location"):
            request.location = prefs["default_location"]
            assumptions.append(f"no location in the request; used remembered location '{request.location}'")
            used["default_location"] = request.location
        if request.currency is None and prefs.get("currency"):
            try:
                request.currency = Currency(prefs["currency"])
                assumptions.append(f"no currency in the request; used remembered currency {request.currency.value}")
                used["currency"] = request.currency.value
            except ValueError:
                pass
        if request.currency is None:
            request.currency = Currency.USD

        questions = result.questions if not request.is_clear else []
        if not questions:
            # Nothing will be asked, so carry the intake's own notes into the run notes now.
            assumptions = list(request.ambiguity_notes) + assumptions
        out: dict[str, Any] = {
            "request": request,
            "questions": questions,
            "questions_asked": [],
            "answers_given": [],
            "preferences": used,
            "assumptions": assumptions,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "status": "awaiting_clarification" if questions else "planning",
            "messages": [HumanMessage(content=state["request_text"])],
        }
        return self._merge(out, self._notes_from_brain())

    def route_after_intake(self, state: ScoutState) -> str:
        return "clarify" if state.get("questions") else "plan"

    # -- 2. clarify (pause 1) ---------------------------------------------
    def clarify(self, state: ScoutState) -> dict:
        debug("clarify: pausing for questions")
        questions = state.get("questions", [])
        request = state["request"]
        payload = {
            "type": "clarification",
            "request_summary": f"{request.role_title} in {request.location or 'unspecified location'}",
            "questions": [q.model_dump(mode="json") for q in questions],
        }
        answers = interrupt(payload)
        answer_map = _answers_from_resume(answers, questions)

        qa_list = [
            QA(id=q.id, question=q.question, answer=answer_map.get(q.id, "").strip()) for q in questions
        ]
        updated = self.brain.apply_answers(request, qa_list, questions)
        # Only the notes this step added; intake's notes were recorded already.
        assumptions = [n for n in updated.ambiguity_notes if n not in request.ambiguity_notes]

        out: dict[str, Any] = {
            "request": updated,
            "questions_asked": qa_list,
            "answers_given": qa_list,
            "questions": [],
            "status": "planning",
        }
        if assumptions:
            out["assumptions"] = assumptions
        return self._merge(out, self._notes_from_brain())

    # -- 3. plan -----------------------------------------------------------
    def plan(self, state: ScoutState) -> dict:
        debug("plan: drafting search plan")
        request = state["request"]
        feedback = state.get("plan_feedback") or None
        plan = self.brain.plan(request, broaden_level=0, feedback=feedback)
        out: dict[str, Any] = {"plan": plan, "status": "awaiting_plan" if state.get("review_plan") else "fetching"}
        return self._merge(out, self._notes_from_brain())

    # -- 4. plan review (pause 2) -----------------------------------------
    def plan_review(self, state: ScoutState) -> dict:
        plan = state["plan"]
        payload = {
            "type": "plan_review",
            "plan": plan.model_dump(mode="json"),
            "summary": (
                f"{len(plan.titles)} title variants, {plan.location}, last {plan.days_back} days, "
                f"target {plan.target_postings} postings"
            ),
        }
        decision = interrupt(payload)
        decision = decision if isinstance(decision, dict) else {"approved": bool(decision)}
        approved = bool(decision.get("approved", True))
        feedback = str(decision.get("feedback") or "").strip()

        updated = plan
        edited = decision.get("plan")
        if isinstance(edited, dict) and edited:
            updated = _bounded_plan_edit(edited, plan) or plan
        out: dict[str, Any] = {
            "plan": updated,
            "plan_approved": approved,
            "plan_feedback": feedback,
            "plan_revisions": state.get("plan_revisions", 0) + (0 if approved else 1),
            "status": "fetching" if approved else "revising_plan",
        }
        return out

    def route_after_plan_review(self, state: ScoutState) -> str:
        if state.get("plan_approved", True):
            return "fetch"
        if state.get("plan_revisions", 0) >= 2:
            # Two revisions is enough: proceed rather than loop on the user.
            return "fetch"
        return "plan"

    # -- 5. fetch (tool calling) ------------------------------------------
    def fetch(self, state: ScoutState) -> dict:
        debug("fetch: calling the jobs tool")
        plan = state["plan"]
        existing = state.get("postings", [])
        errors: list[str] = []

        # The model needs its role and its rules on every fetch turn. Intake always
        # leaves a HumanMessage in state, so the list is never empty: the guard is
        # for the system prompt itself, not for the list.
        messages: list[Any] = list(state.get("messages", []))
        if not any(isinstance(message, SystemMessage) and message.content == SCOUT_SYSTEM for message in messages):
            messages = [SystemMessage(content=SCOUT_SYSTEM), *messages]
        messages.append(
            SystemMessage(
                content=(
                    "Search plan: titles "
                    + ", ".join(plan.titles)
                    + f"; location {plan.location}; country {plan.country_code}; "
                    f"last {plan.days_back} days; target {plan.target_postings} postings."
                )
            )
        )

        collected: list[Posting] = []
        reports: list[dict] = []
        new_messages: list[Any] = []
        for turn in range(MAX_TOOL_TURNS):
            reply = self.brain.decide(messages, plan, turn)
            new_messages.append(reply)
            if not reply.tool_calls:
                break
            tool_messages: list[ToolMessage] = []
            for call in reply.tool_calls:
                args = call.get("args") or {}
                result = self._call_jobs_tool(args, errors)
                tool_messages.append(
                    ToolMessage(content=result, tool_call_id=call.get("id", ""), name="fetch_job_postings")
                )
                try:
                    parsed = json.loads(result)
                except json.JSONDecodeError:
                    errors.append("tool returned non-JSON output")
                    continue
                if parsed.get("error"):
                    errors.append(f"jobs API: {parsed['error']}")
                if parsed.get("sources"):
                    reports.append(parsed["sources"])
                collected.extend(take_tool_results())
            new_messages.extend(tool_messages)
            messages = messages + [reply] + tool_messages

        seen: dict[tuple[str, str, str], Posting] = {}
        duplicates = 0
        # The run targets at most ``fetch_limit`` postings, so a chatty tool-calling
        # turn cannot quietly turn a 15-posting brief into a 60-posting one.
        cap = max(1, self.settings.fetch_limit)
        for posting in (existing + collected)[:cap]:
            key = posting.dedupe_key()
            if key in seen:
                duplicates += 1
                continue
            seen[key] = posting

        merged_report = dict(state.get("source_report") or {})
        for report in reports:
            served = dict(merged_report.get("served") or {})
            for name, count in (report.get("served") or {}).items():
                served[name] = max(served.get(name, 0), int(count))
            merged_report["served"] = served
            skipped = dict(merged_report.get("skipped") or {})
            skipped.update(report.get("skipped") or {})
            merged_report["skipped"] = skipped
            merged_report["cache_hits"] = int(merged_report.get("cache_hits", 0)) + int(report.get("cache_hits", 0))
            merged_report["remote_first"] = bool(report.get("remote_first"))

        out: dict[str, Any] = {
            "postings": list(seen.values()),
            "source_report": merged_report,
            "fetch_attempts": state.get("fetch_attempts", 0) + 1,
            "duplicates_removed": state.get("duplicates_removed", 0) + duplicates,
            "messages": new_messages,
            "status": "assessing",
        }
        if errors:
            out["fetch_errors"] = list(state.get("fetch_errors", [])) + errors
        return self._merge(out, self._notes_from_brain())

    # -- 6. assess (routing decision) -------------------------------------
    def assess(self, state: ScoutState) -> dict:
        return {"status": "broadening" if self._needs_broadening(state) else "analysing"}

    def _needs_broadening(self, state: ScoutState) -> bool:
        postings = state.get("postings", [])
        attempts = state.get("fetch_attempts", 1)
        if len(postings) >= self.settings.min_postings:
            return False
        return attempts < 1 + self.settings.max_broaden_retries

    def route_after_assess(self, state: ScoutState) -> str:
        return "broaden" if self._needs_broadening(state) else "fan_out"

    def broaden(self, state: ScoutState) -> dict:
        level = len(state.get("broaden_notes", [])) + 1
        request = state["request"]
        previous = state["plan"]
        plan = self.brain.plan(request, broaden_level=level)
        note = (
            f"attempt {level}: {len(state.get('postings', []))} postings after the last fetch, so the search "
            f"widened to {plan.days_back} days, {len(plan.titles)} title variants, location '{plan.location}' "
            f"(was '{previous.location}', {previous.days_back} days)"
        )
        out: dict[str, Any] = {
            "plan": plan,
            "broaden_notes": list(state.get("broaden_notes", [])) + [note],
            "status": "fetching",
        }
        return self._merge(out, self._notes_from_brain())

    # -- 7. analysis (Send fan-out) ---------------------------------------
    def fan_out(self, state: ScoutState) -> dict:
        """No work here: the conditional edge below turns the batches into Sends."""
        return {}

    def batches(self, postings: list[Posting]) -> list[list[Posting]]:
        """Group postings so each batch fits the provider's per-minute token cap.

        Two limits apply: the posting count cap, and an estimated-token budget. The
        token budget is what keeps a free Groq tier (8k tokens/minute) from
        rejecting a call; the count cap keeps a batch reviewable. A big corpus
        becomes more, smaller batches - never fewer postings analysed.
        """
        budget = max(500, self.settings.batch_token_budget)
        cap = max(1, self.settings.batch_size)
        batches: list[list[Posting]] = []
        current: list[Posting] = []
        used = 0
        for posting in postings:
            cost = estimate_tokens(f"{posting.title} {posting.company} {posting.description[:900]}") + 12
            if current and (used + cost > budget or len(current) >= cap):
                batches.append(current)
                current, used = [], 0
            current.append(posting)
            used += cost
        if current:
            batches.append(current)
        return batches

    def route_batches(self, state: ScoutState):
        batches = self.batches(state.get("postings", []))
        if len(batches) <= 1:
            return "analyse_inline"
        return [
            Send("analyse_batch", {"batch_index": index, "postings": batch})
            for index, batch in enumerate(batches)
        ]

    def analyse_inline(self, state: ScoutState) -> dict:
        debug(f"analyse_inline: {len(state.get('postings', []))} postings")
        postings = state.get("postings", [])
        signals = self.brain.batch_signals(postings, 0)
        return self._merge({"batch_results": [signals]}, self._notes_from_brain())

    def analyse_batch(self, payload: dict) -> dict:
        debug(f"analyse_batch {payload.get('batch_index')}: {len(payload.get('postings', []))} postings")
        signals = self.brain.batch_signals(payload["postings"], payload.get("batch_index", 0))
        return self._merge({"batch_results": [signals]}, self._notes_from_brain())

    # -- 8. write the brief ------------------------------------------------
    def write_brief(self, state: ScoutState, runtime: Runtime) -> dict:
        debug("write_brief: composing the brief")
        store = getattr(runtime, "store", None) or self.store
        user_id = state.get("user_id", "local")
        request = state["request"]
        postings = state.get("postings", [])
        batch_results: list[BatchSignals] = state.get("batch_results", [])
        currency = request.currency or Currency.USD

        extraction = "model" if self.brain.mode == "model" else "offline-rules"
        if self.brain.mode == "model" and any(
            "offline rules" in (batch.notes or []) for batch in batch_results
        ):
            extraction = "mixed"

        analysis = analysis_mod.analyse(
            postings, batch_results, currency, extraction=extraction
        )
        specs = build_insight_specs(analysis, request)
        outlook = decide_outlook(analysis)
        narrative = self.brain.narrative(analysis, request, outlook, specs)

        # Drain retries/degradations produced by the narrative call before writing notes,
        # so a model retry at the very last step still appears in the brief.
        late = self._notes_from_brain()
        assumptions = list(state.get("assumptions", [])) + list(late.get("assumptions", []))
        if analysis.postings_analysed < self.settings.min_postings:
            assumptions.append(
                f"only {analysis.postings_analysed} postings were found after "
                f"{state.get('fetch_attempts', 1)} fetch attempt(s) and "
                f"{len(state.get('broaden_notes', []))} broaden retry(ies); the brief continues on thin "
                "evidence and says so rather than widening further"
            )

        started = state.get("started_at")
        duration = None
        if started:
            try:
                duration = (datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds()
            except ValueError:
                duration = None

        preferences_saved = save_preferences(
            store,
            user_id,
            {
                "currency": currency.value,
                "default_location": request.location,
                "last_role": request.role_title,
                "last_run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "run_count": int(load_preferences(store, user_id).get("run_count", 0)) + 1,
            },
        )

        notes = RunNotes(
            source_mode=self.settings.jobs_source,
            sources=state.get("source_report") or {},
            llm_provider=self.brain.mode,
            llm_model=self.settings.llm_model if self.brain.mode == "model" else "deterministic-offline",
            questions_asked=state.get("questions_asked", []),
            answers_given=state.get("answers_given", []),
            postings_fetched=len(postings) + state.get("duplicates_removed", 0),
            postings_after_dedupe=len(postings),
            duplicates_removed=state.get("duplicates_removed", 0),
            batches=len(batch_results),
            batch_routing=[
                f"batch {batch.batch_index}: {batch.model}" for batch in batch_results if batch.model
            ],
            fetch_attempts=state.get("fetch_attempts", 0),
            broaden_notes=state.get("broaden_notes", []),
            assumptions=assumptions,
            api_errors=state.get("fetch_errors", []),
            model_retries=list(state.get("model_retries", [])) + list(late.get("model_retries", [])),
            preferences_used=state.get("preferences", {}),
            preferences_saved={
                k: v for k, v in preferences_saved.items() if k in {"currency", "default_location", "run_count"}
            },
            plan=state.get("plan"),
            duration_seconds=round(duration, 2) if duration is not None else None,
        )

        brief = compose_brief(analysis, request, narrative, notes, specs=specs, outlook=outlook)
        out: dict[str, Any] = {
            "analysis": analysis,
            "brief": brief,
            "status": "complete",
        }
        return self._merge(out, late)
