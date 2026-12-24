"""Decision log: what each painter run read, which branch it took and what it sent.

Python logic leaves no automation trace, so every painter service opens a
`Decision` for its area. `calls.async_call` appends each service call it
issues to the decision of the running task. The log keeps the newest
records per area in a ring buffer, readable over websocket and in
diagnostics.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

DEFAULT_SIZE = 50
DATA_DECISIONS = "scene_lighting_decisions"
DATA_IN_FLIGHT = "scene_lighting_in_flight"
DATA_LAST_PAINT = "scene_lighting_last_paint"
DATA_LAST_RESEND = "scene_lighting_last_resend"
GLOBAL_AREA = "*"

_current: ContextVar[Decision | None] = ContextVar("scene_lighting_decision", default=None)


@dataclass(slots=True)
class Decision:
    """One painter run."""

    area: str
    service: str
    inputs: dict[str, Any]
    time: str = field(default_factory=lambda: dt_util.utcnow().isoformat())
    read: dict[str, Any] = field(default_factory=dict)
    branch: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {
            "time": self.time,
            "area": self.area,
            "service": self.service,
            "inputs": self.inputs,
            "read": self.read,
            "branch": list(self.branch),
            "calls": self.calls,
        }
        if self.error is not None:
            out["error"] = self.error
        return out


class DecisionLog:
    """Newest decisions per area, oldest dropped first."""

    def __init__(self, size: int = DEFAULT_SIZE) -> None:
        self.size = size
        self._areas: dict[str, deque[Decision]] = {}

    def resize(self, size: int) -> None:
        """Change the per-area capacity, keeping the newest records."""
        if size != self.size:
            self.size = size
            self._areas = {area: deque(records, maxlen=size) for area, records in self._areas.items()}

    def add(self, decision: Decision) -> None:
        self._areas.setdefault(decision.area, deque(maxlen=self.size)).append(decision)

    def areas(self) -> list[str]:
        return sorted(self._areas)

    def records(self, area: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Newest first, for one area or all of them."""
        pool = [d for a in ([area] if area is not None else self.areas()) for d in self._areas.get(a, ())]
        pool.sort(key=lambda d: d.time, reverse=True)
        return [d.to_dict() for d in pool[:limit]]


def in_flight(hass: HomeAssistant) -> dict[str, int]:
    """Painter runs in progress, per area."""
    return hass.data.setdefault(DATA_IN_FLIGHT, {})


def last_paint(hass: HomeAssistant) -> dict[str, float]:
    """When each area's last painter run ended, on the monotonic clock."""
    return hass.data.setdefault(DATA_LAST_PAINT, {})


def last_resend(hass: HomeAssistant) -> dict[str, float]:
    """When each light last got a missed command again, on the monotonic clock."""
    return hass.data.setdefault(DATA_LAST_RESEND, {})


def decision_log(hass: HomeAssistant) -> DecisionLog:
    """The decision log of this Home Assistant run, created on first use."""
    if DATA_DECISIONS not in hass.data:
        hass.data[DATA_DECISIONS] = DecisionLog()
    return hass.data[DATA_DECISIONS]


def _plain(value: Any) -> Any:
    """A JSON-friendly copy: tuples and sets become lists, unknown objects text."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


@contextmanager
def recording(log: DecisionLog, area: Any, service: str, inputs: dict[str, Any]) -> Iterator[Decision]:
    """Open a decision for the running task and file it when the run ends."""
    decision = Decision(area=str(area) if area not in (None, "") else GLOBAL_AREA, service=service, inputs=_plain(inputs))
    token = _current.set(decision)
    try:
        yield decision
    except BaseException as err:
        decision.error = f"{type(err).__name__}: {err}"
        raise
    finally:
        _current.reset(token)
        log.add(decision)


def note_read(**values: Any) -> None:
    """Record values the running decision read or derived."""
    if (decision := _current.get()) is not None:
        decision.read.update(_plain(values))


def note_branch(name: str) -> None:
    """Record a branch the running decision took."""
    if (decision := _current.get()) is not None:
        decision.branch.append(name)


def note_call(domain: str, service: str, data: dict[str, Any] | None, target: dict[str, Any] | None) -> None:
    """Record a service call the running decision issued."""
    if (decision := _current.get()) is not None:
        entry: dict[str, Any] = {"service": f"{domain}.{service}", "data": _plain(deepcopy(data or {}))}
        if target:
            entry["target"] = _plain(target)
        decision.calls.append(entry)
