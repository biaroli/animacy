"""Monotonic clock that tests can replace with a fake one."""
from __future__ import annotations

import time


class Clock:
    def now(self) -> float:
        return time.monotonic()

    def __call__(self) -> float:
        return self.now()


class FakeClock(Clock):
    """A clock that only moves when the test says so."""

    def __init__(self, start: float = 1000.0):
        self._now = float(start)

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


SYSTEM_CLOCK = Clock()
