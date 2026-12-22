"""Playlists: what a mix of scenes can play at a moment, and how likely each scene is.

`draw` is pure. The randomizer service and the panel's simulator both use it,
so a chance the panel shows is the chance a button press has.

`builtin_playlists` writes the randomizer's own `time_fit` and `colorful`
modes as playlists, so the panel can show and copy them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
import math
from typing import Any

from .catalogue.schema import SPREAD_MOODS, SPREAD_SCENES, Catalogue, Playlist, PlaylistEntry
from .const import COMPUTED_MOODS, SCENE_SLEEP

WIDEN = 5

# Why a scene has no chance now.

FITS = "fits"
LEFT_OUT = "left_out"
OUT_OF_SEASON = "out_of_season"
OUT_OF_HOURS = "out_of_hours"
TOO_DIM = "too_dim"
TOO_BRIGHT = "too_bright"
NO_LEVEL = "no_level"

BUILTIN_TITLES = {"time_fit": "Time of day", "colorful": "Colourful"}


def in_window(window: Mapping[str, str] | None, today: date) -> bool:
    """A `MM-DD` window holds today, wrapping the year end. No window always holds."""
    if not window:
        return True
    now = today.strftime("%m-%d")
    start, end = window["start"], window["end"]
    return start <= now <= end if start <= end else now >= start or now <= end


def in_hours(hours: Mapping[str, str] | None, clock: str) -> bool:
    """An `HH:MM` window holds the clock time, wrapping midnight. The end is excluded."""
    if not hours:
        return True
    start, end = hours["start"], hours["end"]
    return start <= clock < end if start < end else clock >= start or clock < end


def number(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


@dataclass(frozen=True, slots=True)
class Moment:
    """A local time to draw for. `sun` runs from -1 at solar midnight to 1 at solar noon, or is None when unknown.

    `in_season` answers for a seasonal mood: its live switch, or its dates.
    """

    when: datetime
    sun: float | None
    in_season: Callable[[str], bool]


@dataclass(slots=True)
class Candidate:
    """One scene of a playlist at one moment. `level` is its perceived brightness, None when it has none."""

    mood: str
    scene: str
    weight: float
    level: float | None
    state: str = FITS
    chance: float = 0.0


@dataclass(slots=True)
class Draw:
    """Every candidate, and the brightness window that sorted them. No target means brightness plays no part."""

    candidates: list[Candidate] = field(default_factory=list)
    target: float | None = None
    width: float | None = None

    @property
    def fitting(self) -> list[Candidate]:
        return [c for c in self.candidates if c.state == FITS]

    def mood_chances(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for c in self.fitting:
            out[c.mood] = out.get(c.mood, 0.0) + c.chance
        return out


# --- Brightness -------------------------------------------------------------------


def target_level(night: float, day: float, sun: float | None) -> float:
    """The perceived brightness to aim for at a sun position; 50 without one."""
    if sun is None:
        return 50
    c = min(max(sun, -1), 1)
    return round(night + (day - night) * (c + 1) / 2, 1)


def fit_width(levels: list[float], target: float, tolerance: float, min_pool: int) -> float:
    """Widen by 5 each side until `min_pool` levels fit or the window spans 0-100."""
    width = tolerance
    for k in range(21):
        width = tolerance + WIDEN * k
        fits = sum(1 for level in levels if abs(level - target) <= width)
        if fits >= min_pool or (target - width <= 0 and target + width >= 100):
            break
    return width


def _raw_level(bri: int, rgb: list[list[int]]) -> float:
    return bri / 254 * sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in rgb) / len(rgb)


def scene_levels(catalogue: Catalogue) -> dict[str, float]:
    """Perceived brightness per scene: the randomizer's table, and an estimate for a scene it lacks.

    The estimate is the scene's level times its palette's mean luma, on the
    scale of the table's brightest scene.
    """
    state = catalogue.defaults.area_state
    table: dict[str, float] = dict(state.randomizer["pn"]) if state is not None else {}
    raw = {k: _raw_level(s.bri, s.rgb) for k, s in catalogue.scenes.items() if s.rgb}
    top = max((v for k, v in raw.items() if k in table), default=0) or max(raw.values(), default=0) or 1
    return {**{k: float(min(100, round(v / top * 100))) for k, v in raw.items()}, **table}


# --- Drawing ----------------------------------------------------------------------


def _expand(catalogue: Catalogue, playlist: Playlist) -> list[tuple[str, str, PlaylistEntry | None, PlaylistEntry | None]]:
    """(mood, scene, mood entry, scene entry) in catalogue order. Names the catalogue lacks drop out, and so does Sleep."""
    out = []
    for mood, record in catalogue.moods.items():
        entry = playlist.moods.get(mood)
        for scene in record.scenes:
            own = playlist.scenes.get(f"{mood} / {scene}")
            if (entry is None and own is None) or scene == SCENE_SLEEP:
                continue
            out.append((mood, scene, entry, own))
    return out


def draw(catalogue: Catalogue, playlist: Playlist, moment: Moment, *, avoid: str = "", levels: Mapping[str, float] | None = None) -> Draw:
    """What the playlist can play at a moment.

    `avoid` is the scene showing now; it plays only when nothing else fits.
    A computed scene follows the sun by itself, so it fits at any brightness.
    """
    levels = scene_levels(catalogue) if levels is None else levels
    today, clock = moment.when.date(), moment.when.strftime("%H:%M")
    out = Draw()
    for mood, scene, group, own in _expand(catalogue, playlist):
        entries = [e for e in (group, own) if e is not None]
        c = Candidate(mood, scene, math.prod(e.weight for e in entries), None if mood in COMPUTED_MOODS else levels.get(scene))
        dated = [e.dates for e in entries if e.dates is not None]
        seasonal = catalogue.moods[mood].seasonal and not dated
        if c.weight <= 0:
            c.state = LEFT_OUT
        elif not all(in_window(d, today) for d in dated) or (seasonal and not moment.in_season(mood)):
            c.state = OUT_OF_SEASON
        elif not all(in_hours(e.hours, clock) for e in entries):
            c.state = OUT_OF_HOURS
        out.candidates.append(c)

    if (fit := playlist.brightness) is not None:
        out.target = target_level(fit["night"], fit["day"], moment.sun)
        pool = [c for c in out.fitting if c.mood not in COMPUTED_MOODS]
        out.width = fit_width([c.level for c in pool if c.level is not None], out.target, fit["tolerance"], fit["min_pool"])
        for c in pool:
            if c.level is None:
                c.state = NO_LEVEL
            elif abs(c.level - out.target) > out.width:
                c.state = TOO_DIM if c.level < out.target else TOO_BRIGHT

    _share(out, playlist, avoid)
    return out


def _share(out: Draw, playlist: Playlist, avoid: str) -> None:
    """Set each fitting candidate's chance."""
    playing = [c for c in out.fitting if c.scene != avoid] or out.fitting
    odds = {id(c): c.weight for c in playing}
    if playlist.spread == SPREAD_MOODS:
        for mood in {c.mood for c in playing}:
            group = [c for c in playing if c.mood == mood]
            inside = sum(c.weight for c in group)
            share = playlist.moods[mood].weight if mood in playlist.moods else max(c.weight for c in group)
            odds |= {id(c): share * c.weight / inside for c in group}
    total = sum(odds.values())
    for c in playing:
        c.chance = odds[id(c)] / total


def pick(rng: Any, out: Draw) -> Candidate | None:
    """One candidate by its chance, or None when nothing can play."""
    playing = [c for c in out.fitting if c.chance > 0]
    return rng.choices(playing, weights=[c.chance for c in playing])[0] if playing else None


# --- Randomizer modes as playlists -------------------------------------------------


def random_moods(catalogue: Catalogue) -> list[str]:
    """The moods the randomizer draws from: its own list, then every seasonal mood. The caller drops those out of season."""
    state, moods = catalogue.defaults.area_state, catalogue.moods
    listed = state.randomizer["base_moods"] if state is not None else []
    return [*(m for m in listed if m in moods and not moods[m].seasonal), *(m for m, record in moods.items() if record.seasonal)]


def builtin_playlists(catalogue: Catalogue) -> dict[str, Playlist]:
    """The `time_fit` and `colorful` modes, written as playlists. Empty without randomizer settings."""
    state = catalogue.defaults.area_state
    if state is None:
        return {}
    rand = state.randomizer
    moods = random_moods(catalogue)
    entries = lambda skip: {m: PlaylistEntry() for m in moods if m not in skip}  # noqa: E731
    fit = {"night": rand["fit"]["lo"], "day": rand["fit"]["hi"], "tolerance": rand["tolerance"], "min_pool": rand["min_pool"]}

    # The mode picks only scenes its brightness table holds.

    unrated = {f"{m} / {s}": PlaylistEntry(weight=0) for m in moods if m not in COMPUTED_MOODS for s in catalogue.moods[m].scenes if s not in rand["pn"]}
    return {
        "time_fit": Playlist(moods=entries(COMPUTED_MOODS), scenes=unrated, icon="mdi:sun-clock", spread=SPREAD_SCENES, brightness=fit),
        "colorful": Playlist(moods=entries(rand["neutral_moods"]), icon="mdi:palette-swatch-variant", spread=SPREAD_MOODS),
    }


def playlist_for_mode(catalogue: Catalogue, mode: Any) -> str:
    """The playlist that stands in for a randomizer mode, or ''."""
    return next((name for name, p in catalogue.playlists.items() if mode in p.modes), "")
