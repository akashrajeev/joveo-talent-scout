"""Model access: one place that builds chat models and makes structured calls.

Three things matter here.

1. The provider is a setting, not a hard dependency. Only the package for the
   provider you chose needs installing.
2. Structured calls are retried, and then retried again on a fallback model.
   Malformed output is the most common real failure of an LLM pipeline, so every
   attempt is recorded in ``ModelRetry`` and lands in the brief's run notes.
   A retry that succeeds is still reported - silence would make the brief look
   more reliable than the run was.
3. ``LLM_PROVIDER=offline`` skips this module entirely; see ``offline.py``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from .config import Settings
from .models import ModelRetry
from .prompts import BRIEF_REPAIR_SYSTEM
from .ratelimit import ModelBudget, TokenWindow, estimate_tokens

T = TypeVar("T", bound=BaseModel)


class ModelUnavailable(RuntimeError):
    """No model could be built: missing package, missing key, or unknown provider."""


class StructuredOutputError(RuntimeError):
    """Every model and every attempt failed to produce parseable output."""

    def __init__(self, message: str, retries: list[ModelRetry]):
        super().__init__(message)
        self.retries = retries


@dataclass
class StructuredResult:
    value: BaseModel
    retries: list[ModelRetry] = field(default_factory=list)
    model_used: str = ""


def _build_chat_model(
    provider: str, model: str, temperature: float, *, base_url: str = "", api_key: str = ""
) -> BaseChatModel:
    provider = provider.lower()
    if provider == "openai_compatible":
        # Any OpenAI-compatible endpoint, including a local one: set LLM_BASE_URL
        # (and LLM_API_KEY if the server wants one). Nothing in the project
        # depends on this path; it exists so a local model can be dropped in
        # without touching code.
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ModelUnavailable("pip install langchain-openai to use LLM_PROVIDER=openai_compatible") from exc
        if not base_url:
            raise ModelUnavailable("LLM_BASE_URL is required for LLM_PROVIDER=openai_compatible")
        return ChatOpenAI(
            model=model, temperature=temperature, base_url=base_url, api_key=api_key or "not-needed"
        )
    if provider == "openai":
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ModelUnavailable("pip install langchain-openai to use LLM_PROVIDER=openai") from exc
        return ChatOpenAI(model=model, temperature=temperature)
    if provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ModelUnavailable("pip install langchain-anthropic to use LLM_PROVIDER=anthropic") from exc
        return ChatAnthropic(model=model, temperature=temperature, max_tokens=4096)
    if provider == "groq":
        try:
            from langchain_groq import ChatGroq
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ModelUnavailable("pip install langchain-groq to use LLM_PROVIDER=groq") from exc
        # max_retries=0 on purpose: this module owns retries so they can be
        # recorded and shown in the brief's run notes instead of happening silently.
        # reasoning_effort=low keeps the extraction and prose calls fast: this is
        # structured extraction, not a reasoning benchmark.
        options = {"model": model, "temperature": temperature, "max_retries": 0, "max_tokens": 3000}
        try:
            return ChatGroq(**options, reasoning_effort="low")
        except TypeError:  # older langchain-groq without the parameter
            return ChatGroq(**options)
    if provider == "google":
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ModelUnavailable("pip install langchain-google-genai to use LLM_PROVIDER=google") from exc
        return ChatGoogleGenerativeAI(model=model, temperature=temperature)
    raise ModelUnavailable(f"unknown LLM provider: {provider!r}")


class ScoutLLM:
    """Primary model plus an optional fallback, with retry bookkeeping."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._primary: BaseChatModel | None = None
        self._fallback: BaseChatModel | None = None
        self.retries: list[ModelRetry] = []
        # One window shared by every branch, including parallel analysis batches.
        # Headroom below the provider's cap on purpose: the server counts tokens
        # from every client on the same key, so aiming exactly at the cap earns
        # 429s that a slightly smaller local budget avoids.
        self.limiter = TokenWindow(max(1000, settings.tpm_limit - 500), settings.tpm_window_seconds)
        self.pacing: list[str] = []
        self.last_model: str = ""
        self.batch_routing: list[str] = []
        self._slots: list[tuple[str, str, BaseChatModel, ModelBudget]] | None = None

    # -- model pool --------------------------------------------------------
    def slots(self) -> list[tuple[str, str, BaseChatModel, ModelBudget]]:
        """One slot per model, each with its own token window.

        Groq's rate limits are per model, so dispatching batches across models is
        throughput on the same free tier: three windows instead of one.
        """
        if self._slots is not None:
            return self._slots
        names = [m.strip() for m in (self.settings.llm_batch_models or "").split(",") if m.strip()]
        if not names:
            names = [self.settings.llm_model]
        slots = []
        for name in names:
            try:
                client = _build_chat_model(self.settings.llm_provider, name, self.settings.llm_temperature)
            except ModelUnavailable:
                continue
            budget = ModelBudget(name, max(1000, self.settings.tpm_limit - 500), self.settings.tpm_window_seconds)
            slots.append((self.settings.llm_provider, name, client, budget))
        self._slots = slots
        return slots

    def drain_batch_routing(self) -> list[str]:
        out, self.batch_routing = self.batch_routing, []
        return out

    # -- pacing ------------------------------------------------------------
    def pace(self, texts: list[str], output_tokens: int = 600) -> float:
        """Reserve tokens in the rolling window, waiting if the minute is full."""
        needed = sum(estimate_tokens(t) for t in texts) + output_tokens
        waited = self.limiter.reserve(needed)
        if waited >= 0.5:
            import os as _os, sys as _sys
            if _os.getenv("SCOUT_DEBUG"):
                print(f"[scout] paced {waited:.0f}s for the token window ({needed} tokens)", file=_sys.stderr, flush=True)
            self.pacing.append(
                f"waited {waited:.0f}s for the {self.settings.tpm_limit} tokens/minute window "
                f"({needed} tokens requested)"
            )
        return waited

    def drain_pacing(self) -> list[str]:
        out, self.pacing = self.pacing, []
        return out

    # -- models ------------------------------------------------------------
    @property
    def primary(self) -> BaseChatModel:
        if self._primary is None:
            self._primary = _build_chat_model(
                self.settings.llm_provider,
                self.settings.llm_model,
                self.settings.llm_temperature,
                base_url=self.settings.llm_base_url,
                api_key=self.settings.llm_api_key,
            )
        return self._primary

    @property
    def fallback(self) -> BaseChatModel | None:
        if not self.settings.llm_fallback_provider:
            return None
        if self._fallback is None:
            try:
                self._fallback = _build_chat_model(
                    self.settings.llm_fallback_provider,
                    self.settings.llm_fallback_model or self.settings.llm_model,
                    self.settings.llm_temperature,
                    base_url=self.settings.llm_base_url,
                    api_key=self.settings.llm_api_key,
                )
            except ModelUnavailable:
                self._fallback = None
        return self._fallback

    def drain_retries(self) -> list[ModelRetry]:
        out, self.retries = self.retries, []
        return out

    @staticmethod
    def _is_rate_limit(exc: Exception) -> bool:
        text = f"{type(exc).__name__}: {exc}".lower()
        return "ratelimit" in text.replace("_", "") or "429" in text or "rate limit" in text

    @staticmethod
    def _backoff_seconds(exc: Exception, attempt: int) -> float:
        """Rate limits get a real wait; other failures get a short one."""
        text = f"{type(exc).__name__}: {exc}".lower()
        is_limit = "ratelimit" in text.replace("_", "") or "429" in text or "rate limit" in text
        if not is_limit:
            return min(0.5 * attempt, 3.0)
        # Honour the provider's own retry hint when it sends one.
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", None)
        if headers:
            for header in ("retry-after", "x-ratelimit-reset-tokens"):
                raw = headers.get(header) if hasattr(headers, "get") else None
                if raw:
                    try:
                        seconds = float(str(raw).rstrip("s").replace("m", " ").split()[0])
                        return min(max(seconds, 1.0), 60.0)
                    except (TypeError, ValueError):
                        pass
        return min(2.0 ** attempt, 30.0)

    # -- plain chat --------------------------------------------------------
    def chat(self, messages: list[BaseMessage]) -> AIMessage:
        result = self.primary.invoke(messages)
        if not isinstance(result, AIMessage):  # pragma: no cover - defensive
            raise ModelUnavailable(f"model returned {type(result).__name__}, expected AIMessage")
        return result

    def bind_tools(self, tools: list[Any]) -> Any:
        """Bind the jobs tool so the model decides when to call it."""
        return self.primary.bind_tools(tools)

    # -- structured output -------------------------------------------------
    def structured(
        self,
        schema: type[T],
        system: str,
        user: str,
        *,
        stage: str,
        pool: bool = False,
    ) -> StructuredResult:
        """Ask for ``schema`` back, retrying, then falling back to the second model.

        Raises ``StructuredOutputError`` (with every attempt attached) when no
        model produced usable output. Callers decide how to degrade; none of them
        crash the run.
        """
        # Candidates, in the order they will be tried. The pool gives every stage
        # somewhere to go when a model hits a limit: batch work starts with the
        # model holding the most budget, everything else starts with the primary
        # model so prose quality is predictable, then falls back across the pool
        # and finally to the configured fallback provider. A 429 therefore reroutes
        # instead of degrading a run to rule-based prose.
        slots = self.slots()
        primary_model = self.settings.llm_model
        if pool:
            ordered = sorted(slots, key=lambda slot: -slot[3].headroom())
        else:
            head = [slot for slot in slots if slot[1] == primary_model]
            tail = sorted([slot for slot in slots if slot[1] != primary_model], key=lambda slot: -slot[3].headroom())
            ordered = head + tail
        candidates: list[tuple[str, str, BaseChatModel, ModelBudget | None]] = [
            (p, m, c, b) for p, m, c, b in ordered
        ]
        if not any(name == primary_model for _, name, _, _ in candidates):
            # The pool could not be built (provider package missing, for example).
            # The primary model must still be tried first, or a run would fail
            # before it ever reached a model.
            candidates.insert(0, (self.settings.llm_provider, primary_model, self.primary, None))
        fallback = self.fallback
        if fallback is not None:
            candidates.append(
                (
                    self.settings.llm_fallback_provider,
                    self.settings.llm_fallback_model or self.settings.llm_model,
                    fallback,
                    None,
                )
            )

        retries: list[ModelRetry] = []
        last_error: str = "no attempt made"
        for provider, model_name, model, budget in candidates:
            for attempt in range(1, self.settings.llm_attempts_per_model + 1):
                messages: list[BaseMessage] = [SystemMessage(content=system), HumanMessage(content=user)]
                if attempt > 1:
                    messages.append(HumanMessage(content=f"{BRIEF_REPAIR_SYSTEM}\n\nPrevious error: {last_error}"))
                texts = [m.content if isinstance(m.content, str) else str(m.content) for m in messages]
                needed = sum(estimate_tokens(t) for t in texts) + 600
                waited = budget.reserve(needed) if budget is not None else self.pace(texts)
                if budget is not None and waited >= 0.5:
                    self.pacing.append(
                        f"waited {waited:.0f}s for {model_name}'s {self.settings.tpm_limit} tokens/minute window"
                    )
                try:
                    value = self._invoke_structured(model, schema, messages)
                    self.retries.extend(retries)
                    self.last_model = f"{provider}:{model_name}"
                    if pool:
                        self.batch_routing.append(f"{stage} -> {model_name}")
                    return StructuredResult(value=value, retries=retries, model_used=self.last_model)
                except Exception as exc:  # malformed output, rate limit, timeout
                    rate_limited = self._is_rate_limit(exc)
                    delay = self._backoff_seconds(exc, attempt)
                    last_error = f"{type(exc).__name__}: {exc}"[:300]
                    retries.append(
                        ModelRetry(
                            stage=stage,
                            provider=provider,
                            model=model_name,
                            attempt=attempt,
                            error=(
                                f"{last_error} (rerouted to another model)"
                                if rate_limited and pool
                                else f"{last_error} (retrying after {delay:.1f}s)"
                            ),
                        )
                    )
                    if rate_limited and budget is not None and pool:
                        # Put this model in cooldown and try the next one now, rather
                        # than sleeping through its window.
                        budget.cool(delay)
                        break
                    if delay:
                        time.sleep(delay)
        raise StructuredOutputError(f"{stage}: no parseable output after {len(retries)} attempts", retries)

    @staticmethod
    def _invoke_structured(model: BaseChatModel, schema: type[T], messages: list[BaseMessage]) -> T:
        runner = model.with_structured_output(schema, include_raw=True)
        raw = runner.invoke(messages)
        if isinstance(raw, schema):
            return raw
        if isinstance(raw, dict):
            parsed = raw.get("parsed")
            if parsed is None:
                raise ValueError(f"unparseable structured output: {raw.get('parsing_error') or raw.get('raw')}")
            if isinstance(parsed, schema):
                return parsed
            return schema.model_validate(parsed)
        raise ValueError(f"unexpected structured output type: {type(raw).__name__}")
