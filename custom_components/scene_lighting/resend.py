"""Resend: a light that missed a paint gets the command again.

A radio light can lose one command while its neighbours take theirs. This
listener notes the newest command per light and compares it with what the
light reports. A light that never shows the command gets it again, at
transition 0, up to `len(WAITS)` times.

Commands that count are the integration's own `light.turn_on` and
`light.turn_off` calls, and the calls `scene_presets` makes for a scene the
integration asked it to paint. Those carry no context, so the listener knows
them by their target lights.

A noted command ends when

- the light reports it, within a tolerance;
- a newer command names the light, by id, area, device, floor or label;
- a user or an automation changes the light;
- the light changes away from the command after it matched, as at a wall switch;
- the light becomes unavailable;
- the light keeps the same other look through a resend, and that look is new
  since the command. The look is then its own rendition of the command.

WLED lights are left out, because a write during a preset fade breaks the
preset. Groups are left out, because their members are commanded too.
Effects are not compared.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_ENTITY_ID,
    ATTR_SERVICE,
    ATTR_SERVICE_DATA,
    ENTITY_MATCH_ALL,
    EVENT_CALL_SERVICE,
    EVENT_HOMEASSISTANT_STOP,
    EVENT_STATE_CHANGED,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import CALLBACK_TYPE, Context, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import color as color_util
from homeassistant.util import dt as dt_util

from . import calls, wled
from .bare_turn_on import named
from .conformity import BRIGHTNESS_TOLERANCE, CHANNEL_TOLERANCE, KELVIN_TOLERANCE, Snapshot, snapshot
from .decisions import decision_log, in_flight, last_resend, note_read, recording
from .filters import to_float
from .sleep_baseline import light_area
from .tasks import spawn

_LOGGER = logging.getLogger(__name__)

SERVICE = "resend_missed"

# Seconds from a command, after its transition, to the first check, then from each resend to the next check.
# Cloud lights and slow bulbs take up to 8 s to report.

WAITS = (8, 12, 20)

HUE_TOLERANCE = 12
SATURATION_TOLERANCE = 15
PALE = 10


@dataclass(slots=True)
class Want:
    """The newest command for one light."""

    service: str
    data: dict[str, Any]
    context: Context
    before: Snapshot
    sent: int = 0
    seen: Snapshot | None = None


def wanted_hs(data: dict[str, Any]) -> tuple[float, float] | None:
    """Hue and saturation a command asks for, or None when it sets no plain colour."""
    if (hs := data.get("hs_color")) is not None:
        return float(hs[0]), float(hs[1])
    if (xy := data.get("xy_color")) is not None:
        return color_util.color_xy_to_hs(float(xy[0]), float(xy[1]))
    if (rgb := data.get("rgb_color")) is not None:
        return color_util.color_RGB_to_hs(*(float(c) for c in rgb))
    return None


def same_colour(want: tuple[float, float], now: tuple[float, float]) -> bool:
    if abs(want[1] - now[1]) > SATURATION_TOLERANCE:
        return False
    hue = abs(want[0] - now[0]) % 360
    return min(hue, 360 - hue) <= HUE_TOLERANCE or max(want[1], now[1]) <= PALE


def shows(want: Want, state: State) -> bool:
    """The light reports what the command asked, as far as the light can."""
    if want.service == "turn_off":
        return state.state == STATE_OFF
    if state.state != STATE_ON:
        return False
    data, now, attrs = want.data, snapshot(state), state.attributes
    level = data.get("brightness")
    if level is None and data.get("brightness_pct") is not None:
        level = float(data["brightness_pct"]) * 255 / 100
    if level is not None and now.brightness is not None and abs(float(level) - now.brightness) > BRIGHTNESS_TOLERANCE:
        return False
    modes = [str(m) for m in attrs.get("supported_color_modes") or []]
    if (kelvin := data.get("color_temp_kelvin")) is not None and "color_temp" in modes:
        if now.color_mode != "color_temp":
            return now.color_mode is None
        low, high = attrs.get("min_color_temp_kelvin") or 0, attrs.get("max_color_temp_kelvin") or 100000
        reachable = max(low, min(int(kelvin), high))
        return now.kelvin is None or any(abs(k - now.kelvin) <= KELVIN_TOLERANCE for k in (int(kelvin), reachable))
    if (rgbw := data.get("rgbw_color")) is not None:
        return now.color_mode != "rgbw" or not now.colour or all(abs(b - n) <= CHANNEL_TOLERANCE for b, n in zip(rgbw, now.colour, strict=False))
    if (hs := wanted_hs(data)) is not None and any(m in ("hs", "xy", "rgb") for m in modes):
        if now.color_mode == "color_temp":
            return False
        shown = wanted_hs({f"{now.color_mode}_color": now.colour}) if now.color_mode in ("hs", "xy", "rgb") else None
        return shown is None or same_colour(hs, shown)
    return True


def id_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",")]
    return [str(v) for v in value]


class Resender:
    """The newest command per light, and the checks that follow it."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.wants: dict[str, Want] = {}
        self._scene_lights: set[str] = set()
        self._renditions: dict[str, Snapshot] = {}
        self._own: set[str] = set()
        self._timers: set[CALLBACK_TYPE] = set()

    # --- Commands -----------------------------------------------------------

    @callback
    def handle_call(self, event: Event) -> None:
        domain, service = event.data[ATTR_DOMAIN], event.data[ATTR_SERVICE]
        data = event.data.get(ATTR_SERVICE_DATA) or {}
        if domain == "scene_presets":
            self._note_scene(service, id_list((data.get("targets") or {}).get(ATTR_ENTITY_ID)), event.context)
            return
        if domain != "light" or event.context.parent_id in self._own:
            return
        self._supersede(data)
        ours = calls.is_ours(self.hass, event.context)
        loose = event.context.user_id is None and event.context.parent_id is None
        kept = {k: v for k, v in data.items() if k not in (ATTR_ENTITY_ID, "transition")}
        wants: dict[str, Want] = {}
        for light in id_list(data.get(ATTR_ENTITY_ID)):
            if service in ("turn_on", "turn_off") and (ours or (loose and light in self._scene_lights)) and self.checked(light):
                wants[light] = Want(service, kept, event.context, snapshot(self.hass.states.get(light)))
        if wants:
            self.wants.update(wants)
            self._later(WAITS[0] + to_float(data.get("transition", 0)), wants)

    def _supersede(self, data: dict[str, Any]) -> None:
        """End the noted command of every light a new call reaches."""
        if not self.wants:
            return
        ids = id_list(data.get(ATTR_ENTITY_ID))
        reached = None if ENTITY_MATCH_ALL in ids else named(self.hass, {**data, ATTR_ENTITY_ID: ids})
        for light in list(self.wants) if reached is None else reached:
            self.wants.pop(light, None)

    def _note_scene(self, service: str, lights: list[str], context: Context) -> None:
        """Only a scene the integration asked for makes context-free calls count."""
        if service in ("apply_preset", "start_dynamic_scene") and calls.is_ours(self.hass, context):
            self._scene_lights.update(lights)
        elif service in ("apply_preset", "start_dynamic_scene", "stop_dynamic_scenes_for_targets"):
            self._scene_lights.difference_update(lights)

    def checked(self, light: str) -> bool:
        state = self.hass.states.get(light)
        return state is not None and state.attributes.get(ATTR_ENTITY_ID) is None and not wled.is_wled(self.hass, light)

    # --- Reports ------------------------------------------------------------

    @callback
    def handle_state(self, event: Event[EventStateChangedData]) -> None:
        light, old, new = event.data["entity_id"], event.data["old_state"], event.data["new_state"]
        want = self.wants.get(light)
        if want is None:
            return
        by_hand = bool(event.context.user_id or event.context.parent_id) and not calls.is_ours(self.hass, event.context)
        gone = new is None or new.state not in (STATE_ON, STATE_OFF)
        if gone or by_hand or shows(want, new) or (old is not None and shows(want, old)):
            del self.wants[light]

    # --- Checks -------------------------------------------------------------

    def _later(self, seconds: float, wants: dict[str, Want]) -> None:
        @callback
        def due(_: Any) -> None:
            self._timers.discard(cancel)
            self.check(wants)

        cancel = async_track_point_in_utc_time(self.hass, due, dt_util.utcnow() + timedelta(seconds=seconds))
        self._timers.add(cancel)

    @callback
    def check(self, wants: dict[str, Want]) -> None:
        """Resend to each light whose noted command still stands and does not show."""
        missed: dict[str | None, dict[str, Want]] = {}
        busy: dict[str, Want] = {}
        for light, want in wants.items():
            if self.wants.get(light) is not want:
                continue
            state = self.hass.states.get(light)
            area = light_area(self.hass, light)
            if state is None or state.state not in (STATE_ON, STATE_OFF) or shows(want, state) or self._own_look(light, want, state):
                del self.wants[light]
            elif want.sent >= len(WAITS):
                del self.wants[light]
                _LOGGER.warning("%s did not take %s after %s resends", light, want.service, want.sent)
            elif in_flight(self.hass).get(area):
                busy[light] = want
            else:
                want.seen = snapshot(state)
                missed.setdefault(area, {})[light] = want
        if busy:
            self._later(WAITS[0], busy)
        for area, lights in missed.items():
            spawn(self.hass, self.resend(area, lights), f"resend {area}")

    def _own_look(self, light: str, want: Want, state: State) -> bool:
        """The light took the command its own way: a resend left the look it gave the command.

        A look from before the command may be a miss, so it counts only once
        the light has settled on that look before.
        """
        look = snapshot(state)
        if want.service != "turn_on" or not look.on or not want.sent or look != want.seen:
            return False
        if look == want.before and look != self._renditions.get(light):
            return False
        self._renditions[light] = look
        return True

    async def resend(self, area: str | None, lights: dict[str, Want]) -> None:
        """Send each light its noted command again, then check later."""
        with recording(decision_log(self.hass), area, SERVICE, {"lights": sorted(lights)}):
            note_read(attempt={light: want.sent + 1 for light, want in lights.items()})
            await asyncio.gather(*(self._send(light, want) for light, want in lights.items() if self.wants.get(light) is want))
        by_wait: dict[int, dict[str, Want]] = {}
        for light, want in lights.items():
            by_wait.setdefault(WAITS[min(want.sent, len(WAITS) - 1)], {})[light] = want
        for wait, wants in by_wait.items():
            self._later(wait, wants)

    async def _send(self, light: str, want: Want) -> None:
        want.sent += 1
        parent = Context(user_id=want.context.user_id, parent_id=want.context.id)
        self._own.add(parent.id)

        # Conformity takes the report that follows as the painted look.

        last_resend(self.hass)[light] = time.monotonic()
        try:
            await calls.async_call(self.hass, "light", want.service, {**want.data, "transition": 0}, parent=parent, target={ATTR_ENTITY_ID: [light]})
        except Exception as err:
            _LOGGER.warning("Resend to %s failed: %s", light, err)
        finally:
            self._own.discard(parent.id)

    @callback
    def stop(self, _: Any = None) -> None:
        for cancel in self._timers:
            cancel()
        self._timers.clear()
        self.wants.clear()


@callback
def async_setup_resend(hass: HomeAssistant) -> Callable[[], None]:
    """Start watching commands and reports. Returns the callback that stops it."""
    resender = Resender(hass)

    @callback
    def is_light(data: EventStateChangedData) -> bool:
        return data["entity_id"].startswith("light.")

    unsubs = [
        hass.bus.async_listen(EVENT_CALL_SERVICE, resender.handle_call),
        hass.bus.async_listen(EVENT_STATE_CHANGED, resender.handle_state, event_filter=is_light),
        hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, resender.stop),
    ]

    @callback
    def stop() -> None:
        for unsub in unsubs:
            unsub()
        resender.stop()

    return stop
