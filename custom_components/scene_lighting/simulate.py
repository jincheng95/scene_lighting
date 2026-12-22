"""What a playlist would play over a day and over a year, for the panel.

`simulate` is pure. It draws the playlist at many moments with the same
engine the randomizer uses, so nothing has to wait for that hour or season.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from .catalogue.schema import Catalogue, Playlist
from .playlists import Draw, Moment, draw, in_window, scene_levels
from .sun_curve import SunCurve

DAY_STEP = 15
YEAR_STEP = 7
MINUTES = 24 * 60


def moment_at(catalogue: Catalogue, curve: SunCurve, when: datetime) -> Moment:
    """A moment other than now: the calculated sun, and each seasonal mood by its dates."""
    return Moment(when, curve.position(when), lambda mood: in_window(catalogue.moods[mood].window, when.date()))


def _minute(at: datetime | None, tz: tzinfo) -> int | None:
    if at is None:
        return None
    local = at.astimezone(tz)
    return local.hour * 60 + local.minute


def _series(draws: list[Draw]) -> dict[str, Any]:
    """Columns over the draws: the brightness window, how many scenes fit and each mood's chance."""
    chances = [d.mood_chances() for d in draws]
    moods = {c.mood: None for d in draws for c in d.candidates}
    return {
        "target": [d.target for d in draws],
        "low": [None if d.target is None else max(0, d.target - d.width) for d in draws],
        "high": [None if d.target is None else min(100, d.target + d.width) for d in draws],
        "count": [len(d.fitting) for d in draws],
        "chance": {m: [round(c.get(m, 0), 4) for c in chances] for m in moods},
    }


def simulate(catalogue: Catalogue, playlist: Playlist, curve: SunCurve, tz: tzinfo, when: datetime, *, now: Moment | None = None) -> dict[str, Any]:
    """The day around `when` in quarter hours, the year at that clock time in weeks, and every scene at `when`.

    `now` replaces the calculated moment with the live one.
    """
    levels = scene_levels(catalogue)
    day = when.date()

    def at(on: date, minute: int) -> Draw:
        moment = moment_at(catalogue, curve, datetime.combine(on, time(minute // 60, minute % 60), tz))
        return draw(catalogue, playlist, moment, levels=levels)

    minute = when.hour * 60 + when.minute
    first = date(day.year, 1, 1)
    weeks = [d for k in range(53) if (d := first + timedelta(days=k * YEAR_STEP)).year == day.year]
    moment = now or moment_at(catalogue, curve, when)
    chosen = draw(catalogue, playlist, moment, levels=levels)
    window = _series([chosen])
    events = {name: _minute(_on(curve, name, day, tz), tz) for name in ("sunrise", "noon", "sunset")}
    return {
        "date": day.isoformat(),
        "minute": minute,
        "sun": events,
        "day": {"step": DAY_STEP, **_series([at(day, m) for m in range(0, MINUTES, DAY_STEP)])},
        "year": {"dates": [d.isoformat() for d in weeks], **_series([at(d, minute) for d in weeks])},
        "moment": {
            "sun": moment.sun,
            **{k: window[k][0] for k in ("target", "low", "high", "count")},
            "candidates": [{"mood": c.mood, "scene": c.scene, "weight": c.weight, "level": c.level, "state": c.state, "chance": round(c.chance, 5)} for c in chosen.candidates],
        },
    }


def _on(curve: SunCurve, name: str, day: date, tz: tzinfo) -> datetime | None:
    """A sun event that falls on this local date. The UTC date of a sunset can be the next day."""
    for k in (0, 1, -1):
        at = curve.events(day + timedelta(days=k)).get(name)
        if at is not None and at.astimezone(tz).date() == day:
            return at
    return None
