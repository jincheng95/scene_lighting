"""The state layer: every read and write of area state.

The backend in `defaults.state` decides where a slot's value lives.

- `helpers`: in the helper entity. Reads are `states()`, writes are the
  helper's own service call, exactly as before.
- `mirror`: in the layer, kept equal to the legacy helper both ways. A write
  goes to the helper first and the layer adopts the change; a change anyone
  makes to the helper is adopted inside the same state-changed event.
- `entities`: in the layer alone. Legacy helpers are neither read nor written.

An id that names no slot of a declared area is read and written as a helper
under every backend. The layer saves its values to `.storage` and the
integration's entities publish them.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import logging
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..catalogue.schema import Catalogue, StateSettings
from ..const import BACKEND_HELPERS, BACKEND_MIRROR, DOMAIN, MOOD_ADAPTIVE, SCENE_SLEEP, STATE_STORAGE_KEY, STATE_STORAGE_VERSION
from ..hassview import state_attr, states
from ..steps import guard
from .slots import BOUND, KEEP_OFF, KEEP_ON, KEEPS, LUX_THRESHOLD, MOOD, SCENE, SEASON, Refs, Slot

_LOGGER = logging.getLogger(__package__)

DATA_LAYER = f"{DOMAIN}_state_layer"
SIGNAL_SLOT = f"{DOMAIN}_slot"
MISSING = (STATE_UNKNOWN, STATE_UNAVAILABLE)
ON, OFF = "on", "off"
SAVE_DELAY = 1

# The service each helper domain takes for a write, and how the value travels.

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


def legacy_call(entity_id: Any, value: Any, domain: str = "input_text") -> tuple[str, str, dict[str, Any] | None]:
    """(domain, service, data) that writes `value` to a helper.

    A falsy id keeps the caller's `domain`, so the call stays the no-op it
    always was. A domain no helper write knows raises `ServiceValidationError`.
    """
    if entity_id:
        domain = str(entity_id).split(".", 1)[0]
    if domain not in WRITES:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_a_helper", translation_placeholders={"entity_id": str(entity_id)})
    service, data = WRITES[domain](value)
    return domain, service, data


async def legacy_write(run: Any, entity_id: Any, value: Any, *, coe: bool, domain: str = "input_text") -> None:
    """Write a helper as before. A refused domain goes through the step guard, as a failed call does."""
    try:
        call = legacy_call(entity_id, text(value), domain)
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
        self.meta: dict[str, dict[str, Any]] = {}
        self.refs = Refs()
        self.published: dict[str, Slot] = {}
        self.entity_of: dict[Slot, str] = {}
        self._unsub: CALLBACK_TYPE | None = None
        self.hooks: list[Callable[[Slot, str, str, str], None]] = []
        self.forwarded = False
        self._waiting: set[Slot] = set()

    # --- Setup --------------------------------------------------------------

    @property
    def catalogue(self) -> Catalogue:
        return self._catalogue()

    @property
    def settings(self) -> StateSettings:
        return self.catalogue.defaults.state_or_default

    @property
    def backend(self) -> str:
        return self.settings.backend if self.catalogue.areas else BACKEND_HELPERS

    @property
    def managed(self) -> bool:
        return self.backend != BACKEND_HELPERS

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
        """Rebuild the refs from the catalogue and follow the legacy helpers in `mirror`."""
        self.refs = Refs.build(self.catalogue)
        self.stop()
        if not self.managed:
            return
        self._seed()
        self._waiting = set()
        if self.backend == BACKEND_MIRROR and self.refs.twin:

            # A helper that has not loaded yet keeps the stored value until it shows a real one.

            for slot, entity_id in self.refs.twin.items():
                state = self.hass.states.get(entity_id)
                if state is None or state.state in MISSING:
                    self._waiting.add(slot)
                else:
                    self._adopt(slot, state)
            self._unsub = async_track_state_change_event(self.hass, list(self.refs.twin.values()), self._legacy_changed)

    @callback
    def stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    def _seed(self) -> None:
        """Starting values for slots the layer has never held."""
        catalogue = self.catalogue
        for slot in self.refs.slots:
            if slot.key in self.values:
                continue
            if slot.kind in KEEPS:
                self.values[slot.key] = OFF
            elif slot.kind == LUX_THRESHOLD:
                self.values[slot.key] = text(catalogue.areas[slot.area].lux_threshold)
            elif slot.kind == MOOD and MOOD_ADAPTIVE in catalogue.moods:
                self.values[slot.key] = MOOD_ADAPTIVE
            elif slot.kind == SCENE and catalogue.moods.get(MOOD_ADAPTIVE) and catalogue.moods[MOOD_ADAPTIVE].scenes:
                self.values[slot.key] = catalogue.moods[MOOD_ADAPTIVE].scenes[0]

    # --- Mirror ------------------------------------------------------------

    @callback
    def _legacy_changed(self, event: Event[EventStateChangedData]) -> None:
        slot = self.refs.alias.get(event.data["entity_id"])
        if slot is not None:
            self._adopt(slot, event.data["new_state"])

    @callback
    def _adopt(self, slot: Slot, state: Any) -> None:
        """Take a legacy helper's value. Echoes of our own writes change nothing.

        A missing value is taken only once the helper has shown a real one.
        """
        value = STATE_UNKNOWN if state is None else state.state
        if slot in self._waiting:
            if value in MISSING:
                return
            self._waiting.discard(slot)
        if slot.kind == SCENE and value == self.blank:
            return
        self.set(slot, value, source="legacy")

    @property
    def blank(self) -> str:
        area_state = self.catalogue.defaults.area_state
        return area_state.blank_option if area_state is not None else ""

    # --- Reads -------------------------------------------------------------

    def slot_of(self, entity_id: Any) -> Slot | None:
        """The slot an id names, when the layer holds it."""
        if not self.managed or not isinstance(entity_id, str):
            return None
        return self.published.get(entity_id) or self.refs.slot(entity_id)

    def get(self, slot: Slot) -> str:
        return self.values.get(slot.key, STATE_UNKNOWN)

    def read(self, entity_id: Any) -> str:
        """`states(entity_id)` for any id, answered by the layer for its slots."""
        slot = self.slot_of(entity_id)
        if slot is None:
            return states(self.hass, entity_id)

        # Under `mirror` the helper answers, because adoption runs a loop turn later.

        if self.backend == BACKEND_MIRROR and slot in self.refs.twin:
            return states(self.hass, self.refs.twin[slot])
        value = self.get(slot)
        if slot.kind == BOUND and value in ("0", "0.0"):
            return STATE_UNKNOWN
        return value

    def changed_at(self, entity_id: Any) -> datetime | None:
        """When the value last changed."""
        slot = self.slot_of(entity_id)
        if slot is None or (self.backend == BACKEND_MIRROR and slot in self.refs.twin):
            state = self.hass.states.get(self.refs.twin.get(slot, str(entity_id)) if slot else str(entity_id))
            return None if state is None else state.last_changed
        stamp = self.meta.get(slot.key, {}).get("changed")
        return dt_util.parse_datetime(stamp) if stamp else None

    def options(self, entity_id: Any) -> list[str]:
        """The options a mood or scene select offers."""
        slot = self.slot_of(entity_id)
        if slot is None or (self.backend == BACKEND_MIRROR and slot in self.refs.twin):
            ref = self.refs.twin.get(slot, entity_id) if slot is not None else entity_id
            return list(state_attr(self.hass, ref, "options") or [])
        if slot.kind == MOOD:
            return self.mood_options()
        return self.scene_options(slot.area)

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
        """Write a slot through the backend, or a helper as before."""
        slot = self.slot_of(entity_id)
        if slot is None:
            await legacy_write(run, entity_id, value, coe=coe, domain=domain)
            return
        await self.write_slot(run, slot, value, coe=coe, source=source)

    async def write_keep(self, run: Any, slot: Slot, on: bool, *, source: str) -> None:
        """Set a keep override. Turning one kind on turns the other off first, as the override toggle does."""
        if on:
            other = self.id_for(Slot(KEEP_OFF if slot.kind == KEEP_ON else KEEP_ON, slot.area, slot.zone))
            if other and self.read(other) == ON:
                await self.write(run, other, OFF, source=source, domain="input_boolean")
        await self.write(run, self.id_for(slot), ON if on else OFF, source=source, domain="input_boolean")

    async def write_slot(self, run: Any, slot: Slot, value: Any, *, coe: bool = False, source: str = "") -> None:
        """Write a held slot: through its legacy helper first under `mirror`."""
        twin = self.refs.twin.get(slot)
        if self.backend == BACKEND_MIRROR and twin:
            try:
                domain, service, data = legacy_call(twin, text(value))
                await run.call(domain, service, data, entities=twin)
            except Exception:
                if not coe:
                    raise
                _LOGGER.warning("Continuing after a failed write to %s", twin)
                return
        self.set(slot, value, source=source or "write")

    def id_for(self, slot: Slot) -> str:
        """The id that names a slot: the published entity, else its helper."""
        return self.entity_of.get(slot) or self.refs.ref(slot)

    def area_key(self, name: Any) -> str | None:
        """The lighting area a name means: its key, or one of its HA areas."""
        areas = self.catalogue.areas
        if name in areas:
            return str(name)
        return self.refs.zone_of.get(name) if isinstance(name, str) else None

    def zones(self, name: str) -> list[str]:
        """The HA areas a known name covers: one HA area, or every area of a lighting area."""
        return [name] if name in self.refs.zone_of else list(self.catalogue.areas[name].ha_areas)

    def mirror_view(self) -> dict[str, Any]:
        """Mirrored slots whose value differs from their legacy helper, for diagnostics."""
        out: dict[str, Any] = {}
        if self.backend != BACKEND_MIRROR:
            return out
        for slot, entity_id in self.refs.twin.items():
            shown = states(self.hass, entity_id)
            if shown not in MISSING and shown != self.get(slot) and not (slot.kind == SCENE and shown == self.blank):
                out[slot.key] = {"layer": self.get(slot), "legacy": shown}
        return out


@callback
def layer_of(hass: HomeAssistant) -> StateLayer | None:
    return hass.data.get(DATA_LAYER)


def read(hass: HomeAssistant, entity_id: Any) -> str:
    """`states()` through the layer when one is loaded."""
    layer = layer_of(hass)
    return states(hass, entity_id) if layer is None else layer.read(entity_id)


def is_on(hass: HomeAssistant, entity_id: Any, value: str = ON) -> bool:
    return read(hass, entity_id) == value


async def write(run: Any, entity_id: Any, value: Any, *, coe: bool = False, source: str = "", domain: str = "input_text") -> None:
    """A helper write through the layer when one is loaded. `domain` serves a falsy id, as the call it replaces did."""
    layer = layer_of(run.hass)
    if layer is None:
        await legacy_write(run, entity_id, value, coe=coe, domain=domain)
        return
    await layer.write(run, entity_id, value, coe=coe, source=source, domain=domain)


def options(hass: HomeAssistant, entity_id: Any) -> list[str]:
    layer = layer_of(hass)
    return list(state_attr(hass, entity_id, "options") or []) if layer is None else layer.options(entity_id)


def changed_at(hass: HomeAssistant, entity_id: Any) -> datetime | None:
    layer = layer_of(hass)
    if layer is None:
        state = hass.states.get(str(entity_id))
        return None if state is None else state.last_changed
    return layer.changed_at(entity_id)


def watch_ids(hass: HomeAssistant, ids: list[str]) -> list[str]:
    layer = layer_of(hass)
    return list(dict.fromkeys(ids)) if layer is None else layer.watch_ids(ids)


def managed_slot(hass: HomeAssistant, entity_id: Any) -> tuple[StateLayer, Slot] | None:
    layer = layer_of(hass)
    if layer is None:
        return None
    slot = layer.slot_of(entity_id)
    return None if slot is None else (layer, slot)


