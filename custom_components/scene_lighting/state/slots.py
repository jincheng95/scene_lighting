"""Slots of area state and the entity ids that name them.

A slot is one value: a zone's tracker or keep override, an area's mood or
scene, a WLED bookkeeping text. `Refs` maps every entity id that has ever
named a slot onto it, so a caller that still sends an old helper's id reaches
the slot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.const import LIGHT_LUX, PERCENTAGE, UnitOfTemperature

from ..catalogue.schema import BOUND_KEYS, Catalogue, LightingArea

TRACKER = "tracker"
KEEP_ON = "keep_on"
KEEP_OFF = "keep_off"
KEEPS = (KEEP_ON, KEEP_OFF)
BOUND = "bound"
MOOD = "mood"
SCENE = "scene"
LUX_THRESHOLD = "lux_threshold"
PRE_SLEEP = "pre_sleep"
WLED = "wled"
SEASON = "season"

WLED_TEXTS = ("external_preset_change", "ha_preset_requests", "exact_preset_active")

# (min, max, step, unit) per number slot: the threshold, then each bound by name.

NUMBER_RANGES: dict[str, tuple[float, float, float, str]] = {
    LUX_THRESHOLD: (0, 10000, 1, LIGHT_LUX),
    "min_brightness": (0, 100, 1, PERCENTAGE),
    "max_brightness": (0, 100, 1, PERCENTAGE),
    "min_kelvin": (0, 10000, 50, UnitOfTemperature.KELVIN),
    "max_kelvin": (0, 10000, 50, UnitOfTemperature.KELVIN),
}


@dataclass(frozen=True, slots=True)
class Slot:
    """One value of area state. `name` is a bound key, a WLED text or a seasonal mood."""

    kind: str
    area: str = ""
    zone: str = ""
    name: str = ""

    @property
    def key(self) -> str:
        return "/".join(p for p in (self.kind, self.area, self.zone, self.name) if p)


EXTERNAL_PRESET, PRESET_REQUESTS, EXACT_ACTIVE = (Slot(WLED, name=name) for name in WLED_TEXTS)


def zone_slots(key: str, zone: str) -> list[Slot]:
    return [Slot(TRACKER, key, zone), Slot(KEEP_ON, key, zone), Slot(KEEP_OFF, key, zone), *(Slot(BOUND, key, zone, b) for b in BOUND_KEYS)]


def area_slots(key: str, area: LightingArea) -> list[Slot]:
    out = [Slot(MOOD, key), Slot(SCENE, key), Slot(LUX_THRESHOLD, key), Slot(PRE_SLEEP, key)]
    for zone in area.ha_areas:
        out += zone_slots(key, zone)
    return out


def legacy_ids(key: str, area: LightingArea) -> dict[Slot, str]:
    """The helper that held each slot of an area before, from its `legacy` block."""
    legacy = area.legacy
    out = {Slot(kind, key): legacy[kind] for kind in (MOOD, SCENE, LUX_THRESHOLD, PRE_SLEEP) if kind in legacy}
    for kind, name in ((TRACKER, "trackers"), (KEEP_ON, KEEP_ON), (KEEP_OFF, KEEP_OFF)):
        out |= {Slot(kind, key, zone): entity for zone, entity in legacy.get(name, {}).items()}
    for zone, bounds in legacy.get("bounds", {}).items():
        out |= {Slot(BOUND, key, zone, name): entity for name, entity in bounds.items()}
    return out


@dataclass(slots=True)
class Refs:
    """The slots of one catalogue and the ids that name them.

    - `alias` maps each slot's key, and the helper that held it before, onto
      the slot.
    - `legacy` is that helper per slot.
    - `zone_of` maps a HA area id onto its lighting area.
    """

    alias: dict[str, Slot] = field(default_factory=dict)
    legacy: dict[Slot, str] = field(default_factory=dict)
    zone_of: dict[str, str] = field(default_factory=dict)
    slots: list[Slot] = field(default_factory=list)

    @classmethod
    def build(cls, catalogue: Catalogue) -> Refs:
        refs = cls()
        for key, area in catalogue.areas.items():
            refs.slots += area_slots(key, area)
            refs.legacy |= legacy_ids(key, area)
            refs.zone_of |= dict.fromkeys(area.ha_areas, key)
        refs.slots += [Slot(WLED, name=name) for name in WLED_TEXTS]
        refs.slots += [Slot(SEASON, name=mood) for mood, record in catalogue.moods.items() if record.seasonal]
        refs.alias = {entity: slot for slot, entity in refs.legacy.items()} | {slot.key: slot for slot in refs.slots}
        return refs

    def slot(self, entity_id: Any) -> Slot | None:
        return self.alias.get(entity_id) if isinstance(entity_id, str) else None
