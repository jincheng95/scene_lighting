"""Services the controllers call against area state.

They work under every backend. Under `helpers` they read and write the
helpers the catalogue's lighting areas name; under `mirror` and `entities`
they go through the layer. No caller parses a tracker string.

`area_name` is a lighting area key or one of its HA areas. A write to a
lighting area with several HA areas covers all of them.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv

from .area_state import set_area_mood_scene
from .const import DOMAIN
from .filters import to_float
from .light_count import count_lights
from .painters.area import tracker_parts
from .services import loaded_store
from .state import StateLayer, layer_of
from .state.jobs import remembered
from .state.slots import KEEP_OFF, KEEP_ON, KEEPS, LUX_THRESHOLD, MOOD, PRE_SLEEP, SCENE, TRACKER, WLED, WLED_TEXTS, Slot
from .steps import Run

TRACKER_STATES = ("on", "off", "glow")

SET_AREA_STATE_SCHEMA = probatio.Schema(
    {
        probatio.Required("area_name"): cv.string,
        probatio.Optional("state"): probatio.In(TRACKER_STATES),
        probatio.Optional("mood"): cv.string,
        probatio.Optional("scene"): cv.string,
        probatio.Optional("value"): cv.string,
    }
)
SET_KEEP_SCHEMA = probatio.Schema(
    {
        probatio.Required("area_name"): cv.string,
        probatio.Required("kind"): probatio.In(KEEPS),
        probatio.Optional("state", default=True): cv.boolean,
        probatio.Optional("source", default="service"): cv.string,
    }
)
SET_LIGHTS_SCHEMA = probatio.Schema({probatio.Required("area_name"): cv.string, probatio.Required("state"): probatio.In(("on", "off"))})
AREA_SCHEMA = probatio.Schema({probatio.Required("area_name"): cv.string})
SET_WLED_SCHEMA = probatio.Schema({probatio.Required("name"): probatio.In(WLED_TEXTS), probatio.Required("value"): cv.string})


def layer(hass: HomeAssistant) -> StateLayer:
    loaded_store(hass)
    found = layer_of(hass)
    if found is None:  # pragma: no cover - a loaded entry always has a layer
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return found


def area(found: StateLayer, name: Any) -> tuple[str, list[str]]:
    """(area key, HA areas) a name covers, or a validation error."""
    key = found.area_key(name)
    if key is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_area", translation_placeholders={"area": repr(name)})
    return key, found.zones(name)


def ref_of(found: StateLayer, slot: Slot) -> str:
    """The id that names a slot, or a validation error when the slot has no helper under `helpers`."""
    ref = found.id_for(slot)
    if not ref:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_helper", translation_placeholders={"slot": slot.key})
    return ref


def inputs(hass: HomeAssistant, found: StateLayer, key: str, zones: list[str]) -> dict[str, Any]:
    """What a controller reads before it decides: state, overrides, presence and light level."""
    record = found.catalogue.areas[key]
    threshold_id = found.id_for(Slot(LUX_THRESHOLD, key))
    threshold = to_float(found.read(threshold_id), record.lux_threshold) if threshold_id else record.lux_threshold
    out: dict[str, Any] = {
        "area": key,
        "backend": found.backend,
        "mood": found.read(found.id_for(Slot(MOOD, key))),
        "scene": found.read(found.id_for(Slot(SCENE, key))),
        "mood_options": found.options(found.id_for(Slot(MOOD, key))),
        "scene_options": found.options(found.id_for(Slot(SCENE, key))),
        "lux_threshold": threshold,
        "pre_sleep": found.read(found.id_for(Slot(PRE_SLEEP, key))),
        "zones": {},
    }
    for zone in zones:
        tracker = found.read(found.id_for(Slot(TRACKER, key, zone)))
        parts = tracker_parts(tracker)
        lux_id = record.lux.get(zone)
        lux = to_float(hass.states.get(lux_id).state, None) if lux_id and hass.states.get(lux_id) else None
        out["zones"][zone] = {
            "tracker": tracker,
            "state": tracker.split("/", 1)[0] if parts else None,
            "keep_on": found.read(found.id_for(Slot(KEEP_ON, key, zone))) == STATE_ON,
            "keep_off": found.read(found.id_for(Slot(KEEP_OFF, key, zone))) == STATE_ON,
            "presence": any(hass.states.is_state(e, STATE_ON) for e in record.presence.get(zone, [])),
            "lux": lux,
            "dark": lux is None or lux < threshold,
        }
    return out


@callback
def async_setup_state_services(hass: HomeAssistant) -> None:
    """Register the area state services."""

    def run(call: ServiceCall) -> Run:
        return Run(hass, call.context, loaded_store(hass).catalogue)

    async def set_area_state(call: ServiceCall) -> ServiceResponse:
        found = layer(hass)
        key, zones = area(found, call.data["area_name"])
        previous: dict[str, str] = {}
        refs = {zone: ref_of(found, Slot(TRACKER, key, zone)) for zone in zones}
        for zone, ref in refs.items():
            old = found.read(ref)
            previous[zone] = old
            value = call.data.get("value")
            if value is None:
                parts = tracker_parts(old)
                mood = call.data.get("mood") or (parts[0] if parts else found.read(found.id_for(Slot(MOOD, key))))
                scene = call.data.get("scene") or (parts[1] if parts else found.read(found.id_for(Slot(SCENE, key))))
                value = f"{call.data.get('state', 'on')}/{mood}:{scene}"
            await found.write(run(call), ref, value, source="service")
        return {"previous": previous}

    async def set_keep_override(call: ServiceCall) -> None:
        found = layer(hass)
        key, zones = area(found, call.data["area_name"])
        refs = [ref_of(found, Slot(call.data["kind"], key, zone)) for zone in zones]
        for ref in refs:
            await found.write(run(call), ref, "on" if call.data["state"] else "off", source=call.data["source"], domain="input_boolean")

    async def set_area_lights(call: ServiceCall) -> ServiceResponse:
        """Hold a zone's lights on or off through its keep pair. A zone already there is left alone."""
        found = layer(hass)
        key, zones = area(found, call.data["area_name"])
        want_on = call.data["state"] == "on"
        raise_kind, clear_kind = (KEEP_ON, KEEP_OFF) if want_on else (KEEP_OFF, KEEP_ON)
        refs = {zone: (ref_of(found, Slot(clear_kind, key, zone)), ref_of(found, Slot(raise_kind, key, zone))) for zone in zones}
        result: dict[str, str] = {}
        for zone, (clear, hold) in refs.items():
            if bool(count_lights(hass, zone).lit_devices) == want_on:
                result[zone] = "unchanged"
                continue
            await found.write(run(call), clear, "off", source="set_area_lights", domain="input_boolean")
            await found.write(run(call), hold, "on", source="set_area_lights", domain="input_boolean")
            result[zone] = call.data["state"]
        return {"zones": result}

    async def get_area_inputs(call: ServiceCall) -> ServiceResponse:
        found = layer(hass)
        key, zones = area(found, call.data["area_name"])
        return inputs(hass, found, key, zones)

    async def restore_pre_sleep(call: ServiceCall) -> ServiceResponse:
        found = layer(hass)
        key, zones = area(found, call.data["area_name"])
        pick = remembered(found.read(found.id_for(Slot(PRE_SLEEP, key))))
        if pick is None or pick[0] not in found.catalogue.moods:
            return {"restored": False}
        await set_area_mood_scene(run(call), {"area_name": zones[0], "mood": pick[0], "scene": pick[1], "keep_overrides": True})
        return {"restored": True, "mood": pick[0], "scene": pick[1]}

    async def get_wled_bookkeeping(call: ServiceCall) -> ServiceResponse:
        found = layer(hass)
        return {name: found.read(found.id_for(Slot(WLED, name=name))) for name in WLED_TEXTS}

    async def set_wled_bookkeeping(call: ServiceCall) -> None:
        found = layer(hass)
        await found.write(run(call), ref_of(found, Slot(WLED, name=call.data["name"])), call.data["value"], source="service")

    for name, handler, schema, response in (
        ("set_area_state", set_area_state, SET_AREA_STATE_SCHEMA, SupportsResponse.OPTIONAL),
        ("set_keep_override", set_keep_override, SET_KEEP_SCHEMA, SupportsResponse.NONE),
        ("set_area_lights", set_area_lights, SET_LIGHTS_SCHEMA, SupportsResponse.OPTIONAL),
        ("get_area_inputs", get_area_inputs, AREA_SCHEMA, SupportsResponse.ONLY),
        ("restore_pre_sleep", restore_pre_sleep, AREA_SCHEMA, SupportsResponse.OPTIONAL),
        ("get_wled_bookkeeping", get_wled_bookkeeping, probatio.Schema({}), SupportsResponse.ONLY),
        ("set_wled_bookkeeping", set_wled_bookkeeping, SET_WLED_SCHEMA, SupportsResponse.NONE),
    ):
        hass.services.async_register(DOMAIN, name, handler, schema=schema, supports_response=response)
