"""Base for the per-area entities.

Each lighting area is one device. An entity shows one or more slots of the
state layer and writes through it. A zone's entities carry the zone's name
when the area has more than one zone. Unique ids join the entry id, area
key, zone id and kind with `/`, which no key or zone contains, so two slots
never share one. Renaming an area keeps its entities.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN
from .state import SIGNAL_SLOT, Slot, StateLayer, device_identifier, layer_of
from .state.layer import MISSING, ON
from .steps import Run

UID_SEPARATOR = "/"


def house_device(entry: ConfigEntry) -> DeviceInfo:
    """The device for state that belongs to no single area."""
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="Scene Lighting", manufacturer="Scene Lighting", model="House", entry_type=DeviceEntryType.SERVICE)


def zone_name(hass: HomeAssistant, zone: str) -> str:
    entry = ar.async_get(hass).async_get_area(zone)
    return entry.name if entry is not None else zone.replace("_", " ").capitalize()


class AreaEntity(RestoreEntity, Entity):
    """One slot of one lighting area, published."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    # A second view of a slot leaves the slot's id and restored value to the first.

    owns_slot = True

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, layer: StateLayer, slot: Slot, kind: str, watch: Iterable[str] = ()) -> None:
        self.layer = layer
        self.slot = slot
        area = layer.catalogue.areas[slot.area]
        self._watch = {slot.key, *watch}
        self._attr_unique_id = UID_SEPARATOR.join(p for p in (entry.entry_id, slot.area, slot.zone, kind) if p)
        self._attr_device_info = DeviceInfo(
            identifiers={device_identifier(entry, slot.area)},
            name=area.name,
            manufacturer="Scene Lighting",
            model="Lighting area",
            entry_type=DeviceEntryType.SERVICE,
        )
        if slot.zone and len(area.ha_areas) > 1:
            self._attr_translation_key = f"zone_{kind}"
            self._attr_translation_placeholders = {"zone": zone_name(hass, slot.zone)}
        else:
            self._attr_translation_key = kind

    @property
    def slot_value(self) -> str:
        return self.layer.get(self.slot)

    def run(self) -> Run:
        return Run(self.hass, Context(), self.layer.catalogue)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.owns_slot:
            self.layer.published[self.entity_id] = self.slot
            self.layer.entity_of[self.slot] = self.entity_id
            if self.slot.key not in self.layer.values and (last := await self.async_get_last_state()) is not None:
                restored = self.restored(last)
                if restored not in MISSING:
                    self.layer.values[self.slot.key] = restored
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SLOT, self._slot_changed))

    def restored(self, last: Any) -> str:
        """The slot value a restored state stands for."""
        return str(last.state)

    async def async_will_remove_from_hass(self) -> None:
        self.layer.published.pop(self.entity_id, None)
        if self.layer.entity_of.get(self.slot) == self.entity_id:
            del self.layer.entity_of[self.slot]

    @callback
    def _slot_changed(self, keys: frozenset[str]) -> None:
        if not self._watch.isdisjoint(keys):
            self.async_write_ha_state()


class HouseEntity(Entity):
    """One slot that belongs to the house, published on the house device.

    The unique id carries an empty segment where an area key would sit, so it
    never matches an area entity's id.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, layer: StateLayer, slot: Slot) -> None:
        self.layer = layer
        self.slot = slot
        self._attr_unique_id = UID_SEPARATOR.join((entry.entry_id, "", slot.kind, slot.name))
        self._attr_device_info = house_device(entry)

    @property
    def slot_on(self) -> bool | None:
        value = self.layer.get(self.slot)
        return None if value in MISSING else value == ON

    def run(self) -> Run:
        return Run(self.hass, Context(), self.layer.catalogue)

    async def async_added_to_hass(self) -> None:
        self.layer.published[self.entity_id] = self.slot
        self.layer.entity_of[self.slot] = self.entity_id
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SLOT, self._slot_changed))

    async def async_will_remove_from_hass(self) -> None:
        self.layer.published.pop(self.entity_id, None)
        if self.layer.entity_of.get(self.slot) == self.entity_id:
            del self.layer.entity_of[self.slot]

    @callback
    def _slot_changed(self, keys: frozenset[str]) -> None:
        if self.slot.key in keys:
            self.async_write_ha_state()


def setup_platform(hass: HomeAssistant, entry: ConfigEntry, build: Callable[[StateLayer, str, Any], list[Entity]]) -> list[Entity]:  # noqa: ARG001
    """Entities for every lighting area. Platforms load only when the layer holds areas."""
    layer = layer_of(hass)
    return [entity for key, area in layer.catalogue.areas.items() for entity in build(layer, key, area)]
