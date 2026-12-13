"""Token accounting for a provider with a per-minute token cap.

Groq's free tier allows 8,000 tokens per minute, which is far tighter than the
context window. Two things follow:

* Batches have to be sized by tokens, not by a fixed posting count, so one call
  cannot ask for more than the minute allows.
* Calls have to be paced: a rolling window keeps the tokens requested in the last
  sixty seconds under the cap, and a call that would exceed it waits.

Nothing here reduces the analysis. A bigger corpus becomes more, smaller batches
that wait their turn, and every wait is reported so the run notes show it.
"""

from __future__ import annotations

import threading
import time
from collections import deque


def estimate_tokens(text: str) -> int:
    """Rough token estimate: about four characters per token, plus the message frame.

    Deliberately conservative (it over-counts slightly on prose), because
    over-estimating costs a few seconds of pacing while under-estimating costs a
    429 in the middle of a run.
    """
    return max(1, len(text) // 4) + 4


class ModelBudget:
    """A token window plus a cooldown, for one model.

    Groq's limits are per model, not per account, so several models can work at
    once. A model that answers 429 is put in cooldown for the provider's stated
    retry window and the run moves to another model instead of sleeping.
    """

    def __init__(self, model: str, tpm_limit: int, window_seconds: float = 60.0, *, sleep=time.sleep,
                 clock=time.monotonic):
        self.model = model
        self.window = TokenWindow(tpm_limit, window_seconds, sleep=sleep, clock=clock)
        self._clock = clock
        self.cooldown_until = 0.0
        self.requests = 0

    def cooling(self) -> bool:
        return self._clock() < self.cooldown_until

    def headroom(self) -> int:
        if self.cooling():
            return 0
        return max(0, self.window.limit - self.window.used())

    def reserve(self, tokens: int) -> float:
        self.requests += 1
        return self.window.reserve(tokens)

    def cool(self, seconds: float) -> None:
        self.cooldown_until = max(self.cooldown_until, self._clock() + max(1.0, seconds))


class TokenWindow:
    """A rolling token budget per minute, safe to share across parallel branches."""

    def __init__(self, limit: int, window_seconds: float = 60.0, *, sleep=time.sleep, clock=time.monotonic):
        self.limit = max(1, limit)
        self.window = float(window_seconds)
        self._events: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()
        self._sleep = sleep
        self._clock = clock
        self.waited_seconds = 0.0
        self.waits = 0

    def _prune(self, now: float) -> None:
        while self._events and now - self._events[0][0] >= self.window:
            self._events.popleft()

    def _used(self) -> int:
        return sum(tokens for _, tokens in self._events)

    def used(self) -> int:
        with self._lock:
            self._prune(self._clock())
            return self._used()

    def reserve(self, tokens: int) -> float:
        """Block until ``tokens`` fit in the window, then record them. Returns seconds waited."""
        tokens = max(1, min(tokens, self.limit))
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._prune(now)
                if self._used() + tokens <= self.limit:
                    self._events.append((now, tokens))
                    if waited:
                        self.waited_seconds += waited
                        self.waits += 1
                    return waited
                # Wait until the oldest reservation ages out of the window.
                oldest_at = self._events[0][0] if self._events else now
                pause = max(0.05, self.window - (now - oldest_at) + 0.05)
            self._sleep(pause)
            waited += pause
