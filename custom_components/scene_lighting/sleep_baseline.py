"""Sleep baseline: a light switched on in a sleeping area comes up at the Sleep level.

Home Assistant cannot intercept a service call before it reaches a light, so
this is a state listener. When a painted light goes from `off` to `on` while
its area's mood helper reads Adaptive and its scene helper reads Sleep, the
listener turns the light on again at the level and colour PAL paints for
Sleep there, with its label profile and LUT, at transition 0. The light shows
its old level for the moment in between.

A painted light is one the area painter would light: in the area's Magic
Areas lights or its role segments, not labelled out, not excluded by a rule
that holds now, and no group. A WLED segment the Adaptive paints skip is out.

The listener leaves a turn-on alone when

- the integration issued it (its context or the parent is one of ours);
- a painter for the light's area is running;
- the light is a WLED master;
- a WLED device made the change itself (no user and no parent context),
  because HA must not write back a change the device made (rule 11);
- the light already reports the Sleep level, within 3 on the 0-255 scale.

A light `bare_turn_on` brought up carries the integration's context, so the
listener leaves it alone and still catches a light switched on at the device.

A WLED light whose device loaded a preset within the fade waits for the fade
to end before the write. A painter that starts for the area during the wait
takes over, and the re-issue drops.

The listener ignores every turn-on until Home Assistant runs, and for
`defaults.sleep.startup_grace` seconds after it starts, so states restored
at start-up are not re-issued. Set up while Home Assistant already runs, it
listens at once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from datetime import datetime

from homeassistant.const import ATTR_ENTITY_ID, EVENT_STATE_CHANGED, STATE_OFF, STATE_ON
from homeassistant.core import CoreState, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from . import calls, wled
from .adaptive import plan_adaptive_paint, resolve_bounds, sun_position
from .catalogue.schema import Catalogue
from .colour import target_brightness, target_kelvin
from .const import DOMAIN, MOOD_ADAPTIVE, SCENE_SLEEP
from .decisions import decision_log, in_flight, note_branch, note_read, recording
from .hassview import is_state, states
from .labels import profile_from_hass
from .painters.area import bound_overrides, exclude_list, read_pools
from .state import layer as area_state
from .steps import Run
from .tasks import spawn

SERVICE = "sleep_baseline"
TOLERANCE = 3
KELVIN_TOLERANCE = 100


def light_area(hass: HomeAssistant, entity_id: str) -> str | None:
    """The light's area: its own, else its device's."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        return None
    if entry.area_id:
        return entry.area_id
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    return device.area_id if device else None


def sleeping(hass: HomeAssistant, catalogue: Catalogue, area: str) -> bool:
    """The area's mood helper reads Adaptive and its scene helper reads Sleep."""
    sleep = catalogue.defaults.sleep_or_default
    mood, scene = sleep.helper("mood", area), sleep.helper("scene", area)
    return bool(mood and scene) and area_state.is_on(hass, mood, MOOD_ADAPTIVE) and area_state.is_on(hass, scene, SCENE_SLEEP)


def painted(hass: HomeAssistant, catalogue: Catalogue, area: str, light: str) -> bool:
    """The area painter would light this one light in Sleep, were the light asked for."""
    state = hass.states.get(light)
    if state is None or state.attributes.get(ATTR_ENTITY_ID) is not None:
        return False
    profile = profile_from_hass(hass, light)
    if profile.no_auto or profile.magic_area_group:
        return False
    run = Run(hass, None, catalogue)
    try:
        excluded = exclude_list(run, area, [])
        pools = read_pools(run, area, excluded)
    except HomeAssistantError:
        return False
    if light in excluded or light not in pools.area_lights + pools.masters + pools.segments + pools.sleep_set:
        return False
    return not (wled.is_wled(hass, light) and profile.no_adaptive)


def baseline_plan(hass: HomeAssistant, catalogue: Catalogue, area: str, light: str) -> list[Any]:
    """The PAL calls a Sleep paint of this one light would send, at transition 0."""
    return adaptive_plan(hass, catalogue, area, SCENE_SLEEP, light, apply_floor=False)


def adaptive_plan(hass: HomeAssistant, catalogue: Catalogue, area: str, scene: str, light: str, *, apply_floor: bool) -> list[Any]:
    """The PAL calls an Adaptive paint of this one light would send for a scene, at transition 0."""
    if catalogue.defaults.adaptive is None or catalogue.defaults.areas is None:
        return []
    row = bound_overrides(catalogue.defaults.areas, area, scene)
    overrides = {
        "bri_min_override": row["bri_min"],
        "bri_max_override": row["bri_max"],
        "k_min_override": row["k_min"],
        "k_max_override": row["k_max"],
    }
    settings = catalogue.defaults.adaptive
    bounds = resolve_bounds(settings, area, overrides, lambda e: area_state.read(hass, e))
    sun = sun_position(settings, lambda e: states(hass, e))
    profiles = {light: profile_from_hass(hass, light)}
    return plan_adaptive_paint(
        [light],
        profiles,
        target_brightness(sun, bounds),
        target_kelvin(sun, bounds),
        transition=0,
        apply_floor=apply_floor,
        lut=catalogue.defaults.lut,
    )


def already_there(attrs: Any, data: dict[str, Any]) -> bool:
    """The light reports the planned brightness, and Kelvin when the plan sets one."""
    level = attrs.get("brightness")
    if level is None or abs(int(level) - round(data["brightness_pct"] * 255 / 100)) > TOLERANCE:
        return False
    if "color_temp_kelvin" in data:
        kelvin = attrs.get("color_temp_kelvin")
        return kelvin is not None and abs(int(kelvin) - data["color_temp_kelvin"]) <= KELVIN_TOLERANCE
    return "rgbw_color" not in data or list(attrs.get("rgbw_color") or []) == list(data["rgbw_color"])


@callback
def async_setup_sleep_baseline(hass: HomeAssistant, loaded: Callable[[HomeAssistant], Any]) -> Callable[[], None]:
    """Listen for lights turning on in sleeping areas. Returns the unsubscribe callback."""

    # Set up on a running instance, the listener has no start-up to wait out.

    running_at_setup = hass.state is CoreState.running
    started_at: datetime | None = None

    @callback
    def now_running(_: HomeAssistant) -> None:
        nonlocal started_at
        started_at = dt_util.utcnow()

    cancel_start = async_at_started(hass, now_running) if not running_at_setup else (lambda: None)

    def listening(grace: int) -> bool:
        if hass.state is not CoreState.running:
            return False
        return running_at_setup or (started_at is not None and (dt_util.utcnow() - started_at).total_seconds() >= grace)

    @callback
    def turned_on(data: EventStateChangedData) -> bool:
        old, new = data["old_state"], data["new_state"]
        return (
            data["entity_id"].startswith("light.")
            and old is not None
            and new is not None
            and old.state == STATE_OFF
            and new.state == STATE_ON
        )

    @callback
    def handle(event: Event[EventStateChangedData]) -> None:
        if not hass.config_entries.async_loaded_entries(DOMAIN):
            return
        catalogue: Catalogue = loaded(hass).catalogue
        sleep = catalogue.defaults.sleep_or_default
        light = event.data["entity_id"]
        if not sleep.enforce_baseline_on_turn_on:
            return
        if not listening(sleep.startup_grace):
            return
        new = event.data["new_state"]
        if calls.is_ours(hass, new.context):
            return
        area = light_area(hass, light)
        if area is None or in_flight(hass).get(area) or not sleeping(hass, catalogue, area):
            return
        if not painted(hass, catalogue, area, light):
            return
        spawn(hass, correct(hass, catalogue, area, light, new), f"sleep baseline {light}")

    unsub = hass.bus.async_listen(EVENT_STATE_CHANGED, handle, event_filter=turned_on)

    @callback
    def stop() -> None:
        cancel_start()
        unsub()

    return stop


async def correct(hass: HomeAssistant, catalogue: Catalogue, area: str, light: str, new: Any) -> None:
    """Turn one light on again at its Sleep baseline."""
    with recording(decision_log(hass), area, SERVICE, {"entity_id": light, "context": new.context.id}):
        profile = profile_from_hass(hass, light)
        select = wled.preset_select_of(hass, light) if wled.is_wled(hass, light) else ""
        note_read(wled_select=select, user_id=new.context.user_id, parent=new.context.parent_id)
        if profile.wled_master:
            note_branch("wled master")
            return
        if select and new.context.user_id is None and new.context.parent_id is None:
            note_branch("device change")
            return
        plan = baseline_plan(hass, catalogue, area, light)
        note_read(plan=[c.service_data() for c in plan])
        if not plan or already_there(new.attributes, plan[0].data):
            note_branch("at baseline")
            return
        if select and (shown := hass.states.get(select)) is not None:
            elapsed = (dt_util.utcnow() - shown.last_changed).total_seconds()
            if elapsed < wled.FADE_WAIT:
                note_branch("fade wait")
                await asyncio.sleep(wled.FADE_WAIT - elapsed)
        if not is_state(hass, light, STATE_ON) or not sleeping(hass, catalogue, area) or in_flight(hass).get(area):
            note_branch("moved on")
            return
        note_branch("baseline")
        for paint in plan:
            await calls.async_call(hass, "light", "turn_on", paint.data, parent=new.context, target={"entity_id": paint.entity_ids})
