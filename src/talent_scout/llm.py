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

from dataclasses import dataclass, field
from typing import Any, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from .config import Settings
from .models import ModelRetry
from .prompts import BRIEF_REPAIR_SYSTEM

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


def _build_chat_model(provider: str, model: str, temperature: float) -> BaseChatModel:
    provider = provider.lower()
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

    # -- models ------------------------------------------------------------
    @property
    def primary(self) -> BaseChatModel:
        if self._primary is None:
            self._primary = _build_chat_model(
                self.settings.llm_provider, self.settings.llm_model, self.settings.llm_temperature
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
                )
            except ModelUnavailable:
                self._fallback = None
        return self._fallback

    def drain_retries(self) -> list[ModelRetry]:
        out, self.retries = self.retries, []
        return out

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
    ) -> StructuredResult:
        """Ask for ``schema`` back, retrying, then falling back to the second model.

        Raises ``StructuredOutputError`` (with every attempt attached) when no
        model produced usable output. Callers decide how to degrade; none of them
        crash the run.
        """
        attempts: list[tuple[str, str, BaseChatModel]] = [(self.settings.llm_provider, self.settings.llm_model, self.primary)]
        fallback = self.fallback
        if fallback is not None:
            attempts.append(
                (
                    self.settings.llm_fallback_provider,
                    self.settings.llm_fallback_model or self.settings.llm_model,
                    fallback,
                )
            )

        retries: list[ModelRetry] = []
        last_error: str = "no attempt made"
        for provider, model_name, model in attempts:
            for attempt in range(1, self.settings.llm_attempts_per_model + 1):
                messages: list[BaseMessage] = [SystemMessage(content=system), HumanMessage(content=user)]
                if attempt > 1:
                    messages.append(HumanMessage(content=f"{BRIEF_REPAIR_SYSTEM}\n\nPrevious error: {last_error}"))
                try:
                    value = self._invoke_structured(model, schema, messages)
                    self.retries.extend(retries)
                    return StructuredResult(value=value, retries=retries, model_used=f"{provider}:{model_name}")
                except Exception as exc:  # malformed output, rate limit, timeout
                    last_error = f"{type(exc).__name__}: {exc}"[:300]
                    record = ModelRetry(
                        stage=stage, provider=provider, model=model_name, attempt=attempt, error=last_error
                    )
                    retries.append(record)
        self.retries.extend(retries)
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
