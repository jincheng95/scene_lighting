"""What the registries know about a light: its area, maker, protocol and abilities. The panel filters by these."""

from __future__ import annotations

from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import IntegrationNotLoaded, async_get_loaded_integration

from .labels import MAGIC_AREA_GROUP

MAGIC_AREAS = "magic_areas"
GROUP = "group"
GROUP_PLATFORMS = (GROUP, MAGIC_AREAS)

ZIGBEE = "Zigbee"
BLUETOOTH = "Bluetooth"
WIFI = "Wi-Fi / LAN"
CLOUD = "Cloud"
OTHER = "Other"

# Integrations whose protocol the device registry does not show.

PLATFORM_PROTOCOL = {
    "deconz": ZIGBEE,
    "hue": ZIGBEE,
    "matter": "Matter",
    "zha": ZIGBEE,
    "zwave_js": "Z-Wave",
}

COLOUR = "colour"
WHITE_RANGE = "white_range"
WHITE_CHANNEL = "white_channel"
DIMMING_ONLY = "dimming_only"
ON_OFF = "on_off"
EFFECTS = "effects"

ABILITIES: tuple[tuple[str, str], ...] = (
    (COLOUR, "Colour (RGB)"),
    (WHITE_RANGE, "Adjustable white"),
    (WHITE_CHANNEL, "Separate white LEDs"),
    (EFFECTS, "Built-in effects"),
    (DIMMING_ONLY, "Dimming only"),
    (ON_OFF, "On and off only"),
)

_COLOUR_MODES = frozenset(("rgb", "rgbw", "rgbww", "hs", "xy"))
_WHITE_MODES = frozenset(("rgbw", "rgbww", "white"))


def area_of(hass: HomeAssistant, entry: er.RegistryEntry) -> str | None:
    """The entity's own area, else its device's."""
    if entry.area_id:
        return entry.area_id
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    return device.area_id if device else None


def is_group(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    """A light that stands for other lights."""
    if entry.platform in GROUP_PLATFORMS or MAGIC_AREA_GROUP in entry.labels:
        return True
    state = hass.states.get(entry.entity_id)
    return state is not None and state.attributes.get(ATTR_ENTITY_ID) is not None


def _attribute(hass: HomeAssistant, entry: er.RegistryEntry, name: str) -> Any:
    """A capability from the state, or from the registry while the light is unavailable."""
    state = hass.states.get(entry.entity_id)
    value = state.attributes.get(name) if state else None
    return value if value is not None else (entry.capabilities or {}).get(name)


def abilities(modes: set[str], effects: bool) -> list[str]:
    out = []
    if modes & _COLOUR_MODES:
        out.append(COLOUR)
    if "color_temp" in modes or "rgbww" in modes:
        out.append(WHITE_RANGE)
    if modes & _WHITE_MODES:
        out.append(WHITE_CHANNEL)
    if effects:
        out.append(EFFECTS)
    if modes == {"brightness"}:
        out.append(DIMMING_ONLY)
    if modes == {"onoff"}:
        out.append(ON_OFF)
    return out


def _integration(hass: HomeAssistant, platform: str) -> Any:
    try:
        return async_get_loaded_integration(hass, platform)
    except IntegrationNotLoaded:
        return None


def protocol(hass: HomeAssistant, entry: er.RegistryEntry, device: dr.DeviceEntry | None) -> str:
    """How the light is reached: from its device's connections, then its integration."""
    connections = {kind for kind, *_ in device.connections} if device else set()
    if dr.CONNECTION_ZIGBEE in connections:
        return ZIGBEE
    if device and any("zigbee2mqtt" in str(part) for identifier in device.identifiers for part in identifier[1:]):
        return ZIGBEE
    if dr.CONNECTION_BLUETOOTH in connections:
        return BLUETOOTH
    if entry.platform in PLATFORM_PROTOCOL:
        return PLATFORM_PROTOCOL[entry.platform]
    if dr.CONNECTION_NETWORK_MAC in connections:
        return WIFI
    integration = _integration(hass, entry.platform)
    iot_class = (integration.iot_class if integration else None) or ""
    if iot_class.startswith("cloud"):
        return CLOUD
    if device and iot_class.startswith("local"):
        return WIFI
    return OTHER


def light_facts(hass: HomeAssistant, entry: er.RegistryEntry) -> dict[str, Any]:
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    integration = _integration(hass, entry.platform)
    maker = (device.manufacturer if device else None) or (integration.name if integration else entry.platform)
    siblings = er.async_entries_for_device(er.async_get(hass), device.id) if device else []
    modes = {str(m) for m in (_attribute(hass, entry, "supported_color_modes") or ())}
    return {
        "own_area_id": entry.area_id,
        "device_area_id": device.area_id if device else None,
        "device_id": entry.device_id,
        "device_name": (device.name_by_user or device.name) if device else None,
        "maker": maker.capitalize() if maker.islower() else maker,
        "model": device.model if device else None,
        "zoned": entry.platform != "wled" and sum(e.domain == "light" for e in siblings) > 1,
        "protocol": protocol(hass, entry, device),
        "abilities": abilities(modes, bool(_attribute(hass, entry, "effect_list"))),
        "min_kelvin": _attribute(hass, entry, "min_color_temp_kelvin"),
        "max_kelvin": _attribute(hass, entry, "max_color_temp_kelvin"),
    }
