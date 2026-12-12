"""Lighting sensors per zone: the state (on, off or glow) and the scene the lights show."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import AreaEntity, setup_platform
from .painters.area import tracker_parts
from .state import Slot
from .state.slots import TRACKER

STATES = ["on", "off", "glow"]


class LightingStateSensor(AreaEntity, SensorEntity):
    """A zone's tracker: `<state>/<Mood>:<Scene>`."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES

    @property
    def native_value(self) -> str | None:
        prefix = self.slot_value.split("/", 1)[0]
        return prefix if prefix in STATES and "/" in self.slot_value else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        parts = tracker_parts(self.slot_value)
        return {"mood": parts[0] if parts else None, "scene": parts[1] if parts else None, "tracker": self.slot_value}

    def restored(self, last: Any) -> str:
        return str(last.attributes.get("tracker", "unknown"))


class ActiveSceneSensor(AreaEntity, SensorEntity):
    """The scene a zone's tracker names, so a state condition can match it."""

    owns_slot = False

    @property
    def native_value(self) -> str | None:
        parts = tracker_parts(self.slot_value)
        return parts[1] if parts else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        parts = tracker_parts(self.slot_value)
        return {"mood": parts[0] if parts else None, "state": self.slot_value.split("/", 1)[0] if parts else None}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    add(
        setup_platform(
            hass,
            entry,
            lambda layer, key, area: [
                cls(hass, entry, layer, Slot(TRACKER, key, zone), kind)
                for zone in area.ha_areas
                for cls, kind in ((LightingStateSensor, "active_lighting"), (ActiveSceneSensor, "active_scene"))
            ],
        )
    )
