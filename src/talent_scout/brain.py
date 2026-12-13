"""One interface for every model-shaped decision, with an offline implementation.

Nodes never talk to a provider directly. They call the brain, which either asks
the model for structured output or falls back to the deterministic rules in
``offline.py``. Two consequences worth knowing:

* If a provider is down, misconfigured, or returns junk on every attempt, the run
  still finishes. The degradation is recorded and shows up in the brief's run
  notes, so the output never silently looks model-quality when it is not.
* Every model retry is kept, including retries that then succeeded.
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

from . import offline
from .config import Settings
from .llm import ModelUnavailable, ScoutLLM, StructuredOutputError
from .models import (
    BriefNarrative,
    BatchSignals,
    ClarifyingQuestion,
    HiringRequest,
    IntakeResult,
    MarketAnalysis,
    ModelRetry,
    OutlookDecision,
    Posting,
    QA,
    SearchPlan,
)
from .prompts import (
    APPLY_ANSWERS_SYSTEM,
    INTAKE_SYSTEM,
    NARRATIVE_SYSTEM,
    PLAN_SYSTEM,
    SIGNALS_SYSTEM,
)
from .tools import JOBS_TOOLS


class Brain:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.llm: ScoutLLM | None = None if settings.offline else ScoutLLM(settings)
        self.retries: list[ModelRetry] = []
        self.degradations: list[str] = []

    # -- bookkeeping -------------------------------------------------------
    @property
    def mode(self) -> str:
        return "offline-rules" if self.llm is None else "model"

    def drain_retries(self) -> list[ModelRetry]:
        out, self.retries = self.retries, []
        return out

    def drain_degradations(self) -> list[str]:
        out, self.degradations = self.degradations, []
        return out

    def drain_pacing(self) -> list[str]:
        if self.llm is None:
            return []
        return self.llm.drain_pacing()

    def _note_degradation(self, stage: str, reason: str) -> None:
        message = f"{stage}: {reason}; deterministic fallback used"
        if message not in self.degradations:
            self.degradations.append(message)

    def _structured(self, schema, system: str, user: str, stage: str, pool: bool = False):
        """Return parsed output, or None when the model could not deliver."""
        if self.llm is None:
            return None
        try:
            result = self.llm.structured(schema, system, user, stage=stage, pool=pool)
            self.retries.extend(self.llm.drain_retries())
            return result.value
        except StructuredOutputError as exc:
            # Every model and every attempt failed. The exception carries each
            # attempt, so keep them: the run notes should name the models that
            # were tried and why they failed, not just the count.
            self.retries.extend(exc.retries)
            self.retries.extend(self.llm.drain_retries())
            self._note_degradation(stage, f"no parseable output in {len(exc.retries)} attempt(s)")
            return None
        except ModelUnavailable as exc:
            self.llm = None
            self._note_degradation(stage, str(exc))
            return None
        except Exception as exc:  # network, auth, quota
            self.retries.extend(self.llm.drain_retries())
            self._note_degradation(stage, f"{type(exc).__name__}: {exc}"[:200])
            return None

    # -- intake ------------------------------------------------------------
    def parse_request(self, text: str, preferences: dict[str, Any]) -> IntakeResult:
        user = json.dumps({"request": text, "remembered_preferences": preferences}, ensure_ascii=False)
        parsed = self._structured(IntakeResult, INTAKE_SYSTEM, user, "intake")
        if isinstance(parsed, IntakeResult):
            if parsed.request.is_clear or parsed.questions:
                return parsed
            # Model said unclear but asked nothing: fall back to the rule-based questions.
            fallback = offline.parse_request(text, preferences)
            fallback.request = parsed.request
            return fallback
        return offline.parse_request(text, preferences)

    def apply_answers(
        self, request: HiringRequest, answers: list[QA], questions: list[ClarifyingQuestion]
    ) -> HiringRequest:
        payload = json.dumps(
            {
                "request": request.model_dump(mode="json"),
                "questions": [q.model_dump(mode="json") for q in questions],
                "answers": [a.model_dump(mode="json") for a in answers],
            },
            ensure_ascii=False,
        )
        parsed = self._structured(HiringRequest, APPLY_ANSWERS_SYSTEM, payload, "apply_answers")
        if isinstance(parsed, HiringRequest):
            parsed.is_clear = True
            return parsed
        return offline.apply_answers(request, answers, questions)

    # -- planning ----------------------------------------------------------
    def plan(self, request: HiringRequest, broaden_level: int = 0, feedback: str | None = None) -> SearchPlan:
        payload = json.dumps(
            {
                "request": request.model_dump(mode="json"),
                "broaden_level": broaden_level,
                "user_feedback_on_previous_plan": feedback,
            },
            ensure_ascii=False,
        )
        parsed = self._structured(SearchPlan, PLAN_SYSTEM, payload, "plan")
        if isinstance(parsed, SearchPlan) and parsed.titles:
            parsed.broaden_level = broaden_level
            if not parsed.country_code:
                parsed.country_code = request.country_code or "us"
            return parsed
        return offline.plan(request, broaden_level, feedback)

    # -- tool calling ------------------------------------------------------
    def decide(self, messages: list[BaseMessage], plan: SearchPlan, turn: int) -> AIMessage:
        """Ask the model which tool calls to make next, or answer that it is done.

        Offline, a deterministic policy issues the same tool call the model would
        be expected to make on the first turn, so the tool-calling loop, the
        ToolMessage handling and the result parsing are exercised for real.
        """
        if self.llm is not None:
            try:
                self.llm.pace([m.content if isinstance(m.content, str) else str(m.content) for m in messages], 400)
                bound = self.llm.bind_tools(JOBS_TOOLS)
                reply = bound.invoke(messages)
                if isinstance(reply, AIMessage):
                    return reply
                self._note_degradation("tool_call", f"model returned {type(reply).__name__}")
            except Exception as exc:
                self._note_degradation("tool_call", f"{type(exc).__name__}: {exc}"[:200])

        if turn > 0:
            return AIMessage(content="Enough postings collected.")
        titles = plan.titles[:2] or ["job"]
        per_call = max(5, min(self.settings.fetch_limit, plan.target_postings))
        calls = []
        for index, title in enumerate(titles, start=1):
            calls.append(
                {
                    "name": "fetch_job_postings",
                    "args": {
                        "query": title,
                        "location": plan.location,
                        "country_code": plan.country_code,
                        "days_back": plan.days_back,
                        "limit": per_call,
                    },
                    "id": f"call_{index}",
                    "type": "tool_call",
                }
            )
        return AIMessage(content="", tool_calls=calls)

    # -- analysis ----------------------------------------------------------
    def batch_signals(self, postings: list[Posting], batch_index: int) -> BatchSignals:
        compact = [
            {
                "posting_id": p.id,
                "title": p.title,
                "company": p.company,
                "description": p.description[:900],
            }
            for p in postings
        ]
        parsed = self._structured(
            BatchSignals,
            SIGNALS_SYSTEM,
            json.dumps({"batch_index": batch_index, "postings": compact}, ensure_ascii=False),
            f"analyse_batch_{batch_index}",
            pool=True,
        )
        model_used = self.llm.last_model if self.llm is not None else "offline-rules"
        if isinstance(parsed, BatchSignals) and parsed.postings:
            known = {p.id for p in postings}
            signals = [s for s in parsed.postings if s.posting_id in known]
            missing = known - {s.posting_id for s in signals}
            for posting in postings:
                if posting.id in missing:
                    signals.append(offline.signals(posting))
            # The model sees a truncated description; the taxonomy scan sees the
            # whole posting. Union them so a skill named late is not lost.
            by_id = {s.posting_id: s for s in signals}
            for posting in postings:
                extra = offline.signals(posting).skills
                signal = by_id.get(posting.id)
                if signal is None:
                    continue
                merged = list(dict.fromkeys(list(signal.skills) + extra))
                signal.skills = merged
            parsed.postings = signals
            parsed.batch_index = batch_index
            parsed.model = model_used
            return parsed

        fallback = BatchSignals(
            batch_index=batch_index,
            model=model_used,
            postings=[offline.signals(p) for p in postings],
            notes=["extracted with offline rules"],
        )
        return fallback

    # -- narrative ---------------------------------------------------------
    def narrative(
        self,
        analysis: MarketAnalysis,
        request: HiringRequest,
        outlook: OutlookDecision,
        insight_specs: list[dict],
    ) -> BriefNarrative:
        payload = json.dumps(
            {
                "request": {"role_title": request.role_title, "location": request.location},
                "statistics": analysis.model_dump(mode="json"),
                "outlook": outlook.model_dump(mode="json"),
                "insights": insight_specs,
            },
            ensure_ascii=False,
            default=str,
        )
        parsed = self._structured(BriefNarrative, NARRATIVE_SYSTEM, payload, "narrative")
        if isinstance(parsed, BriefNarrative) and parsed.summary:
            return parsed
        return offline.narrative(analysis, request, outlook, insight_specs)
