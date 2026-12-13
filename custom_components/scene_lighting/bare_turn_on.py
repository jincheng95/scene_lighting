"""Bare turn-on: a dark light switched on with no level or colour comes up as its area's scene expects.

The integration wraps the registered `light.turn_on` handler. Home Assistant
has no public hook for this, so the wrapper replaces the handler in the
service registry and hands every call it does not change to the original.

A call is taken only when all of these hold.

- `defaults.state.adopt_bare_turn_on` is on and Home Assistant runs.
- The call carries no level, colour or effect. A `transition` may ride along.
- The integration did not issue the call.

Within a taken call, a light is repainted only when it

- reads `off`, is no group, and sits in a zone of a lighting area;
- has no painter running for its area;
- is not a WLED master, and is not kept out of the pools by its labels.

What the light gets depends on the area's mood and scene.

- Adaptive: the level and colour temperature PAL paints for the scene, with
  the light's label profile and LUT. Sleep uses the Sleep baseline.
- A colour scene, colour light: the scene preset applied to this one light
  at the scene's level. A dominant-colour or native-effect light gets those.
- A colour scene, brightness-only light: the scene's warm level. A light the
  scene leaves dark keeps the plain turn-on.
- A WLED segment in a colour scene keeps the plain turn-on.

Lights the wrapper leaves alone go to the original handler in one call with
the caller's data. Any error inside the wrapper sends the whole call to the
original handler unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import inspect
import logging
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, ENTITY_MATCH_ALL, STATE_OFF
from homeassistant.core import CoreState, HomeAssistant, ServiceCall, callback
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.target import TargetSelection, async_extract_referenced_entity_ids

from . import calls
from .catalogue.schema import Catalogue
from .const import DOMAIN, MOOD_ADAPTIVE, SCENE_SLEEP
from .decisions import decision_log, in_flight, note_branch, note_read, recording
from .labels import LightProfile, profile_from_hass, scene_warm_pct
from .preview import KIND_CT, KIND_RGB, _scene, area_lights, light_kind
from .resolvers import resolve_scene_preset
from .sleep_baseline import adaptive_plan, light_area
from .state import layer as area_state

_LOGGER = logging.getLogger(__name__)

SERVICE = "bare_turn_on"
LIGHT, TURN_ON = "light", "turn_on"
TARGET_KEYS = frozenset({"entity_id", "area_id", "device_id", "floor_id", "label_id"})
BARE_KEYS = TARGET_KEYS | {"transition"}
NO_PICK = ("", "unknown", "unavailable", "—")


@dataclass(frozen=True, slots=True)
class Step:
    """One service call that brings a light to what its scene expects."""

    domain: str
    service: str
    data: dict[str, Any]
    target: dict[str, Any] | None = None


def is_bare(data: Any) -> bool:
    """The call names lights and nothing about how they should look."""
    return all(key in BARE_KEYS for key in data)


def enabled(catalogue: Catalogue) -> bool:
    return catalogue.defaults.state_or_default.adopt_bare_turn_on


def in_lighting_area(catalogue: Catalogue, area: str) -> bool:
    return any(area in record.ha_areas for record in catalogue.areas.values())


def picked(hass: HomeAssistant, catalogue: Catalogue, area: str) -> tuple[str, str] | None:
    """The area's mood and scene, or None while either is unset."""
    sleep = catalogue.defaults.sleep_or_default
    mood_id, scene_id = sleep.helper("mood", area), sleep.helper("scene", area)
    if not (mood_id and scene_id):
        return None
    mood, scene = area_state.read(hass, mood_id), area_state.read(hass, scene_id)
    return None if mood in NO_PICK or scene in NO_PICK else (mood, scene)


def expected(hass: HomeAssistant, catalogue: Catalogue, area: str, light: str, profile: LightProfile, mood: str, scene: str) -> list[Step]:
    """The calls that bring one dark light up in its area's scene. Empty when the plain turn-on stands."""
    if profile.wled_master or profile.no_auto or profile.magic_area_group:
        return []
    if mood == MOOD_ADAPTIVE:
        if profile.no_adaptive:
            return []
        plan = adaptive_plan(hass, catalogue, area, scene, light, apply_floor=scene != SCENE_SLEEP)
        return [Step(LIGHT, TURN_ON, dict(p.data), {"entity_id": list(p.entity_ids)}) for p in plan]
    if profile.wled_roles or scene not in catalogue.scenes:
        return []
    preset = resolve_scene_preset(catalogue, scene)
    kind = light_kind(profile)
    if kind == KIND_CT:
        pct = scene_warm_pct(profile, preset["warm"], profile.fixed_ct)
        return [Step(LIGHT, TURN_ON, {"brightness_pct": pct, "transition": 0}, {"entity_id": [light]})] if pct and pct > 0 else []
    if kind != KIND_RGB:
        return []
    pool = area_lights(hass, area)
    if light not in pool:
        pool.append(light)
    profiles = {e: profile if e == light else profile_from_hass(hass, e) for e in pool}
    paint = _scene(preset, pool, profiles, {e: light_kind(p) for e, p in profiles.items()})["lights"].get(light)
    if not paint:
        return []
    if "rgb_color" in paint or "effect" in paint or not preset["preset_id"]:
        return [Step(LIGHT, TURN_ON, {**paint, "transition": 0}, {"entity_id": [light]})]
    apply = {
        "preset_id": preset["preset_id"],
        "shuffle": True,
        "smart_shuffle": True,
        "targets": {"entity_id": [light]},
        "brightness": paint["brightness"],
        "transition": 0,
    }
    return [Step("scene_presets", "apply_preset", apply)]


def named_lights(hass: HomeAssistant, data: Any) -> list[str] | None:
    """The lights a call names, groups unexpanded. None for a call on every light."""
    if data.get(ATTR_ENTITY_ID) == ENTITY_MATCH_ALL:
        return None
    selected = async_extract_referenced_entity_ids(hass, TargetSelection(dict(data)), expand_group=False)
    return sorted(e for e in selected.referenced | selected.indirectly_referenced if e.startswith("light."))


def plans(hass: HomeAssistant, catalogue: Catalogue, lights: list[str]) -> dict[str, tuple[str, str, str, list[Step]]]:
    """Per taken light: its area, mood, scene and steps."""
    taken: dict[str, tuple[str, str, str, list[Step]]] = {}
    for light in lights:
        state = hass.states.get(light)
        if state is None or state.state != STATE_OFF or state.attributes.get(ATTR_ENTITY_ID) is not None:
            continue
        area = light_area(hass, light)
        if area is None or not in_lighting_area(catalogue, area) or in_flight(hass).get(area):
            continue
        pick = picked(hass, catalogue, area)
        if pick is None:
            continue
        steps = expected(hass, catalogue, area, light, profile_from_hass(hass, light), *pick)
        if steps:
            taken[light] = (area, *pick, steps)
    return taken


@callback
def async_setup_bare_turn_on(hass: HomeAssistant, loaded: Callable[[HomeAssistant], Any]) -> Callable[[], None]:
    """Wrap `light.turn_on`. Returns the callback that puts the original handler back."""
    installed: dict[str, Any] = {}

    async def forward(call: ServiceCall) -> Any:
        result = installed["original"].job.target(call)
        return await result if inspect.isawaitable(result) else result

    async def adopt(call: ServiceCall) -> bool:
        """Repaint the lights this call may take. True when the call is fully handled."""
        if hass.state is not CoreState.running or not hass.config_entries.async_loaded_entries(DOMAIN):
            return False
        catalogue: Catalogue = loaded(hass).catalogue
        if not enabled(catalogue) or not is_bare(call.data) or calls.is_ours(hass, call.context):
            return False
        lights = named_lights(hass, call.data)
        taken = plans(hass, catalogue, lights) if lights else {}
        if not taken:
            return False
        rest = [e for e in lights if e not in taken]
        if rest:
            data = {k: v for k, v in call.data.items() if k not in TARGET_KEYS} | {ATTR_ENTITY_ID: rest}
            await forward(ServiceCall(hass, call.domain, call.service, data, call.context, call.return_response))
        for light, (area, mood, scene, steps) in taken.items():
            with recording(decision_log(hass), area, SERVICE, {"entity_id": light, "context": call.context.id}):
                note_read(mood=mood, scene=scene, steps=[{"service": f"{s.domain}.{s.service}", "data": s.data} for s in steps])
                note_branch("scene" if mood != MOOD_ADAPTIVE else "adaptive")
                for step in steps:
                    data = dict(step.data)
                    if "transition" in call.data and step.domain == LIGHT:
                        data["transition"] = call.data["transition"]
                    await calls.async_call(hass, step.domain, step.service, data, parent=call.context, target=step.target)
        return True

    async def proxy(call: ServiceCall) -> Any:
        try:
            if await adopt(call):
                return None
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Bare turn-on: the call goes to the light unchanged")
        return await forward(call)

    @callback
    def install(_: Any = None) -> None:
        original = hass.services.async_services_for_domain(LIGHT).get(TURN_ON)
        if original is None or "original" in installed:
            return
        installed["original"] = original
        hass.services.async_register(LIGHT, TURN_ON, proxy, schema=original.schema, supports_response=original.supports_response)
        installed["proxy"] = hass.services.async_services_for_domain(LIGHT)[TURN_ON]

    install()
    cancel_start = async_at_started(hass, install) if "original" not in installed else (lambda: None)

    @callback
    def stop() -> None:
        cancel_start()
        original = installed.pop("original", None)
        current = hass.services.async_services_for_domain(LIGHT).get(TURN_ON)
        if original is not None and current is installed.get("proxy"):
            hass.services.async_register(LIGHT, TURN_ON, original.job.target, schema=original.schema, supports_response=original.supports_response)

    return stop
