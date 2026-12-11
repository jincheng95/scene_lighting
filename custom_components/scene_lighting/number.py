"""Illuminance threshold per lighting area, Adaptive bounds per zone.

A bound of 0 means the house-wide bound applies.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .catalogue.schema import BOUND_KEYS
from .entity import AreaEntity, setup_platform
from .filters import to_float
from .state import Slot
from .state.slots import BOUND, LUX_THRESHOLD, NUMBER_RANGES as RANGES


class AreaNumber(AreaEntity, NumberEntity):
    """A number slot."""

    _attr_mode = NumberMode.BOX

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        low, high, step, unit = RANGES[self.slot.name or self.slot.kind]
        self._attr_native_min_value, self._attr_native_max_value, self._attr_native_step = low, high, step
        self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self) -> float:
        return to_float(self.slot_value, 0)

    async def async_set_native_value(self, value: float) -> None:
        await self.layer.write_slot(self.run(), self.slot, value, source="number")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    def build(layer, key, area):  # noqa: ANN001, ANN202
        out = [AreaNumber(hass, entry, layer, Slot(LUX_THRESHOLD, key), "illuminance_threshold")]
        out += [AreaNumber(hass, entry, layer, Slot(BOUND, key, zone, b), f"adaptive_{b}") for zone in area.ha_areas for b in BOUND_KEYS]
        return out

    add(setup_platform(hass, entry, build))
