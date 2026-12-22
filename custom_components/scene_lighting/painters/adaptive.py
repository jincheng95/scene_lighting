"""Adaptive painter: `script.paint_adaptive_lighting`.

`paint_adaptive` runs the plan of `adaptive.plan_adaptive_paint`. Every
call carries `continue_on_error`, so one failing light never stops the LUT
strips after it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..adaptive import plan_adaptive_paint, resolve_bounds, sun_position
from ..catalogue.schema import AdaptiveSettings
from ..colour import target_brightness, target_kelvin
from ..decisions import note_branch, note_read
from ..hassview import states
from ..labels import profile_from_hass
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
