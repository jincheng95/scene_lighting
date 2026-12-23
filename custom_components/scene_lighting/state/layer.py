"""The state layer: every read and write of area state.

A slot's value lives here, is saved to `.storage`, and is published by the
integration's entities. The painters and services address a slot by its
`Slot`. A caller's entity id may name one too: the published entity, or the
helper that held the slot before. An id that names no slot is read and
written as a plain entity.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..catalogue.schema import BOUND_KEYS, Catalogue, StateSettings
from ..const import DOMAIN, MOOD_ADAPTIVE, SCENE_SLEEP, STATE_STORAGE_KEY, STATE_STORAGE_VERSION
from ..filters import to_float
from ..hassview import states
from ..steps import guard
from .slots import BOUND, KEEP_OFF, KEEP_ON, KEEPS, LUX_THRESHOLD, MOOD, SCENE, SEASON, Refs, Slot

DATA_LAYER = f"{DOMAIN}_state_layer"
SIGNAL_SLOT = f"{DOMAIN}_slot"
MISSING = (STATE_UNKNOWN, STATE_UNAVAILABLE)
ON, OFF = "on", "off"

# What a helper reads while it has no pick, the blank option of an emptied select included.

NO_VALUE = (*MISSING, "", "—")
SAVE_DELAY = 1

# The service each writable domain takes, and how the value travels.

WRITES: dict[str, Callable[[str], tuple[str, dict[str, Any] | None]]] = {
    "input_text": lambda v: ("set_value", {"value": v}),
    "text": lambda v: ("set_value", {"value": v}),
    "input_select": lambda v: ("select_option", {"option": v}),
    "select": lambda v: ("select_option", {"option": v}),
    "input_number": lambda v: ("set_value", {"value": v}),
    "number": lambda v: ("set_value", {"value": v}),
    "input_boolean": lambda v: ("turn_on" if v == ON else "turn_off", None),
    "switch": lambda v: ("turn_on" if v == ON else "turn_off", None),
}


def write_call(entity_id: Any, value: Any, domain: str = "input_text") -> tuple[str, str, dict[str, Any] | None]:
    """(domain, service, data) that writes `value` to a plain entity.

    A falsy id keeps the caller's `domain`, so the call is a no-op. A domain
    that takes no such write raises `ServiceValidationError`.
    """
    if entity_id:
        domain = str(entity_id).split(".", 1)[0]
    if domain not in WRITES:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_a_helper", translation_placeholders={"entity_id": str(entity_id)})
    service, data = WRITES[domain](value)
    return domain, service, data


async def entity_write(run: Any, entity_id: Any, value: Any, *, coe: bool, domain: str = "input_text") -> None:
    """Write a plain entity. A refused domain goes through the step guard, as a failed call does."""
    try:
        call = write_call(entity_id, text(value), domain)
    except ServiceValidationError as err:
        await guard(_raise(err), coe)
        return
    target_domain, service, data = call
    await run.call(target_domain, service, data, entities=entity_id, coe=coe)


async def _raise(err: Exception) -> None:
    raise err


def text(value: Any) -> str:
    """A value as the slot stores it: the string a state shows."""
    if isinstance(value, bool):
        return ON if value else OFF
    return str(value)


class StateLayer:
    """Area state for one config entry."""

    def __init__(self, hass: HomeAssistant, catalogue: Callable[[], Catalogue]) -> None:
        self.hass = hass
        self._catalogue = catalogue
        self._storage: Store[dict[str, Any]] = Store(hass, STATE_STORAGE_VERSION, STATE_STORAGE_KEY)
        self.values: dict[str, str] = {}
        self.seeded: set[str] = set()
        self.meta: dict[str, dict[str, Any]] = {}
        self.refs = Refs()
        self.published: dict[str, Slot] = {}
        self.entity_of: dict[Slot, str] = {}
        self.hooks: list[Callable[[Slot, str, str, str], None]] = []
        self.forwarded = False

    # --- Setup --------------------------------------------------------------

    @property
    def catalogue(self) -> Catalogue:
        return self._catalogue()

    @property
    def settings(self) -> StateSettings:
        return self.catalogue.defaults.state_or_default

    async def async_load(self) -> None:
        data = await self._storage.async_load() or {}
        self.values = dict(data.get("values", {}))
        self.meta = {k: dict(v) for k, v in data.get("meta", {}).items()}
        self.reconfigure()

    async def async_save(self) -> None:
        await self._storage.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {"values": dict(self.values), "meta": {k: dict(v) for k, v in self.meta.items()}}

    @callback
    def reconfigure(self) -> None:
        """Rebuild the refs from the catalogue and fill the slots it added."""
        self.refs = Refs.build(self.catalogue)
        self._seed()

    def _seed(self) -> None:
        """Starting values for slots the layer has never held: the old helper's value, else a default.

        An entity's restored state may still replace a seeded value.
        """
        catalogue = self.catalogue
        for slot in self.refs.slots:
            if slot.key in self.values:
                continue
            helper = self.hass.states.get(self.refs.legacy.get(slot, ""))
            if helper is not None and helper.state not in NO_VALUE:
                self.values[slot.key] = helper.state
            elif slot.kind in KEEPS:
                self.values[slot.key] = OFF
            elif slot.kind == LUX_THRESHOLD:
                self.values[slot.key] = text(catalogue.areas[slot.area].lux_threshold)
            elif slot.kind == MOOD and MOOD_ADAPTIVE in catalogue.moods:
                self.values[slot.key] = MOOD_ADAPTIVE
            elif slot.kind == SCENE and catalogue.moods.get(MOOD_ADAPTIVE) and catalogue.moods[MOOD_ADAPTIVE].scenes:
                self.values[slot.key] = catalogue.moods[MOOD_ADAPTIVE].scenes[0]
            if slot.key in self.values:
                self.seeded.add(slot.key)

    # --- Reads -------------------------------------------------------------

    def slot_of(self, entity_id: Any) -> Slot | None:
        """The slot an id names, or None."""
        if not isinstance(entity_id, str):
            return None
        return self.published.get(entity_id) or self.refs.slot(entity_id)

    def get(self, slot: Slot) -> str:
        return self.values.get(slot.key, STATE_UNKNOWN)

    def read(self, entity_id: Any) -> str:
        """`states(entity_id)` for any id, answered by the layer for its slots."""
        slot = self.slot_of(entity_id)
        return states(self.hass, entity_id) if slot is None else self.get(slot)

    def changed_at(self, entity_id: Any) -> datetime | None:
        """When the value last changed."""
        slot = self.slot_of(entity_id)
        if slot is None:
            state = self.hass.states.get(str(entity_id))
            return None if state is None else state.last_changed
        stamp = self.meta.get(slot.key, {}).get("changed")
        return dt_util.parse_datetime(stamp) if stamp else None

    def zone_slot(self, kind: str, zone: Any) -> Slot | None:
        """A HA area's slot of one kind, or None outside every lighting area. Mood and scene belong to the whole lighting area."""
        key = self.refs.zone_of.get(zone) if isinstance(zone, str) else None
        if key is None:
            return None
        return Slot(kind, key) if kind in (MOOD, SCENE) else Slot(kind, key, zone)

    def picked(self, zone: Any) -> tuple[str, str] | None:
        """A HA area's mood and scene, or None while either is unset."""
        mood, scene = self.zone_slot(MOOD, zone), self.zone_slot(SCENE, zone)
        if mood is None or scene is None:
            return None
        pick = (self.get(mood), self.get(scene))
        return None if any(v in (*MISSING, "") for v in pick) else pick

    def bounds(self, zone: Any) -> dict[str, str]:
        """The Adaptive limits a HA area sets for itself. 0 leaves a limit to the house."""
        key = self.refs.zone_of.get(zone) if isinstance(zone, str) else None
        if key is None:
            return {}
        held = {b: self.get(Slot(BOUND, key, zone, b)) for b in BOUND_KEYS}
        return {b: v for b, v in held.items() if to_float(v, 0) > 0}

    def mood_options(self) -> list[str]:
        moods = self.catalogue.moods
        return [m for m, record in moods.items() if not record.seasonal or self.get(Slot(SEASON, name=m)) == ON]

    def scene_options(self, area: str, mood: str | None = None) -> list[str]:
        catalogue = self.catalogue
        mood = self.get(Slot(MOOD, area)) if mood is None else mood
        record = catalogue.moods.get(mood)
        scenes = list(record.scenes) if record is not None else []
        if mood == MOOD_ADAPTIVE and catalogue.areas[area].sleep and SCENE_SLEEP not in scenes:
            scenes.append(SCENE_SLEEP)
        return scenes

    def watch_ids(self, ids: list[str]) -> list[str]:
        """Ids whose state changes follow these ids, published entities included."""
        out = list(ids)
        for entity_id in ids:
            slot = self.slot_of(entity_id)
            if slot is not None and slot in self.entity_of:
                out.append(self.entity_of[slot])
        return list(dict.fromkeys(out))

    # --- Writes ------------------------------------------------------------

    @callback
    def set(self, slot: Slot, value: Any, *, source: str = "") -> bool:
        """Hold a new value and tell the entities. Returns False when nothing changed."""
        return self.set_many([(slot, value)], source=source)

    @callback
    def set_many(self, items: list[tuple[Slot, Any]], *, source: str = "") -> bool:
        """Hold several values at once. Hooks and entities hear of them only after all are held.

        A mood and scene set together never show the scene outside the new mood's list.
        """
        changed: list[tuple[Slot, str, str]] = []
        stamp = dt_util.utcnow().isoformat()
        for slot, value in items:
            self.seeded.discard(slot.key)
            new = text(value)
            old = self.values.get(slot.key, STATE_UNKNOWN)
            if new == old:
                continue
            self.values[slot.key] = new
            self.meta[slot.key] = {"changed": stamp, "source": source}
            changed.append((slot, old, new))
        if not changed:
            return False
        self._storage.async_delay_save(self._data, SAVE_DELAY)
        for slot, old, new in changed:
            for hook in list(self.hooks):
                hook(slot, old, new, source)
        async_dispatcher_send(self.hass, SIGNAL_SLOT, frozenset(slot.key for slot, _, _ in changed))
        return True

    async def write(self, run: Any, entity_id: Any, value: Any, *, coe: bool = False, source: str = "", domain: str = "input_text") -> None:
        """Hold a value for the slot an id names, or write a plain entity."""
        slot = self.slot_of(entity_id)
        if slot is None:
            await entity_write(run, entity_id, value, coe=coe, domain=domain)
            return
        self.set(slot, value, source=source or "write")

    @callback
    def set_keep(self, slot: Slot, on: bool, *, source: str) -> None:
        """Set a keep override. Turning one kind on turns the other off first."""
        if on:
            self.set(Slot(KEEP_OFF if slot.kind == KEEP_ON else KEEP_ON, slot.area, slot.zone), OFF, source=source)
        self.set(slot, on, source=source)

    def id_for(self, slot: Slot) -> str:
        """The id that names a slot: its published entity, else its key."""
        return self.entity_of.get(slot) or slot.key

    def area_key(self, name: Any) -> str | None:
        """The lighting area a name means: its key, or one of its HA areas."""
        areas = self.catalogue.areas
        if name in areas:
            return str(name)
        return self.refs.zone_of.get(name) if isinstance(name, str) else None

    def zones(self, name: str) -> list[str]:
        """The HA areas a known name covers: one HA area, or every area of a lighting area."""
        return [name] if name in self.refs.zone_of else list(self.catalogue.areas[name].ha_areas)


@callback
def layer_of(hass: HomeAssistant) -> StateLayer | None:
    return hass.data.get(DATA_LAYER)


def read(hass: HomeAssistant, entity_id: Any) -> str:
    """`states()` through the layer when one is loaded."""
    layer = layer_of(hass)
    return states(hass, entity_id) if layer is None else layer.read(entity_id)


async def write(run: Any, entity_id: Any, value: Any, *, coe: bool = False, source: str = "", domain: str = "input_text") -> None:
    """A write through the layer when one is loaded. `domain` serves a falsy id, whose write is a no-op."""
    layer = layer_of(run.hass)
    if layer is None:
        await entity_write(run, entity_id, value, coe=coe, domain=domain)
        return
    await layer.write(run, entity_id, value, coe=coe, source=source, domain=domain)


def changed_at(hass: HomeAssistant, entity_id: Any) -> datetime | None:
    layer = layer_of(hass)
    if layer is None:
        state = hass.states.get(str(entity_id))
        return None if state is None else state.last_changed
    return layer.changed_at(entity_id)


def watch_ids(hass: HomeAssistant, ids: list[str]) -> list[str]:
    layer = layer_of(hass)
    return list(dict.fromkeys(ids)) if layer is None else layer.watch_ids(ids)


def get(hass: HomeAssistant, slot: Slot | None) -> str:
    """A slot's value, `unknown` without a layer or a slot."""
    layer = layer_of(hass)
    return STATE_UNKNOWN if layer is None or slot is None else layer.get(slot)


def id_for(hass: HomeAssistant, slot: Slot | None) -> str:
    """The id that names a slot, or ''."""
    layer = layer_of(hass)
    return "" if layer is None or slot is None else layer.id_for(slot)


def zone_slot(hass: HomeAssistant, kind: str, zone: Any) -> Slot | None:
    layer = layer_of(hass)
    return None if layer is None else layer.zone_slot(kind, zone)


def picked(hass: HomeAssistant, zone: Any) -> tuple[str, str] | None:
    layer = layer_of(hass)
    return None if layer is None else layer.picked(zone)


def bounds(hass: HomeAssistant, zone: Any) -> dict[str, str]:
    layer = layer_of(hass)
    return {} if layer is None else layer.bounds(zone)


def set_slot(hass: HomeAssistant, slot: Slot, value: Any, *, source: str = "write") -> None:
    if (layer := layer_of(hass)) is not None:
        layer.set(slot, value, source=source)
