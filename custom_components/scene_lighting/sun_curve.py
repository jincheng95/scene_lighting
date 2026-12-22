"""The sun position for any date and time, on the scale adaptive lighting uses.

The position is 0 at sunrise and sunset, 1 at solar noon and -1 at solar
midnight, with a parabola between. It matches the sun position sensor the
painters read, so a simulated day looks like the day the lights will have.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache

from astral import Observer, sun

# Each event and its position.

EVENTS = {"midnight": -1.0, "sunrise": 0.0, "noon": 1.0, "sunset": 0.0}


class SunCurve:
    """Positions at one place. Each date's events are worked out once."""

    def __init__(self, latitude: float, longitude: float, elevation: float = 0) -> None:
        self._observer = Observer(latitude, longitude, elevation)
        self.events = lru_cache(maxsize=1024)(self._events)

    def _events(self, day: date) -> dict[str, datetime]:
        """The day's sun events in UTC. A sun that never crosses the horizon that day leaves those two out."""
        out = {}
        for name in EVENTS:
            try:
                out[name] = getattr(sun, name)(self._observer, day, tzinfo=UTC)
            except ValueError:
                continue
        return out

    def position(self, when: datetime) -> float | None:
        """The position at an aware datetime, or None near the poles when the sun does not rise or set."""
        day = when.astimezone(UTC).date()
        events = sorted({(at, EVENTS[name]) for k in range(-2, 3) for name, at in self.events(day + timedelta(days=k)).items()})
        i = bisect_right(events, when, key=lambda e: e[0])
        if not 0 < i < len(events):
            return None
        (before, a), (after, b) = events[i - 1], events[i]
        if (a == 0) == (b == 0):
            return None
        peak, peak_at, zero_at = (a, before, after) if b == 0 else (b, after, before)
        return round(peak * (1 - ((when - peak_at) / (peak_at - zero_at)) ** 2), 4)
