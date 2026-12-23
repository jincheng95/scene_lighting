"""Older storage layouts, brought to the current one.

`migrate` takes raw data from the store or an export. Each step looks for
the fields it moves, so data already in the current layout passes unchanged.
`settle` prepares an import that may be older than the live catalogue.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import copy
import logging
import math
from typing import Any

from ..const import COMPUTED_MOODS, SECTION_DEFAULTS, SECTION_MOODS, SECTION_PLAYLISTS, SECTION_SCENES, STORAGE_VERSION
from .schema import SPREAD_MOODS, SPREAD_SCENES, Catalogue, CatalogueError

_LOGGER = logging.getLogger(__name__)

type Read = Callable[[str], Any]

# The names and icons of the playlists that take over the two randomizer modes.

MODE_PLAYLISTS = {"time_fit": ("Time of day", "mdi:sun-clock"), "colorful": ("Colourful", "mdi:palette-swatch-variant")}

# Fields that named house helpers, scripts and slugs. Area state lives in the integration, so nothing reads them.

RETIRED = {
    "adaptive": ("area_helpers", "global_helpers", "fallback", "helper_slug_aliases"),
    "areas": ("tracker", "tracker_slug_aliases"),
    "sleep": ("mood_helper", "scene_helper", "helper_slug_aliases"),
    "state": ("backend",),
    "area_state": ("areas", "blank_option", "handshake_timeout", "keep_on_pattern", "tracker", "routes", "randomizer"),
    "pipeline": ("scripts",),
}
RETIRED_HELPERS = ("external_preset_change", "ha_preset_requests", "exact_preset_active")


def migrate(old_major: int, old_minor: int, data: dict[str, Any], read: Read | None = None) -> dict[str, Any]:
    """Stored data from an older layout, in the current layout.

    A newer major version never reaches here, because `Store` refuses it
    first. `read` answers a helper's state now.

    Layout 1.2 made the mood record alone say whether the mood is seasonal.
    Layout 1.3 moved the house's wiring inside:

    - The house limits are numbers. Each takes its helper's value now, or the
      old fallback while the helper has none.
    - The randomizer's perceived brightness became each scene's `level`, and
      its two modes became playlists.
    - Helper names, service routes and the state backend went.
    """
    if old_major != STORAGE_VERSION:
        raise CatalogueError("store", f"cannot migrate a version {old_major}.{old_minor} catalogue")
    data = copy.deepcopy(data)
    defaults = data.get(SECTION_DEFAULTS) or {}
    rand = (defaults.get("area_state") or {}).get("randomizer") or {}
    moods = data.get(SECTION_MOODS) or {}
    if old_minor < 2:
        for mood in rand.get("seasonal") or {}:
            if mood in moods:
                moods[mood]["seasonal"] = True
    if old_minor < 3:
        _limits(defaults.get("adaptive"), read)
        _randomizer(data, rand)
        for record, names in RETIRED.items():
            for name in names if defaults.get(record) else ():
                defaults[record].pop(name, None)
        for name in RETIRED_HELPERS:
            ((defaults.get("pipeline") or {}).get("helpers") or {}).pop(name, None)
    return data


def _limits(adaptive: dict[str, Any] | None, read: Read | None) -> None:
    """The house limits as numbers, from the helpers that held them."""
    if not adaptive or "fallback" not in adaptive or "limits" in adaptive:
        return
    helpers = adaptive.get("global_helpers") or {}
    held = {k: _whole(read(helpers[k]) if read and k in helpers else None) for k in adaptive["fallback"]}
    if missing := [k for k, v in held.items() if v is None]:
        _LOGGER.warning("House limits %s had no helper value, so they took the old fallback. Check them under Settings, Adaptive", ", ".join(missing))
    adaptive["limits"] = {k: adaptive["fallback"][k] if v is None else v for k, v in held.items()}


def _whole(value: Any) -> int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number) if math.isfinite(number) else None


def _randomizer(data: dict[str, Any], rand: Mapping[str, Any]) -> None:
    """Scene levels from the brightness table, and a playlist per mode that no playlist claims."""
    if not rand:
        return
    moods, scenes, levels = data.get(SECTION_MOODS) or {}, data.get(SECTION_SCENES) or {}, rand.get("pn") or {}
    for name, level in levels.items():
        if name in scenes:
            scenes[name].setdefault("level", level)
    playlists = dict(data.get(SECTION_PLAYLISTS) or {})
    claimed = {mode for p in playlists.values() for mode in p.get("modes") or ()}
    seasonal = [m for m, record in moods.items() if record.get("seasonal")]
    listed = [*(m for m in rand.get("base_moods") or () if m in moods and m not in seasonal), *seasonal]
    for mode, record in mode_records(rand, moods, listed).items():
        if mode in claimed or not record["moods"]:
            continue
        name, icon = MODE_PLAYLISTS[mode]
        while name in playlists:
            name += " (randomizer)"
        playlists[name] = {"icon": icon, **record, "modes": [mode]}
    if playlists:
        data[SECTION_PLAYLISTS] = playlists


def mode_records(rand: Mapping[str, Any], moods: Mapping[str, Any], listed: list[str]) -> dict[str, dict[str, Any]]:
    """What each randomizer mode drew, as playlist records."""
    levels, fit = rand.get("pn") or {}, rand.get("fit") or {}
    timed = [m for m in listed if m not in COMPUTED_MOODS]
    colourful = [m for m in listed if m not in (rand.get("neutral_moods") or ())]

    # The mode never picked a scene its brightness table lacked.

    unrated = {f"{m} / {s}": {"weight": 0} for m in timed for s in moods[m].get("scenes") or () if s not in levels}
    return {
        "time_fit": {
            "moods": {m: {"weight": 1} for m in timed},
            "scenes": unrated,
            "spread": SPREAD_SCENES,
            "brightness": {"night": fit.get("lo", 15), "day": fit.get("hi", 88), "tolerance": rand.get("tolerance", 15), "min_pool": rand.get("min_pool", 8)},
        },
        "colorful": {"moods": {m: {"weight": 1} for m in colourful}, "spread": SPREAD_MOODS},
    }


def settle(base: Catalogue, sections: dict[str, Any], minor: int, read: Read | None = None) -> dict[str, Any]:
    """Imported raw sections of layout 1.`minor`, made safe to replace the live ones.

    An old export cannot carry what later layouts added. A mood keeps the live
    seasonal flag, a scene its live level and the house its live limits. Old randomizer settings add
    levels and playlists only where the live catalogue has none, so an old
    `defaults` file can bring the scenes and playlists sections along.
    """
    live = base.to_dict()
    old = copy.deepcopy(sections)
    try:
        if minor < 2 and SECTION_MOODS in old:
            for name, record in (old[SECTION_MOODS] or {}).items():
                if live[SECTION_MOODS].get(name, {}).get("seasonal"):
                    record.setdefault("seasonal", True)
        if minor < 3 and SECTION_SCENES in old:
            for name, record in (old[SECTION_SCENES] or {}).items():
                if (level := live[SECTION_SCENES].get(name, {}).get("level")) is not None:
                    record.setdefault("level", level)
        if minor < 3 and (adaptive := (old.get(SECTION_DEFAULTS) or {}).get("adaptive")):
            if limits := (live[SECTION_DEFAULTS].get("adaptive") or {}).get("limits"):
                adaptive.setdefault("limits", limits)
        moved = migrate(STORAGE_VERSION, minor, {**live, **old}, read)
    except (AttributeError, KeyError, TypeError):
        return sections  # Malformed records; validation names the fault.
    return {k: v for k, v in moved.items() if k in sections or v != live.get(k)}
