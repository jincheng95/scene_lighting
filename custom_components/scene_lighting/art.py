"""Wave art: abstract SVG drawn from a scene palette.

The functions are pure. The output depends only on the scene name (the
random seed), the palette, the style and the aspect, so identical input
gives identical bytes. The SVG holds numbers and colours only, never text.

Geometry is drawn at a viewBox height of 400; the width follows the aspect.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
import hashlib
import math
import random

STYLES = ("layers", "arcs", "ribbons")

# Bump when a drawing changes, so cached revisions and ETags move on.

ART_VERSION = 1

HEIGHT = 400
DEFAULT_KELVIN = (2700, 5000)

type Rgb = tuple[int, int, int]


# --- Colour helpers ---------------------------------------------------------------


def lum(c: Sequence[int]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def mix(a: Sequence[int], b: Sequence[int], t: float) -> list[int]:
    return [round(a[i] + (b[i] - a[i]) * t) for i in range(3)]


def hexc(c: Sequence[float]) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in c)


def ramp(cols: Sequence[Sequence[int]], n: int) -> list[list[int]]:
    """n colours along the palette, lightest first."""
    cols = sorted(cols, key=lum, reverse=True)
    if len(cols) == 1:
        cols = [mix(cols[0], [255, 255, 255], 0.6), cols[0], mix(cols[0], [0, 0, 0], 0.35)]
    out = []
    for i in range(n):
        p = i / (n - 1) * (len(cols) - 1)
        k = min(int(p), len(cols) - 2)
        out.append(mix(cols[k], cols[k + 1], p - k))
    return out


def kelvin_rgb(kelvin: float) -> Rgb:
    """The sRGB colour of a black body at `kelvin`, as a display swatch."""
    t = kelvin / 100.0
    if t <= 66:
        r = 255.0
        g = 99.4708025861 * math.log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * (t - 60) ** -0.1332047592
        g = 288.1221695283 * (t - 60) ** -0.0755148492
        b = 255.0
    return tuple(round(max(0.0, min(255.0, c))) for c in (r, g, b))  # type: ignore[return-value]


def kelvin_palette(k_min: int, k_max: int) -> list[Rgb]:
    """Warm to cool whites across a Kelvin range: the palette of a scene with no colours."""
    lo, hi = sorted((k_min, k_max))
    if lo == hi:
        return [kelvin_rgb(lo)]
    return [kelvin_rgb(lo), kelvin_rgb((lo + hi) / 2), kelvin_rgb(hi)]


# --- Shapes -----------------------------------------------------------------------


def _edge(rng: random.Random, base: float, amp: float, w: float, pts: int = 72) -> list[str]:
    f1, f2 = rng.uniform(0.7, 1.3), rng.uniform(1.8, 2.6)
    p1, p2 = rng.uniform(0, 6.28), rng.uniform(0, 6.28)
    out = []
    for i in range(pts + 1):
        x = w * i / pts
        t = 2 * math.pi * i / pts
        y = base + amp * math.sin(f1 * t + p1) + amp * 0.35 * math.sin(f2 * t + p2)
        out.append(f"{x:.1f},{y:.1f}")
    return out


def _band(rng: random.Random, base: float, amp: float, fill: str, w: float, h: float, extra: str = "") -> str:
    pts = _edge(rng, base, amp, w)
    return f'<path d="M{" L".join(pts)} L{w},{h} L0,{h} Z" fill="{fill}" {extra}/>'


def _rng(style: str, name: str) -> random.Random:
    return random.Random(hashlib.sha256((style + name).encode()).digest())


# --- Styles -----------------------------------------------------------------------

# Each style returns (defs, body). `uid` makes the ids unique per SVG.


def _layers(name: str, cols: Sequence[Sequence[int]], w: int, h: int, uid: str) -> tuple[str, str]:
    rng = _rng("layers", name)
    n = 5
    c = ramp(cols, n)
    s = [f'<rect width="{w}" height="{h}" fill="{hexc(c[0])}"/>']
    for i in range(1, n):
        base = h * (i / n) + rng.uniform(-12, 12)
        s.append(_band(rng, base, h * 0.07, hexc(c[i]), w, h, extra=f'filter="url(#sh-{uid})"'))
    defs = (
        f'<filter id="sh-{uid}" x="-5%" y="-30%" width="110%" height="160%">'
        '<feDropShadow dx="0" dy="-5" stdDeviation="7" flood-color="#000" flood-opacity="0.28"/></filter>'
    )
    return defs, "".join(s)


def _arcs(name: str, cols: Sequence[Sequence[int]], w: int, h: int, uid: str) -> tuple[str, str]:
    """One arc per palette colour, cycling. Each arc fades toward the next arc's colour."""
    rng = _rng("arcs", name)
    seen: set[tuple[int, ...]] = set()
    pal: list[Sequence[int]] = []
    for c in cols:
        if tuple(c) not in seen:
            seen.add(tuple(c))
            pal.append(c)
    pal = pal[:9]
    rng.shuffle(pal)
    n = len(pal)
    r = h * 0.78
    step = w / (5 + rng.randint(0, 2))
    defs = []
    for i, c in enumerate(pal):
        nxt = pal[(i + 1) % n] if n > 1 else mix(c, [255, 255, 255], 0.6)
        defs.append(
            f'<linearGradient id="rg{i + 1}-{uid}" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="{hexc(c)}"/>'
            f'<stop offset="0.14" stop-color="{hexc(c)}"/><stop offset="0.55" stop-color="{hexc(mix(c, nxt, 0.7))}"/></linearGradient>'
        )
    s = [f'<rect width="{w}" height="{h}" fill="{hexc(pal[-1])}"/>']
    x, k = -r * 1.6, 0
    while x < w + r:
        s.append(f'<circle cx="{x + r:.1f}" cy="{h / 2}" r="{r:.1f}" fill="url(#rg{k % n + 1}-{uid})"/>')
        x += step
        k += 1
    return "".join(defs), "".join(s)


def _ribbons(name: str, cols: Sequence[Sequence[int]], w: int, h: int, uid: str) -> tuple[str, str]:
    rng = _rng("ribbons", name)
    n = 9
    c = ramp(cols, n)
    big = 1000
    defs, s = [], [f'<rect width="{w}" height="{h}" fill="{hexc(c[0])}"/>']
    for i in range(1, n):
        light = mix(c[i], [255, 255, 255], 0.55)
        defs.append(
            f'<linearGradient id="rg{i}-{uid}" x1="0" x2="1" y1="0" y2="0"><stop offset="0.15" stop-color="{hexc(c[i])}"/>'
            f'<stop offset="0.85" stop-color="{hexc(light)}"/></linearGradient>'
        )
        base = big * (0.18 + 0.64 * i / n)
        s.append(_band(rng, base, 34, f"url(#rg{i}-{uid})", big, big, extra=f'filter="url(#rs-{uid})"'))
    defs.append(
        f'<filter id="rs-{uid}" x="-5%" y="-10%" width="110%" height="120%">'
        '<feDropShadow dx="0" dy="-3" stdDeviation="5" flood-color="#000" flood-opacity="0.16"/></filter>'
    )
    body = f'{s[0]}<g transform="translate({w / 2},{h / 2}) rotate(-58) translate({-big / 2},{-big / 2})">{"".join(s[1:])}</g>'
    return "".join(defs), body


_DRAW = {"layers": _layers, "arcs": _arcs, "ribbons": _ribbons}


# --- Document ---------------------------------------------------------------------


def render(name: str, palette: Sequence[Sequence[int]], style: str, width: int, height: int) -> str:
    """An SVG document for a scene in one style, sized `width` x `height`.

    An empty palette draws warm to cool whites. Raises ValueError for an unknown style.
    """
    if style not in _DRAW:
        raise ValueError(f"unknown wave style {style!r}")
    cols = tuple(tuple(int(v) for v in c[:3]) for c in palette) or tuple(kelvin_palette(*DEFAULT_KELVIN))
    return _render(name, cols, style, width, height)


@lru_cache(maxsize=512)
def _render(name: str, cols: tuple[tuple[int, ...], ...], style: str, width: int, height: int) -> str:
    w = round(HEIGHT * width / height)
    uid = hashlib.sha256(repr((ART_VERSION, style, name, cols, w)).encode()).hexdigest()[:8]
    defs, body = _DRAW[style](name, cols, w, HEIGHT, uid)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {HEIGHT}" width="{width}" height="{height}" '
        f'preserveAspectRatio="xMidYMid slice"><defs>{defs}</defs>{body}</svg>'
    )
