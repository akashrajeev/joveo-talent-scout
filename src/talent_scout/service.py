"""The layer the CLI and the web app share.

It owns the compiled graphs (one with the plan-review pause, one without), the
long-term store, and the translation between "graph returned" and "what the user
is being asked right now". Keeping this out of the web layer means the same code
path serves the CLI, the tests and the browser.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from langgraph.types import Command

from .render import brief_to_markdown
from .config import Settings
from .graph import build_graph
from .models import Brief
from .sources import (
    AdzunaSource,
    ArbeitnowSource,
    CompanyBoardsSource,
    FixtureSource,
    HimalayasSource,
    JobicySource,
    JobsAPIError,
    JobsSource,
    MultiSource,
    RemotiveSource,
    ResponseCache,
)
from .store import JsonFileStore
from .tools import activate_source


@dataclass
class RunView:
    """What the caller needs to render: a question, a plan to approve, or the brief."""

    thread_id: str
    status: str
    interrupt: dict[str, Any] | None = None
    brief: Brief | None = None
    error: str | None = None
    values: dict[str, Any] = field(default_factory=dict)

    @property
    def awaiting(self) -> bool:
        return self.interrupt is not None

    def to_dict(self, include_brief: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "thread_id": self.thread_id,
            "status": self.status,
            "interrupt": self.interrupt,
            "error": self.error,
        }
        if include_brief and self.brief is not None:
            payload["brief"] = self.brief.model_dump(mode="json")
            payload["brief_markdown"] = brief_to_markdown(self.brief)
        return payload


class ScoutService:
    def __init__(self, settings: Settings | None = None, store=None):
        self.settings = settings or Settings.from_env()
        self.store = store if store is not None else JsonFileStore(self.settings.store_path)
        self._graphs: dict[bool, Any] = {}

    # -- graphs ------------------------------------------------------------
    def graph(self, review_plan: bool):
        if review_plan not in self._graphs:
            settings = Settings(**{**self.settings.__dict__, "review_plan": review_plan})
            self._graphs[review_plan] = build_graph(settings, store=self.store)
        return self._graphs[review_plan]

    def _find(self, thread_id: str):
        config = {"configurable": {"thread_id": thread_id}}
        for review_plan, graph in self._graphs.items():
            snapshot = graph.get_state(config)
            if snapshot and snapshot.values:
                return review_plan, graph, snapshot
        return None

    # -- source ------------------------------------------------------------
    def source(self) -> JobsSource:
        """Build the jobs layer for this run.

        * ``fixture`` - synthetic, used by the tests only.
        * ``adzuna`` - Adzuna alone; raises if the key is missing.
        * ``multi`` (default) - Adzuna first when a key is present (it is the only
          source that searches by city), then the key-free public boards. Every
          source that answers contributes, and the run notes name them.
        """
        mode = (self.settings.jobs_source or "multi").lower()
        if mode == "fixture":
            return FixtureSource()

        cache = ResponseCache(self.settings.jobs_cache_dir)
        sources: list[JobsSource] = []
        if self.settings.adzuna_app_id and self.settings.adzuna_app_key:
            sources.append(
                AdzunaSource(
                    self.settings.adzuna_app_id,
                    self.settings.adzuna_app_key,
                    country_code=self.settings.adzuna_country,
                    timeout=self.settings.fetch_timeout_seconds,
                    cache=cache,
                )
            )
        elif mode == "adzuna":
            raise JobsAPIError(
                "Adzuna credentials missing: set ADZUNA_APP_ID and ADZUNA_APP_KEY, "
                "or set JOBS_SOURCE=multi to use the key-free boards"
            )

        if mode in {"multi", "public"}:
            boards = [b.strip() for b in (self.settings.company_boards or "").split(",") if b.strip()]
            sources.append(
                CompanyBoardsSource(
                    boards=boards or None,
                    cache=cache,
                    timeout=self.settings.fetch_timeout_seconds,
                )
            )
            sources.extend(
                [
                    RemotiveSource(cache=cache, timeout=self.settings.fetch_timeout_seconds),
                    JobicySource(cache=cache, timeout=self.settings.fetch_timeout_seconds),
                    HimalayasSource(cache=cache, timeout=self.settings.fetch_timeout_seconds),
                    ArbeitnowSource(cache=cache, timeout=self.settings.fetch_timeout_seconds),
                ]
            )
        if not sources:
            raise JobsAPIError(f"no jobs source configured for JOBS_SOURCE={mode!r}")
        if len(sources) == 1:
            return sources[0]
        return MultiSource(sources, cache=cache)

    # -- runs --------------------------------------------------------------
    def start(self, request_text: str, *, user_id: str = "local", review_plan: bool | None = None) -> RunView:
        review_plan = self.settings.review_plan if review_plan is None else review_plan
        thread_id = uuid.uuid4().hex[:12]
        graph = self.graph(review_plan)
        try:
            activate_source(self.source())
            result = graph.invoke(
                {
                    "request_text": request_text,
                    "user_id": user_id,
                    "review_plan": review_plan,
                    "postings": [],
                    "batch_results": [],
                    "assumptions": [],
                    "model_retries": [],
                },
                {"configurable": {"thread_id": thread_id}},
            )
        except Exception as exc:  # a broken run must return an error, not a stack trace
            return RunView(thread_id=thread_id, status="error", error=f"{type(exc).__name__}: {exc}")
        return self._view(thread_id, result, graph)

    def resume(self, thread_id: str, resume_value: Any) -> RunView:
        found = self._find(thread_id)
        if found is None:
            return RunView(thread_id=thread_id, status="error", error="unknown thread_id")
        _, graph, _ = found
        try:
            activate_source(self.source())
            result = graph.invoke(Command(resume=resume_value), {"configurable": {"thread_id": thread_id}})
        except Exception as exc:
            return RunView(thread_id=thread_id, status="error", error=f"{type(exc).__name__}: {exc}")
        return self._view(thread_id, result, graph)

    def state(self, thread_id: str) -> RunView | None:
        found = self._find(thread_id)
        if found is None:
            return None
        _, graph, snapshot = found
        return self._view(thread_id, dict(snapshot.values), graph)

    @staticmethod
    def _view(thread_id: str, result: dict[str, Any], graph) -> RunView:
        interrupts = result.get("__interrupt__") or []
        if interrupts:
            payload = interrupts[0].value if hasattr(interrupts[0], "value") else interrupts[0]
            return RunView(
                thread_id=thread_id,
                status="awaiting_input",
                interrupt=payload if isinstance(payload, dict) else {"type": "unknown", "value": payload},
                values={k: v for k, v in result.items() if k != "__interrupt__"},
            )
        brief = result.get("brief")
        return RunView(
            thread_id=thread_id,
            status=result.get("status", "complete"),
            brief=brief if isinstance(brief, Brief) else None,
            values=result,
        )
