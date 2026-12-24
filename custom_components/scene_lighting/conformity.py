"""Conformity: which lights of a zone still look as the last paint left them, and a reset that puts the others back.

The integration keeps a baseline per light, which is the state the light
reported after the integration last painted its zone. A light conforms while
it reports that state again, within a tolerance.

Tracked lights are the ones the area painter pools hold: the zone's Magic
Areas lights less the labelled-out ones, WLED masters and role segments, and
the Sleep set.

The baseline of a light is updated from its own state reports

- while a painter runs for its zone, and for `SETTLE_SECONDS` after it ends,
  unless the report carries a user's or an automation's own context;
- the first time the light is seen after Home Assistant starts.

Every other report is compared with the baseline. A reset never writes a
baseline, so a light stays changed until it reports its baseline again.

While a colour scene rotates its colours on a timer, only on/off and
brightness are compared and restored for that zone.

A reset sends each changed light back to its baseline: off, or on with the
baseline's brightness, colour and effect. It applies no scene preset, so no
light draws a new colour. It waits for a running paint to end first.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
import time
from typing import Any

import voluptuous as vol

from homeassistant.const import EVENT_STATE_CHANGED, STATE_OFF, STATE_ON
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, ServiceCall, ServiceResponse, State, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.start import async_at_started

from . import calls
from .catalogue.schema import Catalogue
from .const import DOMAIN, MOOD_ADAPTIVE
from .decisions import decision_log, in_flight, last_paint, last_resend, note_read, recording
from .hassview import is_state
from .sleep_baseline import light_area
from .state import layer as area_state

_LOGGER = logging.getLogger(__name__)

DATA_CONFORMITY = f"{DOMAIN}_conformity"
DATA_MEMORY = f"{DOMAIN}_conformity_memory"
SIGNAL_CONFORMITY = f"{DOMAIN}_conformity"
SERVICE = "reset_area_lighting"

SETTLE_SECONDS = 10
PAINT_WAIT_SECONDS = 15
MEMBERS_TTL_SECONDS = 60

BRIGHTNESS_TOLERANCE = 8
KELVIN_TOLERANCE = 150
HUE_TOLERANCE = 6
SATURATION_TOLERANCE = 6
CHANNEL_TOLERANCE = 12

COLOUR_KEYS = ("rgbww_color", "rgbw_color", "xy_color", "hs_color", "rgb_color")
MODE_KEYS = {"rgbww": "rgbww_color", "rgbw": "rgbw_color", "xy": "xy_color", "hs": "hs_color", "rgb": "rgb_color"}
NO_EFFECT = ("none", "off", "solid")


def clock() -> float:
    return time.monotonic()


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What a light reported: on or off, and how it looked while on."""

    on: bool
    brightness: int | None = None
    color_mode: str | None = None
    kelvin: int | None = None
    hs: tuple[float, float] | None = None
    colour: tuple[float, ...] | None = None
    effect: str | None = None


def effect_of(value: Any) -> str | None:
    return None if value is None or str(value).lower() in NO_EFFECT else str(value)


def snapshot(state: State) -> Snapshot:
    if state.state != STATE_ON:
        return Snapshot(on=False)
    a = state.attributes
    mode = a.get("color_mode")
    key = MODE_KEYS.get(str(mode))
    colour = a.get(key) if key else None
    hs = a.get("hs_color")
    return Snapshot(
        on=True,
        brightness=a.get("brightness"),
        color_mode=str(mode) if mode is not None else None,
        kelvin=a.get("color_temp_kelvin"),
        hs=tuple(hs) if hs else None,
        colour=tuple(colour) if colour else None,
        effect=effect_of(a.get("effect")),
    )


def conforms(base: Snapshot, now: Snapshot, *, colours: bool = True) -> bool:
    """The light looks as its baseline does. `colours` off compares on/off and brightness only."""
    if base.on != now.on:
        return False
    if not base.on:
        return True
    if base.brightness is not None and now.brightness is not None and abs(base.brightness - now.brightness) > BRIGHTNESS_TOLERANCE:
        return False
    if not colours:
        return True
    if base.effect != now.effect:
        return False
    if base.color_mode == "color_temp" or now.color_mode == "color_temp":
        if base.color_mode != now.color_mode:
            return False
        return base.kelvin is None or now.kelvin is None or abs(base.kelvin - now.kelvin) <= KELVIN_TOLERANCE
    if base.color_mode in ("rgbw", "rgbww") and base.color_mode == now.color_mode and base.colour and now.colour:
        return all(abs(b - n) <= CHANNEL_TOLERANCE for b, n in zip(base.colour, now.colour, strict=False))
    if base.hs and now.hs:
        hue = abs(base.hs[0] - now.hs[0]) % 360
        return min(hue, 360 - hue) <= HUE_TOLERANCE and abs(base.hs[1] - now.hs[1]) <= SATURATION_TOLERANCE
    return True


def restore_call(base: Snapshot, state: State, *, colours: bool = True) -> tuple[str, dict[str, Any]]:
    """The light service and data that put a light back to its baseline. `colours` off restores on/off and brightness only."""
    if not base.on:
        return "turn_off", {}
    data: dict[str, Any] = {}
    if base.color_mode == "white" and base.brightness is not None and colours:
        return "turn_on", {"white": base.brightness}
    if base.brightness is not None:
        data["brightness"] = base.brightness
    if not colours:
        return "turn_on", data
    if base.color_mode == "color_temp" and base.kelvin:
        data["color_temp_kelvin"] = base.kelvin
    elif base.color_mode in MODE_KEYS and base.colour:
        data[MODE_KEYS[base.color_mode]] = list(base.colour)
    if base.effect:
        data["effect"] = base.effect
    elif effect_of(state.attributes.get("effect")):
        plain = next((e for e in state.attributes.get("effect_list") or [] if str(e).lower() in NO_EFFECT), None)
        if plain is not None:
            data["effect"] = plain
    return "turn_on", data


class Conformity:
    """Baselines and changed lights per zone. Both outlive an entry reload."""

    def __init__(self, hass: HomeAssistant, loaded: Callable[[HomeAssistant], Any]) -> None:
        self.hass = hass
        self._loaded = loaded
        memory = hass.data.setdefault(DATA_MEMORY, {"baselines": {}, "changed": {}})
        self.baselines: dict[str, dict[str, Snapshot]] = memory["baselines"]
        self._changed: dict[str, set[str]] = memory["changed"]
        self._members: dict[str, tuple[float, frozenset[str]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.started = False

    @property
    def catalogue(self) -> Catalogue:
        return self._loaded(self.hass).catalogue

    def zones(self) -> set[str]:
        return {zone for record in self.catalogue.areas.values() for zone in record.ha_areas}

    def members(self, zone: str) -> frozenset[str]:
        """The lights the area painter holds for the zone, read at most once a minute."""
        cached = self._members.get(zone)
        if cached is not None and clock() - cached[0] < MEMBERS_TTL_SECONDS:
            return cached[1]
        from .painters.area import read_pools  # noqa: PLC0415
        from .steps import Run  # noqa: PLC0415

        try:
            pools = read_pools(Run(self.hass, None, self.catalogue), zone, [])
            found = frozenset(pools.area_lights + pools.masters + pools.segments + pools.sleep_set)
        except HomeAssistantError:
            found = frozenset()
        self._members[zone] = (clock(), found)
        return found

    def zone_of(self, light: str) -> str | None:
        """The light's zone, when the painters manage the light."""
        zone = light_area(self.hass, light)
        if zone is None or zone not in self.zones() or light not in self.members(zone):
            return None
        return zone

    def changed(self, zone: str) -> list[str]:
        return sorted(self._changed.get(zone, ()))

    def settling(self, zone: str) -> bool:
        if in_flight(self.hass).get(zone):
            return True
        return clock() - last_paint(self.hass).get(zone, float("-inf")) < SETTLE_SECONDS

    def resent(self, light: str) -> bool:
        """The light got a missed command again a moment ago."""
        return clock() - last_resend(self.hass).get(light, float("-inf")) < SETTLE_SECONDS

    def by_hand(self, context: Context) -> bool:
        """A user or an automation sent this report's call, and the integration did not."""
        return not calls.is_ours(self.hass, context) and bool(context.user_id or context.parent_id)

    def rotating(self, zone: str) -> bool:
        """A colour scene rotates this zone's colours on a timer."""

        helper = self.catalogue.defaults.pipeline_or_default.helpers.get("dynamic_scenes")
        if not helper or not is_state(self.hass, helper, STATE_ON):
            return False
        pick = area_state.picked(self.hass, zone)
        return pick is not None and pick[0] != MOOD_ADAPTIVE

    @callback
    def seed(self, _: Any = None) -> None:
        """Take the present state of every managed light without a baseline as its baseline."""
        self.started = True
        for state in self.hass.states.async_all("light"):
            if state.state in (STATE_ON, STATE_OFF) and (zone := self.zone_of(state.entity_id)) is not None:
                self.baselines.setdefault(zone, {}).setdefault(state.entity_id, snapshot(state))

    @callback
    def handle(self, event: Event[EventStateChangedData]) -> None:
        if not self.started:
            return
        new = event.data["new_state"]
        light = event.data["entity_id"]
        zone = self.zone_of(light) if new is not None and new.state in (STATE_ON, STATE_OFF) else None
        self._forget(light, keep=zone)
        if zone is None:
            return
        base = self.baselines.setdefault(zone, {})
        seen = snapshot(new)
        if light not in base or ((self.settling(zone) or self.resent(light)) and not self.by_hand(new.context)):
            base[light] = seen
            self._mark(zone, light, False)
            return
        self._mark(zone, light, not conforms(base[light], seen, colours=not self.rotating(zone)))

    def _forget(self, light: str, *, keep: str | None) -> None:
        """A light that is gone, unreachable or in another zone is no longer changed there."""
        for zone, changed in self._changed.items():
            if zone != keep and light in changed:
                self._mark(zone, light, False)

    def _mark(self, zone: str, light: str, differs: bool) -> None:
        changed = self._changed.setdefault(zone, set())
        if differs == (light in changed):
            return
        (changed.add if differs else changed.discard)(light)
        async_dispatcher_send(self.hass, SIGNAL_CONFORMITY, zone)

    async def reset(self, zone: str, parent: Context | None = None) -> list[str]:
        """Send each changed light of the zone back to its baseline. Returns the lights it sent."""
        async with self._locks.setdefault(zone, asyncio.Lock()):
            waited = 0.0
            while in_flight(self.hass).get(zone):
                if waited >= PAINT_WAIT_SECONDS:
                    raise HomeAssistantError(f"A paint is still running for {zone}")
                await asyncio.sleep(0.25)
                waited += 0.25
            base = self.baselines.get(zone, {})
            colours = not self.rotating(zone)
            sent: list[str] = []
            with recording(decision_log(self.hass), zone, SERVICE, {"area_name": zone}):
                jobs = []
                for light in self.changed(zone):
                    state = self.hass.states.get(light)
                    if state is None or state.state not in (STATE_ON, STATE_OFF) or light not in base:
                        continue
                    service, data = restore_call(base[light], state, colours=colours)
                    sent.append(light)
                    jobs.append(calls.async_call(self.hass, "light", service, data, parent=parent, target={"entity_id": [light]}))
                note_read(lights=sent, colours=colours)
                for light, result in zip(sent, await asyncio.gather(*jobs, return_exceptions=True), strict=True):
                    if isinstance(result, BaseException):
                        _LOGGER.warning("Reset lighting: %s did not take its baseline: %s", light, result)
            return sent


def conformity_of(hass: HomeAssistant) -> Conformity | None:
    return hass.data.get(DATA_CONFORMITY)


@callback
def async_setup_conformity(hass: HomeAssistant, loaded: Callable[[HomeAssistant], Any]) -> Callable[[], None]:
    """Start tracking. Returns the callback that stops it."""
    tracker = Conformity(hass, loaded)
    hass.data[DATA_CONFORMITY] = tracker

    @callback
    def is_light(data: EventStateChangedData) -> bool:
        return data["entity_id"].startswith("light.")

    stop_listen = hass.bus.async_listen(EVENT_STATE_CHANGED, tracker.handle, event_filter=is_light)
    stop_start = async_at_started(hass, tracker.seed)

    @callback
    def stop() -> None:
        stop_listen()
        stop_start()
        if hass.data.get(DATA_CONFORMITY) is tracker:
            del hass.data[DATA_CONFORMITY]

    return stop


def zone_for(tracker: Conformity, name: str) -> list[str]:
    """The zones a service call names: a lighting area key, or one of its HA areas."""
    areas = tracker.catalogue.areas
    if name in areas:
        return list(areas[name].ha_areas)
    if name in tracker.zones():
        return [name]
    raise HomeAssistantError(f"{name} is no lighting area")


@callback
def async_setup_conformity_service(hass: HomeAssistant) -> None:
    """Register `reset_area_lighting`."""

    async def reset(call: ServiceCall) -> ServiceResponse:
        tracker = conformity_of(hass)
        if tracker is None:
            raise HomeAssistantError("Scene Lighting is not loaded")
        sent = {zone: await tracker.reset(zone, call.context) for zone in zone_for(tracker, str(call.data["area_name"]))}
        return {"lights": sent} if call.return_response else None

    hass.services.async_register(DOMAIN, SERVICE, reset, schema=vol.Schema({vol.Required("area_name"): str}), supports_response=SupportsResponse.OPTIONAL)
