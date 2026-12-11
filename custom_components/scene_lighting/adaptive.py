"""Adaptive paint plan: what `script.paint_adaptive_lighting` sends, as data.

`resolve_bounds` is PAL step [0], `colour.target_*` is step [1], and
`plan_adaptive_paint` is step [2]. The plan is a list of `light.turn_on`
calls in the order the script issues them. Nothing here touches devices.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from homeassistant.helpers import config_validation as cv

from .catalogue.schema import AdaptiveSettings, LutSettings
from .colour import Bounds, lut_rgbw
from .filters import to_float, to_int
from .labels import LightProfile, adaptive_level

UNSET_STATES = ("unknown", "unavailable", "None", None)

BOUND_KEYS = ("min_brightness", "max_brightness", "min_kelvin", "max_kelvin")


@dataclass(slots=True)
class PaintCall:
    """One `light.turn_on` call: targets plus service data."""

    entity_ids: list[str]
    data: dict[str, Any] = field(default_factory=dict)

    def service_data(self) -> dict[str, Any]:
        """Service data as Home Assistant hands it to the light service."""
        return {**self.data, "entity_id": list(self.entity_ids)}


def helper_slug(settings: AdaptiveSettings, area_id: str) -> str:
    """PAL `al_slug`: an area id as its bound helpers spell it."""
    return settings.helper_slug_aliases.get(area_id, area_id)


def resolve_bounds(
    settings: AdaptiveSettings,
    area_id: str,
    overrides: Mapping[str, Any],
    read_state: Callable[[str], Any],
) -> Bounds:
    """PAL [0]: an override above 0, else the per-area helper, else the global helper.

    `overrides` holds the script fields `bri_min_override`, `bri_max_override`,
    `k_min_override` and `k_max_override`. `read_state` answers like the
    `states()` template function. A global helper that does not parse falls
    back to the catalogue's hard default; a per-area helper that does not parse
    raises, as the script does.
    """
    slug = helper_slug(settings, area_id)
    fields = dict(zip(BOUND_KEYS, ("bri_min_override", "bri_max_override", "k_min_override", "k_max_override"), strict=True))
    values: dict[str, int] = {}
    for key, override_field in fields.items():
        override = to_int(overrides.get(override_field, 0))
        if override > 0:
            values[key] = override
            continue
        per_area = read_state(settings.area_helpers[key].format(slug=slug))
        if per_area not in UNSET_STATES:
            values[key] = to_int(per_area)
        else:
            values[key] = to_int(read_state(settings.global_helpers[key]), settings.fallback[key])
    return Bounds(values["min_brightness"], values["max_brightness"], values["min_kelvin"], values["max_kelvin"])


def sun_position(settings: AdaptiveSettings, read_state: Callable[[str], Any]) -> float:
    """PAL [0] `sp`: the sun position sensor, or the catalogue default when it does not parse."""
    return to_float(read_state(settings.sun_position_entity), settings.sun_position_default)


def plan_adaptive_paint(
    lights: Sequence[str],
    profiles: Mapping[str, LightProfile],
    target_bri: int,
    target_k: int,
    *,
    transition: Any = 1.0,
    apply_floor: Any = True,
    bri_divisor: Any = 1,
    lut: LutSettings | None = None,
) -> list[PaintCall]:
    """PAL [2]: split the lights into CT calls and SK6812 LUT calls.

    - [2b] one call for every CT light that its labels leave at the targets.
    - [2b2] one call per adjusted `level|Kelvin` group.
    - [2c] one call per `die|level` group of LUT strips, with a computed
      `rgbw_color`. A LUT strip takes its adjusted level but ignores `ct_shift`.

    Groups keep the order of first appearance. A light missing from `profiles`
    counts as unlabelled with no colour modes.
    """
    lut = lut or LutSettings()
    if len(lights) == 0:
        return []
    t, tk = to_int(target_bri), to_int(target_k)
    floor_on = cv.boolean(apply_floor)
    tr = to_float(transition)
    blank = LightProfile()

    adjusted: list[tuple[str, int, int, str]] = []
    for light in lights:
        b, k = adaptive_level(profiles.get(light, blank), t, tk, apply_floor=floor_on, bri_divisor=bri_divisor)
        if b != t or k != tk:
            adjusted.append((light, b, k, f"{b}|{k}"))

    lut_targets: list[tuple[str, int, int, str]] = []
    for light in lights:
        profile = profiles.get(light, blank)
        if profile.uses_lut:
            b = next((a[1] for a in adjusted if a[0] == light), t)
            lut_targets.append((light, profile.lut_die_k, b, f"{profile.lut_die_k}|{b}"))

    lut_ids = [x[0] for x in lut_targets]
    ct_lights = [light for light in lights if light not in lut_ids]
    ct_adjusted = [a for a in adjusted if a[0] in ct_lights]
    adjusted_ids = [a[0] for a in ct_adjusted]
    ct_main = [light for light in ct_lights if light not in adjusted_ids]

    calls: list[PaintCall] = []
    if ct_main:
        calls.append(PaintCall(ct_main, {"brightness_pct": t, "transition": tr, "color_temp_kelvin": tk}))
    for group in _unique(a[3] for a in ct_adjusted):
        level, kelvin = group.split("|")
        members = [a[0] for a in ct_adjusted if a[3] == group]
        calls.append(PaintCall(members, {"brightness_pct": to_int(level), "transition": tr, "color_temp_kelvin": to_int(kelvin)}))
    for group in _unique(x[3] for x in lut_targets):
        die, level = group.split("|")
        members = [x[0] for x in lut_targets if x[3] == group]
        rgbw = lut_rgbw(tk, to_int(die), lut.green_gain, lut.gamma)
        calls.append(PaintCall(members, {"brightness_pct": to_int(level), "transition": tr, "rgbw_color": rgbw}))
    return calls


def _unique(items: Any) -> list[Any]:
    out: list[Any] = []
    for item in items:
        if item not in out:
            out.append(item)
    return out
