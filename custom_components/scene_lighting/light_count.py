"""Lit lights per zone, counted by device.

A WLED strip is one device with a master and several segment lights, so it
counts once. A light without a device counts as its own device. Light groups
are left out.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .hassview import label_entities
from .labels import MAGIC_AREA_GROUP
from .sleep_baseline import light_area


@dataclass
class LightCount:
    """One zone's lights: every device, and the lit devices and lights."""

    devices: list[str] = field(default_factory=list)
    lit_devices: list[str] = field(default_factory=list)
    lit_lights: list[str] = field(default_factory=list)


def zone_lights(hass: HomeAssistant, zone: str) -> list[str]:
    """The zone's single lights, in id order."""
    groups = label_entities(hass, MAGIC_AREA_GROUP)
    return sorted(
        state.entity_id
        for state in hass.states.async_all("light")
        if state.attributes.get("entity_id") is None and state.entity_id not in groups and light_area(hass, state.entity_id) == zone
    )


def count_lights(hass: HomeAssistant, zone: str) -> LightCount:
    registry = er.async_get(hass)
    count = LightCount()
    for light in zone_lights(hass, zone):
        entry = registry.async_get(light)
        device = entry.device_id if entry is not None and entry.device_id else light
        if device not in count.devices:
            count.devices.append(device)
        if hass.states.is_state(light, STATE_ON):
            count.lit_lights.append(light)
            if device not in count.lit_devices:
                count.lit_devices.append(device)
    return count
