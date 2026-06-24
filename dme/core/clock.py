"""Simulated clock + scheduler (§4 Time model, §11 DESIGN.md).

`now` is just a number (sim-days). Nothing ever sleeps. To "wait", we push an
action onto a min-heap keyed by its fire time; to advance time we pop the
earliest action and jump `now` to it. Days of real-world process replay in
milliseconds, identically every run. In production this is swapped for real
durable timers (Temporal) with the coordination logic unchanged.
"""
from __future__ import annotations

import heapq
import itertools
from typing import Any


class Clock:
    def __init__(self) -> None:
        self.now: float = 0.0

    def day(self) -> int:
        return int(self.now)


class Scheduler:
    """Min-heap of (fire_at, seq, kind, payload). `seq` is a unique tiebreak so
    same-day events fire in insertion order and the payload dict is never compared
    (heapq would otherwise choke on dicts)."""

    def __init__(self) -> None:
        self._heap: list[tuple[float, int, str, dict]] = []
        self._counter = itertools.count()

    def at(self, fire_at: float, kind: str, payload: dict | None = None) -> None:
        heapq.heappush(self._heap, (fire_at, next(self._counter), kind, payload or {}))

    def after(self, clock: Clock, delay_days: float, kind: str, payload: dict | None = None) -> None:
        self.at(clock.now + delay_days, kind, payload)

    def pop(self) -> tuple[float, str, dict]:
        fire_at, _seq, kind, payload = heapq.heappop(self._heap)
        return fire_at, kind, payload

    def empty(self) -> bool:
        return not self._heap
