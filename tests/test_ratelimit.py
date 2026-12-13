"""The rolling token window that keeps calls under a per-minute cap."""

from __future__ import annotations

from talent_scout.ratelimit import TokenWindow, estimate_tokens


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_estimate_tokens_is_conservative():
    assert estimate_tokens("") >= 1
    assert estimate_tokens("a" * 400) == 104


def test_calls_fit_inside_the_window_then_wait():
    clock = FakeClock()
    window = TokenWindow(limit=1000, window_seconds=60, sleep=clock.sleep, clock=clock)
    assert window.reserve(600) == 0
    assert window.reserve(400) == 0
    # The minute is full: the next call must wait for the first reservations to age out.
    waited = window.reserve(500)
    assert waited > 0
    assert window.waits == 1
    assert clock.now >= 60


def test_a_single_call_larger_than_the_window_is_clamped_not_stuck():
    clock = FakeClock()
    window = TokenWindow(limit=100, window_seconds=60, sleep=clock.sleep, clock=clock)
    assert window.reserve(10_000) == 0
