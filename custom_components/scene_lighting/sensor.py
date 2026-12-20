"""Lighting sensors per zone: the state (on, off or glow), the scene the lights show and the lit light devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import AreaEntity, setup_platform
from .light_count import count_lights
from .painters.area import tracker_parts
from .sleep_baseline import light_area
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


@callback
def light_switched(data: EventStateChangedData) -> bool:
    """A light appeared, went, or changed between on and anything else."""
    if not data["entity_id"].startswith("light."):
        return False
    old, new = data["old_state"], data["new_state"]
    return old is None or new is None or old.state != new.state


class ActiveLightsSensor(AreaEntity, SensorEntity):
    """The zone's lit light devices. A WLED strip counts once, whatever its segments do."""

    owns_slot = False
    _attr_icon = "mdi:lightbulb-group"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._light_changed, event_filter=light_switched))

    @callback
    def _light_changed(self, event: Event[EventStateChangedData]) -> None:
        if light_area(self.hass, event.data["entity_id"]) == self.slot.zone:
            self.async_write_ha_state()

    @property
    def native_value(self) -> int:
        return len(count_lights(self.hass, self.slot.zone).lit_devices)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        count = count_lights(self.hass, self.slot.zone)
        return {
            "device_ids": count.lit_devices,
            "entity_ids": count.lit_lights,
            "entity_count": len(count.lit_lights),
            "device_count": len(count.devices),
        }


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    add(
        setup_platform(
            hass,
            entry,
            lambda layer, key, area: [
                cls(hass, entry, layer, Slot(TRACKER, key, zone), kind)
                for zone in area.ha_areas
                for cls, kind in ((LightingStateSensor, "active_lighting"), (ActiveSceneSensor, "active_scene"), (ActiveLightsSensor, "active_lights"))
            ],
        )
    )
