"""Paint preview for the panel: what the resolvers and planners give for a mood and scene.

Nothing here calls a service. The light pool comes from the area registry
and the labels, not from the Magic Areas groups, and the preview takes no
tracker, resume, Glow or Sleep case into account. It answers "what would
this scene send to these lights", not "what will the next run do".
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from .adaptive import plan_adaptive_paint, resolve_bounds, sun_position
from .catalogue.schema import Catalogue
from .colour import target_brightness, target_kelvin
from .const import MOOD_ADAPTIVE
from .hassview import area_entities, state_attr, states
from .labels import LightProfile, counts_as_warm_on, profile_from_hass, scene_level, scene_warm_pct
from .painters.area import bound_overrides
from .painters.scene import boosted_brightness
from .resolvers import resolve_scene_preset, resolve_wled_preset, resolve_wled_scene_effect, wled_role_key
from .state import layer as area_state
from .wled import PIN_BRIGHTNESS, role_configs

KIND_MASTER = "wled_master"
KIND_SEGMENT = "wled_segment"
KIND_RGB = "rgb"
KIND_CT = "brightness_only"


def light_kind(profile: LightProfile) -> str:
    """How the painters treat a light: WLED master, WLED segment, colour or brightness-only."""
    if profile.wled_master:
        return KIND_MASTER
    if profile.wled_roles:
        return KIND_SEGMENT
    return KIND_RGB if profile.is_rgb else KIND_CT


def area_lights(hass: HomeAssistant, area: str) -> list[str]:
    """The area's lights, less groups and lights the labels keep out of the pools."""
    out = []
    for entity_id in area_entities(hass, area):
        if not entity_id.startswith("light.") or state_attr(hass, entity_id, ATTR_ENTITY_ID) is not None:
            continue
        profile = profile_from_hass(hass, entity_id)
        if not (profile.no_auto or profile.magic_area_group):
            out.append(entity_id)
    return out


def _adaptive(
    hass: HomeAssistant,
    catalogue: Catalogue,
    area: str,
    scene: str,
    lights: Sequence[str],
    profiles: dict[str, LightProfile],
) -> dict[str, Any]:
    settings = catalogue.defaults.adaptive
    if settings is None:
        return {"error": "defaults.adaptive is not set"}
    areas = catalogue.defaults.areas
    row = bound_overrides(areas, area, scene) if areas is not None else {}
    overrides = {f"{k}_override": v for k, v in row.items()}
    read = lambda entity_id: states(hass, entity_id)  # noqa: E731
    try:
        bounds = resolve_bounds(settings, area, overrides, lambda e: area_state.read(hass, e))
    except ValueError as err:
        return {"error": str(err)}
    sun = sun_position(settings, read)
    target_bri = target_brightness(sun, bounds)
    target_k = target_kelvin(sun, bounds)
    paint = [e for e in lights if not profiles[e].wled_master and not (profiles[e].no_adaptive and profiles[e].wled_roles)]
    plan = plan_adaptive_paint(paint, profiles, target_bri, target_k, lut=catalogue.defaults.lut)
    return {
        "sun_position": sun,
        "bounds": {"bri_min": bounds.bri_min, "bri_max": bounds.bri_max, "k_min": bounds.k_min, "k_max": bounds.k_max},
        "overrides": row,
        "target_bri": target_bri,
        "target_k": target_k,
        "calls": [{"entity_ids": list(c.entity_ids), "data": dict(c.data)} for c in plan],
    }


def _scene(preset: dict[str, Any], lights: Sequence[str], profiles: dict[str, LightProfile], kinds: dict[str, str]) -> dict[str, Any]:
    warm = preset["warm"]
    rgb = [e for e in lights if kinds[e] == KIND_RGB]
    ct = [e for e in lights if kinds[e] == KIND_CT]
    warm_on = sum(1 for e in ct if counts_as_warm_on(profiles[e], warm, profiles[e].fixed_ct))
    sp_brightness = boosted_brightness(preset["preset_bri"], len(rgb), len(ct), warm_on)
    dominant = preset["dominant"] if len(preset["dominant"]) == 3 else None
    per_light: dict[str, dict[str, Any]] = {}
    for e in rgb:
        p = profiles[e]
        per_light[e] = {"brightness": scene_level(p, sp_brightness)}
        if dominant and p.dominant_colour_only:
            per_light[e]["rgb_color"] = dominant
        if e in preset["effects"]:
            per_light[e]["effect"] = preset["effects"][e]
    for e in ct:
        per_light[e] = {"brightness_pct": scene_warm_pct(profiles[e], warm, profiles[e].fixed_ct)}
    return {"sp_brightness": sp_brightness, "warm": warm, "warm_on": warm_on, "lights": per_light}


def preview(
    hass: HomeAssistant,
    catalogue: Catalogue,
    mood: str,
    scene: str,
    area: str | None = None,
    entity_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The resolved scene, role map and per-light paint for a mood and scene."""
    preset = resolve_scene_preset(catalogue, scene)
    key = wled_role_key(mood, scene)
    roles = resolve_wled_scene_effect(catalogue, mood, scene)
    painted = role_configs(catalogue, mood, scene)
    lights = list(entity_ids) if entity_ids is not None else (area_lights(hass, area) if area else [])
    profiles = {e: profile_from_hass(hass, e) for e in lights}
    kinds = {e: light_kind(profiles[e]) for e in lights}
    adaptive = _adaptive(hass, catalogue, area or "", scene, lights, profiles) if mood == MOOD_ADAPTIVE else None
    scene_paint = _scene(preset, lights, profiles, kinds) if mood != MOOD_ADAPTIVE else None

    adaptive_by_light = {e: call["data"] for call in (adaptive or {}).get("calls", []) for e in call["entity_ids"]}
    rows = []
    for e in lights:
        p = profiles[e]
        row: dict[str, Any] = {
            "entity_id": e,
            "name": state_attr(hass, e, "friendly_name") or e,
            "kind": kinds[e],
            "roles": sorted(p.wled_roles),
            "flags": p.to_dict()["flags"],
            "invalid": [i.to_dict() for i in p.invalid],
        }
        if kinds[e] == KIND_MASTER:
            row["paint"] = {"brightness": PIN_BRIGHTNESS}
        elif e in adaptive_by_light:
            row["paint"] = adaptive_by_light[e]
        elif scene_paint is not None and e in scene_paint["lights"]:
            row["paint"] = scene_paint["lights"][e]
        if kinds[e] == KIND_SEGMENT:
            row["role_config"] = {role: painted[role] for role in sorted(p.wled_roles) if role in painted}
        rows.append(row)

    return {
        "mood": mood,
        "scene": scene,
        "area": area,
        "found": scene in catalogue.scenes,
        "scene_preset": preset,
        "wled_role_key": key,
        "wled_roles": roles,
        "wled_roles_source": "scene" if key in catalogue.wled_roles else "defaults",
        "wled_preset": resolve_wled_preset(hass, area, mood, scene) if area else None,
        "adaptive": adaptive,
        "scene_paint": scene_paint,
        "lights": rows,
    }
