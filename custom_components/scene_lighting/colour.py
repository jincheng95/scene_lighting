"""Colour maths: the sun curve, Kelvin snapping and the SK6812 warm-white LUT.

Every function restates one template of `script.paint_adaptive_lighting`
(PAL) with the same operation order, so the results match bit for bit.

The scripts convert no colours between xy and RGB. Scene presets store both
forms side by side, and the catalogue keeps them as stored.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

from .filters import ha_round, to_float, to_int

# PAL [2c] calibration constants. The catalogue defaults carry the live values.

DEFAULT_GREEN_GAIN = 1.635
DEFAULT_GAMMA = 2.8


@dataclass(frozen=True, slots=True)
class Bounds:
    """Adaptive brightness (percent) and colour temperature (Kelvin) bounds."""

    bri_min: int
    bri_max: int
    k_min: int
    k_max: int


def target_brightness(
    sun_position: float,
    bounds: Bounds,
    bri_divisor: float = 1,
    clamp_min: int = 0,
    clamp_max: int = 100,
) -> int:
    """PAL [1] `target_bri`.

    Above the horizon the level sits at the maximum. Below it the level falls
    linearly to the minimum at a sun position of -1. Glow then divides and
    clamps the result.
    """
    d = to_float(bri_divisor)
    cmin = to_int(clamp_min)
    cmax = to_int(clamp_max)
    if sun_position > 0:
        base = bounds.bri_max
    else:
        base = ha_round((bounds.bri_max - bounds.bri_min) * (1 + sun_position) + bounds.bri_min)
    return max(cmin, min(ha_round(base / d), cmax))


def target_kelvin(sun_position: float, bounds: Bounds) -> int:
    """PAL [1] `target_k`: linear in sun position above the horizon, snapped to 50 K."""
    if sun_position > 0:
        ct = (bounds.k_max - bounds.k_min) * sun_position + bounds.k_min
        return 50 * ha_round(ct / 50)
    return bounds.k_min


def _log(value: float) -> float:

    # Home Assistant's `log` filter divides by log(e) explicitly.

    return math.log(value, math.e)


def wled_kelvin_to_rgb(kelvin: float) -> tuple[float, float, float]:
    """WLED's `colorKtoRGB` curve, clamped to 0..255 and normalised to 0..1."""
    t = kelvin / 100.0
    if t <= 66:
        r = 255.0
        g = 99.4708025861 * _log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * _log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * (t - 60) ** -0.1332047592
        g = 288.1221695283 * (t - 60) ** -0.0755148492
        b = 255.0
    return tuple(max(min(c, 255.0), 0.0) / 255.0 for c in (r, g, b))  # type: ignore[return-value]


def lut_rgbw(
    target_k: int,
    die_k: int,
    green_gain: float = DEFAULT_GREEN_GAIN,
    gamma: float = DEFAULT_GAMMA,
) -> list[int]:
    """PAL [2c] `rgbw_color` for an SK6812 strip with a fixed warm-white die.

    At or above the die's Kelvin the die supplies as much of the target as it
    can, and RGB adds only the residual. Below the die's Kelvin the die stays
    at full and only red is added. All four channels are gamma-encoded, because
    WLED applies gamma to white too.
    """
    tg = wled_kelvin_to_rgb(target_k)
    di = wled_kelvin_to_rgb(die_k)
    if target_k >= die_k:
        dw = min(tg[0] / di[0], tg[1] / di[1], (tg[2] / di[2]) if di[2] > 0.0001 else 99.0, 1.0)
        rr = max(tg[0] - dw * di[0], 0.0)
        rg = max(tg[1] - dw * di[1], 0.0) * green_gain
        rb = max(tg[2] - dw * di[2], 0.0)
    else:
        dw = 1.0
        rr = max(((di[1] / tg[1]) - 1.0) if tg[1] > 0.0001 else 0.0, 0.0)
        rg = 0.0
        rb = 0.0
    return [ha_round(255 * min(c, 1.0) ** (1.0 / gamma)) for c in (rr, rg, rb, dw)]
