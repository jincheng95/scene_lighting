"""Scene preset painter: `script.apply_scene_preset_body` (ASPB).

Order of work, as the script does it.

1. Resolve the scene and compose `sp_target` and the RGB brightness boost.
2. Read the external-change stamp. Wake only masters that are off, and
   never for an external change.
3. CT warm-dim each brightness-only light (fixed-CT warm level, task floor,
   brightness floor, ceiling).
4. Exact-preset lights load their own device preset; the rest go back to
   Solid.
5. Resolve and load the area's WLED preset, recording the request first.
6. Recompose `sp_target` for the preset tier, then split off dominant-colour
   and native-effect lights.
7. Pin the masters at 255, after the fade when the load moved them.
8. Apply the scene preset once per brightness group, statically or with a
   dynamic loop started in the background.
9. On a transition with no device preset, run the WLED effects layer.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..const import SCENE_BOOST_FLOOR
from ..decisions import note_branch, note_read
from ..filters import ha_round, jinja_str, to_float, to_int
from ..hassview import device_entities, device_id, expand, is_state, label_entities, native, now_timestamp, state_attr, states
from ..labels import (
    SCENE_DOMINANT_COLOUR_ONLY,
    WLED_EXACT_PRESET,
    WLED_FUNCTIONAL,
    counts_as_warm_on,
    profile_from_hass,
    scene_level,
    scene_warm_pct,
)
from ..resolvers import resolve_scene_preset, resolve_wled_preset
from ..steps import Run
from .. import wled
from ..state import layer as area_state


def boosted_brightness(preset_bri: Any, rgb_count: int, ct_count: int, warm_on: int) -> int:
    """ASPB `sp_brightness`: lift colour lights when the CT lights stay dark.

    With colour and CT lights both present, the level scales by
    `(colour + ct) / (colour + lit ct)`, clamped to 13-255.
    """
    bri = to_int(preset_bri)
    if bri > 0 and rgb_count > 0 and ct_count > 0:
        factor = float(rgb_count + ct_count) / float(rgb_count + warm_on)
        return min(max(SCENE_BOOST_FLOOR, ha_round(bri * factor)), 255)
    return bri


def brightness_groups(run: Run, sp_target: list[str], sp_brightness: int) -> list[dict[str, Any]]:
    """ASPB `sp_groups`: the main group, then one group per floor or ceiling level."""
    adjusted = []
    for light in sp_target:
        level = scene_level(profile_from_hass(run.hass, light), sp_brightness)
        if level != sp_brightness:
            adjusted.append((light, level))
    capped = [light for light, _ in adjusted]
    main = [light for light in sp_target if light not in capped]
    groups = [{"t": main, "b": sp_brightness}] if main else []
    levels: list[int] = []
    for _, level in adjusted:
        if level not in levels:
            levels.append(level)
    groups.extend({"t": [light for light, b in adjusted if b == level], "b": level} for level in levels)
    return groups


async def apply_scene_preset_body(run: Run, data: Mapping[str, Any]) -> None:
    """Paint one SP scene over the pools the caller passes."""
    hass = run.hass
    area = data.get("area_name")
    mood = data.get("mood")
    preset = data.get("preset")
    transition = native(data["transition"]) if "transition" in data else ""
    is_resume = data.get("is_resume")
    rgb_lights = list(data.get("rgb_lights") or [])
    standalone = list(data.get("standalone_lights") or [])
    ct_lights = list(data.get("brightness_only_lights") or [])
    ct_fixed = list(data.get("ct_fixed") or [])
    segments = list(data.get("wled_segments") or [])
    masters = list(data.get("wled_master_in_area") or [])
    area_has_wled = data.get("area_has_wled")
    tracking = data.get("tracking_entity", "")

    # 1. Resolve and compose.

    scene = resolve_scene_preset(run.catalogue, native(preset))
    functional = label_entities(hass, WLED_FUNCTIONAL)
    sp_target = [e for e in rgb_lights if e not in functional] + standalone
    dynamic_on = is_state(hass, run.helper("dynamic_scenes"), "on")
    interval = to_int(states(hass, run.helper("dynamic_interval")), 60)
    warm = to_int(scene["warm"])
    warm_on = sum(1 for e in ct_lights if counts_as_warm_on(profile_from_hass(hass, e), warm, e in ct_fixed))
    sp_brightness = boosted_brightness(scene["preset_bri"], len(rgb_lights), len(ct_lights), warm_on)

    # 2. External change and the early wake.

    external = wled.external_change(hass, run.helper("external_preset_change"), area, mood, preset, now_timestamp())
    wake = [s.entity_id for s in expand(hass, masters) if s.state != "on"]
    pre_pinned = wled.masters_pre_pinned(hass, masters)
    note_read(sp_target=sp_target, sp_brightness=sp_brightness, external_change=external, wake=wake, pre_pinned=pre_pinned)
    if not external and wake:
        await run.call("light", "turn_on", entities=wake, coe=True)

    # 3. CT warm-dim.

    for light in ct_lights:
        pct = scene_warm_pct(profile_from_hass(hass, light), warm, light in ct_fixed)
        if pct > 0:
            await run.call("light", "turn_on", {"brightness_pct": pct, "transition": transition}, entities=light, coe=True)
        elif not is_state(hass, light, "off"):
            await run.call("light", "turn_off", {"transition": transition}, entities=light, coe=True)

    # 4. Exact-preset lights.

    preset_info: dict[str, Any] = {"mode": "none", "name": "", "select": ""}
    loaded = False
    exact_lights = [e for e in label_entities(hass, WLED_EXACT_PRESET) if e in rgb_lights + standalone]
    hits = wled.exact_hits(hass, exact_lights, mood, preset)
    hit_ids = [h["e"] for h in hits]
    misses = [e for e in exact_lights if e not in hit_ids]
    active_helper = run.helper("exact_preset_active")
    for hit in hits:
        if states(hass, hit["select"]) != hit["name"] or not is_state(hass, hit["e"], "on"):
            await run.call("select", "select_option", {"option": native(hit["name"])}, entities=hit["select"], coe=True)
        value = wled.with_exact_active(wled.exact_active(hass, active_helper), hit["e"])
        await area_state.write(run, active_helper, native(value), coe=True)
    if misses:
        await run.step("wled_exact_preset_release", {"lights": misses}, coe=True)

    # 5. The area's device preset.

    if area_has_wled or masters:
        preset_info = resolve_wled_preset(hass, native(area), native(mood), native(preset))
        note_read(wled_preset=preset_info)
        if preset_info["mode"] != "none":
            if not external and states(hass, preset_info["select"]) != preset_info["name"]:
                note_branch(f"load {preset_info['mode']}")
                ledger = run.helper("ha_preset_requests")
                value = wled.ledger_with_request(area_state.read(hass, ledger), preset_info["name"], now_timestamp())
                await area_state.write(run, ledger, native(value), coe=True)
                await run.call("select", "select_option", {"option": native(preset_info["name"])}, entities=preset_info["select"])
                loaded = True

    # 6. Recompose for the preset tier, then dominant-colour and native-effect lights.

    if preset_info["mode"] == "scene":
        device = device_entities(hass, device_id(hass, masters[0])) if (not area_has_wled and masters) else []
        sp_target = [e for e in sp_target if e not in segments and e not in device]
    else:
        sp_target = sp_target + [s for s in segments if s not in functional and s not in sp_target]
    dominant = scene.get("dominant") or []
    dom_label = label_entities(hass, SCENE_DOMINANT_COLOUR_ONLY)
    dom_lights = [e for e in sp_target if e not in hit_ids and e in dom_label] if len(dominant) == 3 else []
    sp_target = [e for e in sp_target if e not in hit_ids and e not in dom_lights]
    for group in brightness_groups(run, dom_lights, sp_brightness):
        await run.call("light", "turn_on", {"rgb_color": dominant, "brightness": group["b"], "transition": 0}, entities=group["t"], coe=True)
    fx_map = scene.get("effects") or {}
    fx_lights = [e for e in sp_target if e in fx_map and fx_map[e] in (state_attr(hass, e, "effect_list") or [])]
    sp_target = [e for e in sp_target if e not in fx_lights]
    for light in fx_lights:
        await run.call("light", "turn_on", {"effect": native(fx_map[light])}, entities=light, coe=True)
        level = scene_level(profile_from_hass(hass, light), sp_brightness)
        await run.call("light", "turn_on", {"brightness": level}, entities=light, coe=True)

    # 7. Master pin.

    tiers = ("none", "mood", "solid") if (is_resume or not area_has_wled) else ("mood", "solid")
    if masters and preset_info["mode"] in tiers:
        if loaded and not pre_pinned:
            await run.delay(wled.FADE_WAIT)
        await run.call("light", "turn_on", {"brightness": wled.PIN_BRIGHTNESS}, entities=masters, coe=True)

    # 8. Scene preset paint, once per brightness group.

    groups = brightness_groups(run, sp_target, sp_brightness)
    note_read(sp_target_final=sp_target, groups=groups, dynamic=dynamic_on)
    if sp_target:
        for group in groups:
            apply = {
                "preset_id": native(scene["preset_id"]),
                "shuffle": True,
                "smart_shuffle": True,
                "targets": {"entity_id": group["t"]},
                "brightness": to_int(group["b"]),
                "transition": 0,
            }
            await run.call("scene_presets", "apply_preset", apply)
            if dynamic_on:
                await run.step_async(
                    "start_dynamic_scene_async",
                    {
                        "preset_id": native(scene["preset_id"]),
                        "target_entities": group["t"],
                        "brightness": to_int(group["b"]),
                        "interval": interval,
                        "transition": ha_round(to_float(interval) / 2),
                        "tracking_entity": native(tracking),
                        "expected_tracking": native(f"on/{jinja_str(mood)}:{jinja_str(preset)}"),
                    },
                )

    # 9. Effects layer on a transition with no device preset.

    if not is_resume and area_has_wled and preset_info["mode"] == "none":
        await run.step(
            "apply_wled_area",
            {"area_name": native(area), "mood": native(mood), "preset": native(preset), "segment_preset": ""},
        )
