"""Slots of area state and the entity ids that name them.

A slot is one value: a zone's tracker or keep override, an area's mood or
scene, a WLED bookkeeping text. `Refs` maps every entity id that has ever
named a slot onto it. Those are the legacy helpers the catalogue lists, the
ids the catalogue's templates build, and the integration's own entities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.const import LIGHT_LUX, PERCENTAGE, UnitOfTemperature

from ..adaptive import helper_slug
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

    @classmethod
    def from_key(cls, key: str) -> Slot:
        kind, *rest = key.split("/")
        if kind in (WLED, SEASON):
            return cls(kind, name=rest[0])
        if kind == BOUND:
            return cls(kind, rest[0], rest[1], rest[2])
        if kind in (TRACKER, *KEEPS):
            return cls(kind, rest[0], rest[1])
        return cls(kind, rest[0])


def zone_slots(key: str, zone: str) -> list[Slot]:
    return [Slot(TRACKER, key, zone), Slot(KEEP_ON, key, zone), Slot(KEEP_OFF, key, zone), *(Slot(BOUND, key, zone, b) for b in BOUND_KEYS)]


def area_slots(key: str, area: LightingArea) -> list[Slot]:
    out = [Slot(MOOD, key), Slot(SCENE, key), Slot(LUX_THRESHOLD, key), Slot(PRE_SLEEP, key)]
    for zone in area.ha_areas:
        out += zone_slots(key, zone)
    return out


@dataclass(slots=True)
class Refs:
    """Entity ids per slot for one catalogue.

    - `twin` is the legacy helper a slot mirrors, from the area's `legacy` block
      or the pipeline and randomizer helpers.
    - `alias` maps every id that names a slot, twins and template ids included.
    - `zone_of` maps a HA area id onto its lighting area.
    """

    twin: dict[Slot, str] = field(default_factory=dict)
    alias: dict[str, Slot] = field(default_factory=dict)
    zone_of: dict[str, str] = field(default_factory=dict)
    slots: list[Slot] = field(default_factory=list)

    @classmethod
    def build(cls, catalogue: Catalogue) -> Refs:
        refs = cls()
        defaults = catalogue.defaults
        for key, area in catalogue.areas.items():
            refs.slots += area_slots(key, area)
            legacy = area.legacy
            for zone in area.ha_areas:
                refs.zone_of[zone] = key
                if defaults.areas is not None:
                    refs._alias(defaults.areas.tracker.format(slug=defaults.areas.tracker_slug_aliases.get(zone, zone)), Slot(TRACKER, key, zone))
                if defaults.adaptive is not None:
                    slug = helper_slug(defaults.adaptive, zone)
                    for b in BOUND_KEYS:
                        refs._alias(defaults.adaptive.area_helpers[b].format(slug=slug), Slot(BOUND, key, zone, b))
                if defaults.sleep is not None:
                    for kind in (MOOD, SCENE):
                        refs._alias(defaults.sleep.helper(kind, zone), Slot(kind, key))
                if defaults.area_state is not None and zone in defaults.area_state.areas:
                    row = defaults.area_state.areas[zone]
                    refs._alias(row["mood"], Slot(MOOD, key))
                    refs._alias(row["scene"], Slot(SCENE, key))
                    refs._alias(defaults.area_state.keep_on_pattern.format(slug=zone), Slot(KEEP_ON, key, zone))
                for kind in (TRACKER, *KEEPS):
                    if zone in legacy.get(f"{kind}s" if kind == TRACKER else kind, {}):
                        refs._twin(legacy[f"{kind}s" if kind == TRACKER else kind][zone], Slot(kind, key, zone))
                for b, entity in legacy.get("bounds", {}).get(zone, {}).items():
                    refs._twin(entity, Slot(BOUND, key, zone, b))
            for kind in (MOOD, SCENE, LUX_THRESHOLD, PRE_SLEEP):
                if kind in legacy:
                    refs._twin(legacy[kind], Slot(kind, key))
        if defaults.pipeline is not None:
            for name in WLED_TEXTS:
                refs.slots.append(Slot(WLED, name=name))
                refs._twin(defaults.pipeline.helpers[name], Slot(WLED, name=name))
        if defaults.area_state is not None:
            for mood, toggle in defaults.area_state.randomizer.get("seasonal", {}).items():
                refs.slots.append(Slot(SEASON, name=mood))
                refs._twin(toggle, Slot(SEASON, name=mood))
        for mood, record in catalogue.moods.items():
            if record.seasonal and Slot(SEASON, name=mood) not in refs.slots:
                refs.slots.append(Slot(SEASON, name=mood))
        return refs

    def _alias(self, entity_id: Any, slot: Slot) -> None:
        if entity_id:
            self.alias.setdefault(str(entity_id), slot)

    def _twin(self, entity_id: str, slot: Slot) -> None:
        self.twin[slot] = entity_id
        self.alias[entity_id] = slot

    def slot(self, entity_id: Any) -> Slot | None:
        return self.alias.get(entity_id) if isinstance(entity_id, str) else None

    def ref(self, slot: Slot) -> str:
        """The helper id the `helpers` backend reads and writes for a slot, or ''."""
        if slot in self.twin:
            return self.twin[slot]
        return next((e for e, s in self.alias.items() if s == slot), "")
