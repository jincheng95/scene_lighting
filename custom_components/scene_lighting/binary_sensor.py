"""A sensor per zone that is on while some light no longer looks as the last paint left it."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .button import ConformityEntity
from .entity import setup_platform
from .state import Slot
from .state.slots import TRACKER


class LightingChangedSensor(ConformityEntity, BinarySensorEntity):
    """On while the zone holds changed lights. The attribute lists them."""

    @property
    def is_on(self) -> bool:
        return bool(self.changed_lights)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"lights": self.changed_lights}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    add(
        setup_platform(
            hass,
            entry,
            lambda layer, key, area: [LightingChangedSensor(hass, entry, layer, Slot(TRACKER, key, zone), "lighting_changed") for zone in area.ha_areas],
        )
    )
