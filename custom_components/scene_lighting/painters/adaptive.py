"""Adaptive painters: `script.paint_adaptive_lighting` and `script.paint_area_matter_adaptive`.

`paint_adaptive` runs the plan of `adaptive.plan_adaptive_paint`. Every
call carries `continue_on_error`, so one failing light never stops the LUT
strips after it. `paint_area_matter_adaptive` picks the area's Matter lights
from the same pool rules AMAL uses and hands them to the adaptive step.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..adaptive import plan_adaptive_paint, resolve_bounds, sun_position
from ..catalogue.schema import AdaptiveSettings
from ..colour import target_brightness, target_kelvin
from ..decisions import note_branch, note_read
from ..filters import to_float, to_int
from ..hassview import area_entities, label_entities, native, state_attr, states
from ..labels import LIGHT_NO_ADAPTIVE, LIGHT_NO_AUTO, MAGIC_AREA_GROUP, MATTER, profile_from_hass
from ..state import layer as area_state
from ..steps import Run, required


async def paint_adaptive(run: Run, data: Mapping[str, Any]) -> None:
    """Paint brightness and colour temperature from the sun position."""
    hass = run.hass
    settings: AdaptiveSettings = required(run.catalogue.defaults.adaptive, "adaptive")
    area = data.get("area_id")
    bounds = resolve_bounds(settings, area, data, lambda e: area_state.read(hass, e))
    sun = sun_position(settings, lambda e: states(hass, e))
    divisor = data.get("bri_divisor", 1)
    target_bri = target_brightness(sun, bounds, divisor, data.get("bri_clamp_min", 0), data.get("bri_clamp_max", 100))
    target_k = target_kelvin(sun, bounds)
    lights = list(data.get("lights") or [])
    note_read(sun_position=sun, bounds=[bounds.bri_min, bounds.bri_max, bounds.k_min, bounds.k_max], target_bri=target_bri, target_k=target_k)
    if not lights:
        note_branch("no lights")
        return
    profiles = {light: profile_from_hass(hass, light) for light in lights}
    plan = plan_adaptive_paint(
        lights,
        profiles,
        target_bri,
        target_k,
        transition=data.get("transition", 1.0),
        apply_floor=data.get("apply_floor", True),
        bri_divisor=divisor,
        lut=run.catalogue.defaults.lut,
    )
    for paint in plan:
        await run.call("light", "turn_on", paint.data, entities=paint.entity_ids, coe=True)


def matter_target(run: Run, area: Any, exclude: Any) -> list[str]:
    """PAMA [0]: area lights that are Matter, adaptive, automatic, not excluded and not groups."""
    hass = run.hass
    no_auto = label_entities(hass, LIGHT_NO_AUTO) + label_entities(hass, MAGIC_AREA_GROUP)
    no_adaptive = label_entities(hass, LIGHT_NO_ADAPTIVE)
    matter = label_entities(hass, MATTER)
    excluded = exclude if exclude is not None else []
    return [
        e
        for e in area_entities(hass, area)
        if e.startswith("light.")
        and e not in no_auto
        and e not in excluded
        and e not in no_adaptive
        and e in matter
        and state_attr(hass, e, "entity_id") is None
    ]


async def paint_area_matter_adaptive(run: Run, data: Mapping[str, Any]) -> None:
    """Paint the area's Matter lights through the adaptive step."""
    area = data.get("area_name")
    target = matter_target(run, area, data.get("exclude_entities", []))
    note_read(matter_target=target)
    if not target:
        return
    await run.step(
        "paint_adaptive_lighting",
        {
            "area_id": native(area),
            "lights": target,
            "transition": to_float(data.get("transition", 0)),
            "bri_min_override": to_int(data.get("bri_min_override", 0)),
            "bri_max_override": to_int(data.get("bri_max_override", 0)),
            "k_min_override": to_int(data.get("k_min_override", 0)),
            "k_max_override": to_int(data.get("k_max_override", 0)),
            "bri_divisor": to_float(data.get("bri_divisor", 1)),
            "bri_clamp_min": to_int(data.get("bri_clamp_min", 0)),
            "bri_clamp_max": to_int(data.get("bri_clamp_max", 100)),
            "apply_floor": native(data.get("apply_floor", True)),
        },
    )
