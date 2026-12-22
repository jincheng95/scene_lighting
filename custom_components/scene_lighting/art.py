"""Abstract art: SVG drawn from a scene palette.

The functions are pure. The output depends only on the scene name (the
random seed), the palette, the type and the aspect, so identical input
gives identical bytes. The SVG holds numbers and colours only, never text.

Geometry is drawn at a viewBox height of 400; the width follows the aspect.

Each type is one function that draws on a `Canvas`. Most shapes go through
`Canvas.sheet`, which gives a shape its depth: a cast shadow below, a
gradient fill, a blurred light just inside the edge and a thin bright rim.
`Canvas.blend` and `Canvas.fall` shade a surface across its width instead, in
many narrow steps, for folds, silk and land.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
import hashlib
import colorsys
import math
import random

# Bump when a drawing changes, so cached revisions and ETags move on.

ART_VERSION = 4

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


# --- Canvas -----------------------------------------------------------------------

type Point = tuple[float, float]
type Stop = tuple[float, Sequence[float], float]

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)


def lighter(c: Sequence[int], t: float) -> list[int]:
    return mix(c, WHITE, t)


def darker(c: Sequence[int], t: float) -> list[int]:
    """Toward a deep shade of the colour itself, so shadows keep their hue."""
    return mix(c, [v * 0.08 for v in c], t)


def distinct(cols: Sequence[Sequence[int]]) -> list[Sequence[int]]:
    return list(dict.fromkeys(tuple(c) for c in cols))


def n(v: float) -> str:
    return f"{v:.1f}".removesuffix(".0")


def smooth(points: Sequence[Point], *, move: bool = True) -> str:
    """A path through the points with rounded turns (Catmull-Rom as cubics)."""
    out = [f"M{n(points[0][0])},{n(points[0][1])}" if move else f"L{n(points[0][0])},{n(points[0][1])}"]
    for i in range(len(points) - 1):
        p0, p1, p2, p3 = points[max(i - 1, 0)], points[i], points[i + 1], points[min(i + 2, len(points) - 1)]
        a = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        b = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        out.append(f"C{n(a[0])},{n(a[1])} {n(b[0])},{n(b[1])} {n(p2[0])},{n(p2[1])}")
    return " ".join(out)


def along(tones: Sequence[Sequence[int]], u: float) -> list[int]:
    """The colour at `u`, 0 to 1, of a run of tones, easing through each."""
    at = min(max(u, 0), 1) * (len(tones) - 1)
    k = min(int(at), len(tones) - 2)
    s = at - k
    return mix(tones[k], tones[k + 1], s * s * (3 - 2 * s))


def rich(c: Sequence[int]) -> list[int]:
    """The colour with its greyness taken out and a little darker, so pale palettes still have a strong tone."""
    mean = sum(c) / 3
    return darker([max(0, min(255, round(mean + (v - mean) * 1.9))) for v in c], 0.18)


def oklab_mix(a: Sequence[int], b: Sequence[int], t: float) -> list[int]:
    """A blend of two colours in OKLab, which keeps the middle of a gradient clear where plain RGB turns grey."""

    def lab(c: Sequence[int]) -> tuple[float, float, float]:
        r, g, bl = (v / 3294.6 if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in c)
        x, y, z = ((p * r + q * g + s * bl) ** (1 / 3) for p, q, s in ((0.41222, 0.53633, 0.05145), (0.2119, 0.6807, 0.1074), (0.0883, 0.28172, 0.62998)))
        return 0.21045 * x + 0.79362 * y - 0.00407 * z, 1.978 * x - 2.42859 * y + 0.45059 * z, 0.0259 * x + 0.78277 * y - 0.80868 * z

    li, u, v = (p + (q - p) * t for p, q in zip(lab(a), lab(b), strict=True))
    x, y, z = (li + 0.39634 * u + 0.2158 * v) ** 3, (li - 0.10556 * u - 0.06385 * v) ** 3, (li - 0.08948 * u - 1.29149 * v) ** 3
    out = 4.07674 * x - 3.30771 * y + 0.23097 * z, -1.26844 * x + 2.60976 * y - 0.34132 * z, -0.0042 * x - 0.70342 * y + 1.70761 * z
    return [max(0, min(255, round(255 * (12.92 * w if w <= 0.0031308 else 1.055 * w ** (1 / 2.4) - 0.055)))) for w in out]


def cut(shape: Sequence[Point], nx: float, ny: float, limit: float) -> list[Point]:
    """The part of a convex shape on the near side of a straight line."""
    kept: list[Point] = []
    for a, b in zip(shape, [*shape[1:], *shape[:1]], strict=True):
        da, db = nx * a[0] + ny * a[1] - limit, nx * b[0] + ny * b[1] - limit
        if da <= 0:
            kept.append(a)
        if (da < 0 < db) or (db < 0 < da):
            s = da / (da - db)
            kept.append((a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s))
    return kept


def bluest(cols: Sequence[Sequence[int]]) -> list[Sequence[int]]:
    """The colours with the clearest blues first, then the rest by how far their hue sits from blue."""

    def away(col: Sequence[int]) -> float:
        hue, sat, _ = colorsys.rgb_to_hsv(*(v / 255 for v in col))
        off = abs((hue - 0.6 + 0.5) % 1 - 0.5)
        return off + 0.25 * (1 - sat)

    return sorted(cols, key=away)


def uneven(rng: random.Random, count: int, spread: float) -> list[float]:
    """Shares of 1 for `count` neighbours, where a broad one is about `spread` times a slim one. Broad and slim take turns."""
    broad = rng.randint(0, 1)
    raw = [rng.uniform(0.75, 1.15) * (spread if i % 2 == broad else 1) * (1.35 if i % 4 == broad else 1) for i in range(count)]
    return [v / sum(raw) for v in raw]


def shifted(points: Sequence[Point], dx: float, dy: float) -> list[Point]:
    return [(x + dx, y + dy) for x, y in points]


class Canvas:
    """Collects gradients, filters and shapes. `uid` makes the ids unique per SVG."""

    def __init__(self, name: str, kind: str, cols: Sequence[Sequence[int]], w: int, h: int, uid: str) -> None:
        self.rng = random.Random(hashlib.sha256((kind + name).encode()).digest())
        self.cols, self.w, self.h, self.uid = cols, w, h, uid
        self.defs: list[str] = []
        self.body: list[str] = []
        self._ids = 0
        self._blurs: dict[float, str] = {}

    def _id(self) -> str:
        self._ids += 1
        return f"a{self._ids}-{self.uid}"

    def shuffled(self) -> list[Sequence[int]]:
        out = distinct(self.cols)
        self.rng.shuffle(out)
        return out

    @staticmethod
    def _stops(stops: Sequence[Stop]) -> str:
        return "".join(f'<stop offset="{at:g}" stop-color="{hexc(c)}"' + (f' stop-opacity="{o:g}"' if o < 1 else "") + "/>" for at, c, o in stops)

    def linear(self, a: Point, b: Point, *stops: Stop) -> str:
        """A gradient between two points of the drawing. Returns the paint."""
        ref = self._id()
        self.defs.append(
            f'<linearGradient id="{ref}" gradientUnits="userSpaceOnUse" x1="{n(a[0])}" y1="{n(a[1])}" x2="{n(b[0])}" y2="{n(b[1])}">{self._stops(stops)}</linearGradient>'
        )
        return f"url(#{ref})"

    def radial(self, at: Point, r: float, *stops: Stop) -> str:
        ref = self._id()
        self.defs.append(f'<radialGradient id="{ref}" gradientUnits="userSpaceOnUse" cx="{n(at[0])}" cy="{n(at[1])}" r="{n(r)}">{self._stops(stops)}</radialGradient>')
        return f"url(#{ref})"

    def blur(self, amount: float) -> str:
        if amount not in self._blurs:
            ref = self._blurs[amount] = self._id()
            self.defs.append(f'<filter id="{ref}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="{amount:g}"/></filter>')
        return f'filter="url(#{self._blurs[amount]})"'

    def fill(self, paint: str) -> None:
        self.body.append(f'<rect width="{self.w}" height="{self.h}" fill="{paint}"/>')

    def path(self, d: str, paint: str, extra: str = "") -> None:
        self.body.append(f'<path d="{d}" fill="{paint}"{" " + extra if extra else ""}/>')

    def line(self, d: str, paint: str, width: float, extra: str = "") -> None:
        self.body.append(f'<path d="{d}" fill="none" stroke="{paint}" stroke-width="{width:g}"{" " + extra if extra else ""}/>')

    def sheet(self, d: str, paint: str, light: Sequence[int], *, shadow: float = 0.45, cast: Point = (-6, -4), glow: float = 0.5, reach: float = 46, rim: float = 0.8) -> None:
        """A shape with depth. `cast` moves its shadow, `reach` is how far the edge light runs in."""
        ref, clip = self._id(), self._id()
        self.defs.append(f'<path id="{ref}" d="{d}"/><clipPath id="{clip}"><use href="#{ref}"/></clipPath>')
        use = f'<use href="#{ref}"'
        if shadow:
            self.body.append(f'{use} transform="translate({n(cast[0])},{n(cast[1])})" fill="#000" fill-opacity="{shadow:g}" {self.blur(9)}/>')
        self.body.append(f'{use} fill="{paint}"/>')
        if glow:
            self.body.append(f'<g clip-path="url(#{clip})">{use} fill="none" stroke="{hexc(light)}" stroke-width="{reach:g}" stroke-opacity="{glow:g}" {self.blur(14)}/></g>')
        if rim:
            self.body.append(f'{use} fill="none" stroke="{hexc(lighter(light, 0.45))}" stroke-width="1.4" stroke-opacity="{rim:g}"/>')

    def blend(self, a: Sequence[Point], b: Sequence[Point], tones: Sequence[Sequence[int]], *, steps: int = 24, soft: float = 2.5, extra: str = "") -> None:
        """A surface between two lines, shaded from one to the other through `tones`. The lines have equally many points."""
        clip = self._id()
        back = smooth(b[::-1], move=False)
        self.defs.append(f'<clipPath id="{clip}"><path d="{smooth(a)} {back} Z"/></clipPath>')
        self.body.append(f'<g clip-path="url(#{clip})"{" " + extra if extra else ""}><g {self.blur(soft)}>')
        for i in range(steps):
            u = -0.08 + 1.08 * i / steps
            line = [(p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * u) for p, q in zip(a, b, strict=True)]
            far = [(q[0] + (q[0] - p[0]) * 0.1, q[1] + (q[1] - p[1]) * 0.1) for p, q in zip(a, b, strict=True)]
            self.body.append(f'<path d="{smooth(line)} {smooth(far[::-1], move=False)} Z" fill="{hexc(along(tones, i / (steps - 1)))}"/>')
        self.body.append("</g></g>")

    def fall(self, top: Sequence[Point], depth: float, tones: Sequence[Sequence[int]], *, steps: int = 16, flatten: float = 0.5, soft: float = 5, shadow: float = 0.3) -> None:
        """A sheet hanging from a crest. It shades downward through `tones` while the crest's shape fades out."""
        d = self.below(top, self.h + 80)
        clip = self._id()
        self.defs.append(f'<clipPath id="{clip}"><path d="{d}"/></clipPath>')
        if shadow:
            self.path(d, "#000", f'fill-opacity="{shadow:g}" transform="translate(0,-9)" {self.blur(14)}')
        level = sum(y for _, y in top) / len(top)
        self.body.append(f'<g clip-path="url(#{clip})"><path d="{d}" fill="{hexc(tones[0])}"/><g {self.blur(soft)}>')
        for i in range(1, steps):
            u = i / (steps - 1)
            line = [(x, y + (level - y) * flatten * u + depth * u) for x, y in top]
            self.body.append(f'<path d="{self.below(line, self.h + 120)}" fill="{hexc(along(tones, u))}"/>')
        self.body.append("</g></g>")

    def swell(self, base: float, amp: float, w: float | None = None, steps: int = 7, tilt: float = 0) -> list[Point]:
        """A slow wave across the drawing, a little past both sides."""
        w = self.w if w is None else w
        f1, f2 = self.rng.uniform(0.6, 1.2), self.rng.uniform(1.5, 2.2)
        p1, p2 = self.rng.uniform(0, math.tau), self.rng.uniform(0, math.tau)
        out = []
        for i in range(-1, steps + 2):
            t = i / steps
            y = base + amp * math.sin(math.tau * f1 * t + p1) + amp * 0.3 * math.sin(math.tau * f2 * t + p2) + tilt * (t - 0.5)
            out.append((w * t, y))
        return out

    def below(self, top: Sequence[Point], bottom: float) -> str:
        """The area under a line."""
        return f"{smooth(top)} L{n(top[-1][0])},{n(bottom)} L{n(top[0][0])},{n(bottom)} Z"


# --- Types ------------------------------------------------------------------------


def _ribbons(c: Canvas) -> None:
    """Wide clear bands looping over each other. Colour gathers at their edges and the middle stays pale."""
    pal = c.shuffled()
    pale = lighter(max(pal, key=lum), 0.72)
    c.fill(c.linear((0, 0), (c.w, c.h), (0, lighter(pal[0], 0.7), 1), (0.5, pale, 1), (1, lighter(pal[-1], 0.6), 1)))
    size = c.h * c.rng.uniform(0.34, 0.4)
    r = c.h * c.rng.uniform(0.62, 0.74)
    x, y = c.w * c.rng.uniform(0.3, 0.45), c.h * c.rng.uniform(0.9, 1.05)
    lines = [
        f"M{n(x - r * 1.75)},{-size:.0f} C{n(x - r * 1.7)},{n(c.h * 0.5)} {n(x - r * 1.2)},{n(c.h * 0.9)} {n(x - r * 0.9)},{n(c.h + size)}",
        f"M{n(x - r)},{n(c.h + size)} V{n(y)} A{n(r)},{n(r)} 0 0 1 {n(x + r)},{n(y)} V{n(c.h + size)}",
        f"M{n(x + r * 0.35)},{-size:.0f} C{n(x + r * 0.6)},{n(c.h * 0.45)} {n(x + r * 1.5)},{n(c.h * 0.72)} {n(c.w + size)},{n(c.h * 0.6)}",
        f"M{n(x + r * 2)},{n(c.h + size)} C{n(x + r * 1.7)},{n(c.h * 0.6)} {n(x + r * 2.3)},{n(c.h * 0.2)} {n(x + r * 2.1)},{-size:.0f}",
    ]
    for i, d in enumerate(lines):
        tone, second = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        edge = c.linear((0, 0), (c.w, c.h), (0, darker(tone, 0.12), 1), (0.5, second, 1), (1, darker(tone, 0.12), 1))
        inner = c.linear((0, c.h), (c.w, 0), (0, lighter(second, 0.62), 1), (0.5, lighter(tone, 0.8), 1), (1, lighter(second, 0.66), 1))
        c.line(d, hexc(darker(tone, 0.3)), size, f'stroke-opacity="0.3" transform="translate(3,7)" {c.blur(9)}')
        c.body.append('<g opacity="0.84">')
        c.line(d, edge, size)
        c.line(d, inner, size - 3, 'stroke-opacity="0.45"')
        c.line(d, inner, size * 0.9, f'stroke-opacity="0.75" {c.blur(5)}')
        c.line(d, inner, size * 0.62, c.blur(12))
        c.body.append("</g>")


def _arcs(c: Canvas) -> None:
    """A fan of blades around one corner, some broad and some slim. Each ends in a rounded scoop that catches the light."""
    pal = c.shuffled()
    deep = darker(min(pal, key=lum), 0.86)
    left = c.rng.random() < 0.5
    eye = (c.w * (0.06 if left else 0.94), c.h * c.rng.uniform(0.86, 0.98))
    reach = math.hypot(c.w, c.h)
    c.fill(hexc(deep))
    phase = c.rng.uniform(0, math.tau)

    def at(r: float, a: float) -> str:
        return f"{n(eye[0] + r * math.cos(a))},{n(eye[1] + r * math.sin(a))}"

    rings = (1.12, 0.84, 0.62, 0.45, 0.32, 0.22, 0.14)
    a, sweep = math.radians(-104 if left else -196), math.radians(120)
    widths = uneven(c.rng, 14, 3.4)
    for s, share in enumerate(widths):
        turn = sweep * share
        b = a + turn * 0.93
        mid = (a + b) / 2
        for j, ring in enumerate(rings):
            r = reach * ring * (1 + 0.11 * math.sin(s * 0.8 + j * 1.3 + phase))
            root, cap = r * 0.52, r * min(turn, 0.3) * 0.55
            d = f"M{at(root, a)} L{at(r - cap, a)} C{at(r + cap * 0.35, a)} {at(r + cap * 0.35, b)} {at(r - cap, b)} L{at(root, b)} Z"
            tone, second = pal[(s + j // 2) % len(pal)], pal[(s + j // 2 + 1) % len(pal)]
            spine, edge = (eye[0] + r * math.cos(mid), eye[1] + r * math.sin(mid)), (eye[0] + root * math.cos(mid), eye[1] + root * math.sin(mid))
            paint = c.linear(spine, edge, (0, lighter(tone, 0.5), 1), (0.16, tone, 1), (0.5, mix(tone, darker(second, 0.4), 0.45), 1), (0.95, darker(second, 0.82), 1))
            c.path(d, paint, f'stroke="{hexc(deep)}" stroke-width="{1 + 1.6 * ring:.1f}"')
        a += turn
    c.fill(c.radial(eye, reach * 0.4, (0, BLACK, 0.5), (1, BLACK, 0)))


def _wave(c: Canvas) -> None:
    """One long piece of silk twisting across the dark. Its folds run with it and close up where it turns."""
    pal = sorted(c.shuffled(), key=lum)
    deep = darker(pal[0], 0.72)
    c.fill(c.linear((0, 0), (c.w, c.h), (0, darker(pal[-1], 0.72), 1), (0.5, deep, 1), (1, darker(pal[len(pal) // 2], 0.62), 1)))
    flip = c.rng.choice((-1, 1))
    for layer in range(2):
        phase, mid = c.rng.uniform(-0.35, 0.35) + layer * 1.7, c.h * (0.4 + 0.2 * layer)
        a, b = [], []
        for s in range(-1, 9):
            u = s / 7
            x = c.w * u
            sway = c.h * 0.3 * math.sin(math.tau * 0.62 * u + phase) * flip
            wide = c.h * (0.36 - 0.1 * layer) * math.cos(math.pi * 1.15 * u + phase * 0.8)
            a.append((x - wide * 0.45, mid + sway - wide))
            b.append((x + wide * 0.45, mid + sway + wide))
        folds = []
        for k in range(11):
            tone = along([*pal, pal[0]], k / 10)
            folds.append(lighter(tone, 0.42) if k % 2 else darker(tone, 0.5))
        c.path(f"{smooth(shifted(a, 0, 14))} {smooth(shifted(b, 0, 14)[::-1], move=False)} Z", "#000", f'fill-opacity="0.45" {c.blur(14)}')
        c.blend(a, b, folds, steps=44, soft=1.6)
        for edge in (a, b):
            c.line(smooth(edge), hexc(lighter(pal[-1], 0.55)), 1.2, 'stroke-opacity="0.8"')


def _hills(c: Canvas) -> None:
    """Rolling land in low light. Far ridges fade into haze, vivid folds overlap below them, and a ploughed slope catches the light in front."""
    tones = ramp(c.cols, 6)
    pal = c.shuffled()
    sky = lighter(tones[1], 0.3)
    c.fill(c.linear((0, 0), (0, c.h * 0.6), (0, mix(tones[3], tones[2], 0.5), 1), (1, lighter(tones[0], 0.4), 1)))
    side = c.rng.choice((1, -1))
    c.body.append(f'<g transform="translate({n(c.w / 2)},0) scale({side},1) translate({n(-c.w / 2)},0)">')
    for i in range(2):
        haze = mix(pal[-1 - i % len(pal)], sky, 0.62 - 0.27 * i)
        c.path(c.below(c.swell(c.h * (0.2 + 0.1 * i), c.h * 0.07, tilt=c.h * c.rng.uniform(-0.12, 0.12)), c.h), c.linear((0, c.h * 0.1), (0, c.h * 0.5), (0, haze, 1), (1, lighter(haze, 0.35), 1)))
    for _ in range(2):
        x, pane = c.rng.uniform(-0.1, 0.6) * c.w, c.w * c.rng.uniform(0.08, 0.17)
        c.path(f"M{n(x + 190)},0 L{n(x + 190 + pane)},0 L{n(x + pane)},{c.h} L{n(x)},{c.h} Z", c.linear((x + 190, 0), (x, c.h), (0, WHITE, 0.3), (0.7, WHITE, 0)))
    peaks = (c.rng.uniform(0.6, 0.9), c.rng.uniform(0.02, 0.25), c.rng.uniform(0.75, 1.05))
    for i, peak in enumerate(peaks):
        tone, after = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        base, rise, wide = c.h * (0.42, 0.58, 0.74)[i], c.h * (0.24, 0.36, 0.28)[i], (0.07, 0.09, 0.06)[i]
        top = [(c.w * s / 8, base + rise * (0.4 - math.exp(-((s / 8 - peak) ** 2) / wide))) for s in range(-1, 10)]
        c.fall(top, c.h * 0.34, [lighter(tone, 0.3), tone, mix(rich(tone), after, 0.4), darker(rich(after), 0.25)], flatten=0.3, shadow=0.24)
    tone, under = pal[3 % len(pal)], pal[4 % len(pal)]
    light, body, dark = lighter(tone, 0.25), mix(tone, rich(under), 0.45), darker(rich(under), 0.4)
    slope = [(-60, c.h * 0.7), (c.w * 0.14, c.h * 0.7), (c.w * 0.38, c.h * 0.78), (c.w * 0.62, c.h * 0.89), (c.w * 0.84, c.h * 0.96), (c.w + 60, c.h * 0.98)]
    c.fall(slope, c.h * 0.3, [body, mix(body, dark, 0.4), dark], flatten=0.3, shadow=0.35)
    clip = c._id()
    c.defs.append(f'<clipPath id="{clip}"><path d="{c.below(slope, c.h + 60)}"/></clipPath>')
    c.body.append(f'<g clip-path="url(#{clip})">')
    for k in range(11):
        u = k / 10
        x, y, wide, tall = c.w * (-0.04 + 0.78 * u), c.h * (0.7 + 0.25 * u), c.w * (0.16 - 0.05 * u), c.h * 0.6
        d = f"M{n(x - wide * 0.2)},{n(y + tall)} C{n(x - wide * 0.9)},{n(y + tall * 0.55)} {n(x - wide * 0.75)},{n(y + tall * 0.05)} {n(x)},{n(y)} C{n(x + wide * 0.6)},{n(y - tall * 0.03)} {n(x + wide * 0.95)},{n(y + tall * 0.3)} {n(x + wide * 0.9)},{n(y + tall)} Z"
        c.path(d, c.linear((x - wide * 0.62, y + tall * 0.2), (x + wide * 0.25, y + tall * 0.42), (0, light, 1), (0.25, mix(light, body, 0.45), 0.9), (0.65, mix(body, dark, 0.5), 0.7), (1, body, 0)), c.blur(1.1))
    c.body.append("</g></g>")


def _petals(c: Canvas) -> None:
    """Great petals folding over each other past the frame, crossed by slanted panes of light."""
    pal = c.shuffled()
    back = pal[-1]
    c.fill(c.linear((0, 0), (c.w, c.h), (0, lighter(back, 0.2), 1), (1, darker(back, 0.6), 1)))
    span = math.hypot(c.w, c.h)
    root = (c.w * c.rng.uniform(0.55, 0.75), c.h * 1.3)
    turn = c.rng.uniform(-6, 6)
    for k, lean in enumerate((-66, 58, -40, 34, -13, 12)):
        tone, second = pal[k % len(pal)], pal[(k + 1) % len(pal)]
        angle = math.radians(-90 + lean + turn + c.rng.uniform(-5, 5))
        long = span * c.rng.uniform(1.02, 1.2) * (1 - 0.09 * k)
        wide = span * c.rng.uniform(0.27, 0.36)
        ux, uy = math.cos(angle), math.sin(angle)

        def at(u: float, v: float) -> str:
            return f"{n(root[0] + ux * long * u - uy * wide * v)},{n(root[1] + uy * long * u + ux * wide * v)}"

        d = f"M{at(0, 0)} C{at(0.2, 0.75)} {at(0.72, 1.1)} {at(1, 0.25)} C{at(1.06, 0.06)} {at(1.02, -0.2)} {at(0.9, -0.42)} C{at(0.7, -0.8)} {at(0.25, -0.62)} {at(0, 0)} Z"
        tip = (root[0] + ux * long, root[1] + uy * long)
        paint = c.linear(root, tip, (0.22, darker(second, 0.72), 1), (0.5, mix(tone, second, 0.35), 1), (0.78, tone, 1), (1, lighter(tone, 0.4), 1))
        c.sheet(d, paint, lighter(tone, 0.35), shadow=0.55, cast=(-4, 6), glow=0.6, reach=44, rim=0.7)
    fall = c.h * 0.42
    x = -c.w * 0.25
    while x < c.w:
        pane = c.w * c.rng.uniform(0.12, 0.2)
        paint = c.linear((x, 0), (x + pane, 0), (0, WHITE, 0.22), (1, WHITE, 0.03))
        c.path(f"M{n(x + fall)},0 L{n(x + pane + fall)},0 L{n(x + pane)},{c.h} L{n(x)},{c.h} Z", paint)
        x += pane + c.w * c.rng.uniform(0.02, 0.12)


def _horizon(c: Canvas) -> None:
    """A sky turning toward a low sun, haze on the horizon and its light on the water."""
    tones = ramp(c.cols, 5)
    line = c.h * c.rng.uniform(0.6, 0.68)
    sun = (c.w * c.rng.uniform(0.32, 0.68), line - c.h * 0.05)
    c.fill(c.linear((0, 0), (0, line), (0, darker(tones[4], 0.35), 1), (0.35, tones[3], 1), (0.7, tones[2], 1), (1, lighter(tones[0], 0.15), 1)))
    c.fill(c.radial(sun, c.h * 0.95, (0, lighter(tones[0], 0.65), 0.95), (0.18, lighter(tones[0], 0.2), 0.6), (0.55, tones[1], 0.22), (1, tones[1], 0)))
    c.body.append(f'<circle cx="{n(sun[0])}" cy="{n(sun[1])}" r="{n(c.h * 0.085)}" fill="{hexc(lighter(tones[0], 0.85))}" {c.blur(3)}/>')
    for k in range(5):
        y = line - c.h * (0.05 + 0.095 * k)
        streak = c.linear((0, 0), (c.w, 0), (0, tones[k % 5], 0), (c.rng.uniform(0.3, 0.7), lighter(tones[k % 5], 0.3), 0.34), (1, tones[k % 5], 0))
        c.path(c.below(c.swell(y, 7), y + 16 + 5 * k), streak, c.blur(6))
    water = c.linear((0, line), (0, c.h), (0, mix(tones[1], tones[3], 0.4), 1), (0.4, darker(tones[3], 0.3), 1), (1, darker(tones[4], 0.65), 1))
    c.path(f"M0,{n(line)} H{c.w} V{c.h} H0 Z", water)
    for k in range(9):
        y = line + 4 + (c.h - line) * (k / 9) ** 1.25
        half = c.h * (0.1 + 0.035 * k) * c.rng.uniform(0.7, 1.3)
        c.path(
            f"M{n(sun[0] - half)},{n(y)} Q{n(sun[0])},{n(y - 3 - k * 0.5)} {n(sun[0] + half)},{n(y)} Q{n(sun[0])},{n(y + 3 + k * 0.6)} {n(sun[0] - half)},{n(y)} Z",
            hexc(lighter(tones[0], 0.5)),
            f'fill-opacity="{0.75 - k * 0.07:.2f}"',
        )
    c.line(f"M0,{n(line)} H{c.w}", hexc(lighter(tones[0], 0.6)), 1.2, 'stroke-opacity="0.6"')


def _rays(c: Canvas) -> None:
    """Beams fanning from one high point through the dark, ruled with fine lines."""
    pal = c.shuffled()
    deep = min(pal, key=lum)
    eye = (c.w * c.rng.uniform(0.4, 0.6), -c.h * 0.06)
    reach = math.hypot(c.w, c.h) * 1.1
    c.fill(c.radial(eye, reach, (0, darker(deep, 0.35), 1), (1, darker(deep, 0.85), 1)))

    def wedge(a: float, b: float) -> str:
        return "M{},{} L{},{} L{},{} Z".format(*(n(v) for v in (*eye, eye[0] + reach * math.cos(a), eye[1] + reach * math.sin(a), eye[0] + reach * math.cos(b), eye[1] + reach * math.sin(b))))

    a, k = math.radians(4), 0
    while a < math.radians(176):
        wide = math.radians(c.rng.uniform(5, 17))
        tone = pal[k % len(pal)]
        strong = 0.95 if k % 2 == 0 else 0.4
        beam = c.radial(eye, reach * c.rng.uniform(0.6, 0.95), (0, lighter(tone, 0.6), strong), (0.3, tone, strong * 0.85), (1, darker(tone, 0.6), 0.05))
        c.path(wedge(a, a + wide), beam)
        c.path(wedge(a + wide * 0.82, a + wide), hexc(darker(tone, 0.8)), 'fill-opacity="0.35"')
        for j in range(1, 5):
            s = a + wide * j / 5.5
            c.line(wedge(s, s).split(" L")[0] + f" L{n(eye[0] + reach * math.cos(s))},{n(eye[1] + reach * math.sin(s))}", hexc(lighter(tone, 0.5)), 0.8, 'stroke-opacity="0.22"')
        a += wide
        k += 1
    top = max(pal, key=lum)
    c.fill(c.radial(eye, c.h * 0.6, (0, lighter(top, 0.8), 0.9), (0.4, lighter(top, 0.2), 0.3), (1, top, 0)))
    c.fill(c.linear((0, c.h * 0.6), (0, c.h), (0, BLACK, 0), (1, darker(deep, 0.95), 0.6)))


def _glass(c: Canvas) -> None:
    """Reeded glass. Every rib bends the round colours behind it and carries its own highlight."""
    pal = c.shuffled()
    back = min(pal, key=lum)
    ref, reeds = c._id(), c._id()
    scene, c.body = c.body, []
    c.body.append(f'<rect x="{-c.w}" width="{3 * c.w}" height="{c.h}" fill="{c.linear((0, 0), (0, c.h), (0, darker(back, 0.45), 1), (1, mix(back, pal[-1], 0.4), 1))}"/>')
    for i in range(4):
        tone, second = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        r = c.h * (0.66 - 0.09 * i) * c.rng.uniform(0.9, 1.1)
        x, y = c.w * (0.14 + 0.26 * i + c.rng.uniform(-0.05, 0.05)), c.h * c.rng.uniform(0.22, 0.86)
        paint = c.linear((x - r * 0.7, y - r), (x + r * 0.5, y + r), (0, lighter(tone, 0.45), 1), (0.45, tone, 1), (1, darker(second, 0.5), 1))
        c.body.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{paint}"/>')
    c.defs.append(f'<g id="{ref}">{"".join(c.body)}</g>')
    c.body = scene
    count = max(6, round(c.w / 30))
    rib = c.w / count
    for i in range(count):
        x = i * rib
        clip = c._id()
        c.defs.append(f'<clipPath id="{clip}"><rect x="{x:.2f}" width="{rib + 0.4:.2f}" height="{c.h}"/></clipPath>')
        pull = 3.4
        c.body.append(f'<g clip-path="url(#{clip})"><use href="#{ref}" transform="translate({(x + rib / 2) * (1 - pull):.2f},0) scale({pull},1)"/></g>')
    shade = c._id()
    c.defs.append(
        f'<linearGradient id="{shade}">{c._stops([(0, BLACK, 0.34), (0.16, BLACK, 0.05), (0.32, WHITE, 0.3), (0.46, WHITE, 0.04), (0.8, BLACK, 0.04), (0.97, BLACK, 0.26), (1, WHITE, 0.4)])}</linearGradient>'
        f'<pattern id="{reeds}" width="{rib:.3f}" height="{c.h}" patternUnits="userSpaceOnUse"><rect width="{rib:.3f}" height="{c.h}" fill="url(#{shade})"/></pattern>'
    )
    c.fill(f"url(#{reeds})")


def _tiles(c: Canvas) -> None:
    """Panels cut by straight lines, each lit from one of its edges like neon and glowing through to the far side."""
    pal = c.shuffled()
    c.fill(hexc(darker(min(pal, key=lum), 0.86)))
    boxes, out = [(0.0, 0.0, float(c.w), float(c.h))], []
    while boxes:
        x, y, w, h = boxes.pop()
        if w * h > c.w * c.h * 0.05 and max(w, h) > c.h * 0.3 and (w * h > c.w * c.h * 0.16 or c.rng.random() < 0.72):
            cut = c.rng.uniform(0.3, 0.7)
            boxes += [(x, y, w * cut, h), (x + w * cut, y, w * (1 - cut), h)] if w > h else [(x, y, w, h * cut), (x, y + h * cut, w, h * (1 - cut))]
        else:
            out.append((x + 3, y + 3, w - 6, h - 6))
    for k, (x, y, w, h) in enumerate(out):
        tone, second = pal[k % len(pal)], pal[(k + 1) % len(pal)]
        side = c.rng.randint(0, 3)
        a, b = [((x, y), (x + w, y + h * 0.3)), ((x + w, y), (x, y + h * 0.3)), ((x, y), (x + w * 0.2, y + h)), ((x, y + h), (x + w * 0.2, y))][side]
        strong = c.rng.uniform(0.85, 1)
        rect = f"M{n(x)},{n(y)} h{n(w)} v{n(h)} h{n(-w)} Z"
        c.path(rect, c.linear(a, b, (0, lighter(tone, 0.25), 1), (0.35, tone, strong), (1, mix(darker(tone, 0.5), darker(second, 0.35), 0.5), 0.92)))
        edge = [f"M{n(x)},{n(y)} v{n(h)}", f"M{n(x + w)},{n(y)} v{n(h)}", f"M{n(x)},{n(y)} h{n(w)}", f"M{n(x)},{n(y + h)} h{n(w)}"][side]
        c.line(edge, hexc(tone), 9, f'stroke-opacity="{strong * 0.8:.2f}" {c.blur(5)}')
        c.line(edge, hexc(lighter(tone, 0.6)), 2)
        c.line(rect, hexc(lighter(tone, 0.2)), 0.8, 'stroke-opacity="0.35"')


def _blades(c: Canvas) -> None:
    """Curved blades, some broad and some slim. A white-hot edge falls away into the colour, then into the next one."""
    pal = c.shuffled()
    c.fill(hexc(darker(min(pal, key=lum), 0.85)))
    flip = c.rng.choice((-1, 1))
    c.body.append(f'<g transform="translate({n(c.w / 2)},0) scale({flip},1) translate({n(-c.w / 2)},0)">')
    tip = (-c.w * 0.08, c.h * c.rng.uniform(0.98, 1.12))
    across, down = c.w * 0.86, c.h * 1.1
    done = 0.0
    for i, share in enumerate(uneven(c.rng, 8, 2.5)):
        tone, second = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        run = (done + share * 0.3) * (across + down)
        end = (c.w * 0.24 + run, -c.h * 0.14) if run < across else (c.w * 1.1, -c.h * 0.14 + run - across)
        done += share
        dx, dy = end[0] - tip[0], end[1] - tip[1]
        long = math.hypot(dx, dy)
        nx, ny = dy / long, -dx / long
        bow, thick = long * c.rng.uniform(0.2, 0.26) * (1 - 0.085 * i), c.h * (0.15 + 1.75 * share)

        def at(u: float, out: float) -> Point:
            return tip[0] + dx * u + nx * out, tip[1] + dy * u + ny * out

        a1, a2, b1, b2 = at(0.3, bow * 1.3), at(0.75, bow * 1.2), at(0.78, bow * 1.2 - thick), at(0.34, bow * 1.3 - thick)
        d = f"M{n(tip[0])},{n(tip[1])} C" + " ".join(f"{n(x)},{n(y)}" for x, y in (a1, a2, end)) + " C" + " ".join(f"{n(x)},{n(y)}" for x, y in (b1, b2, tip)) + " Z"
        hot, cold = at(0.52, bow), at(0.52, bow - thick * 0.85)
        paint = c.linear(hot, cold, (0, lighter(tone, 0.4), 1), (0.2, tone, 1), (0.62, mix(tone, darker(second, 0.3), 0.45), 1), (1, darker(second, 0.72), 1))
        c.sheet(d, paint, tone, shadow=0.7, cast=(6, 9), glow=0.5, reach=20, rim=0.95)
    c.body.append("</g>")


def _streams(c: Canvas) -> None:
    """Broad and fine streams rushing to one point, mirrored above and below."""
    pal = c.shuffled()
    deep = min(pal, key=lum)
    dark = darker(deep, 0.7)
    pinch = c.w * c.rng.uniform(0.62, 0.74)
    mid = c.h / 2
    c.fill(c.radial((pinch, mid), c.w * 0.7, (0, mix(pal[0], dark, 0.35), 1), (0.6, darker(deep, 0.5), 1), (1, dark, 1)))
    half: list[str] = []
    outer, c.body = c.body, half

    def strand(u: float) -> list[Point]:
        far = c.h * (0.02 + 0.98 * u**1.2)
        return [
            (-20, mid - far),
            (pinch * 0.4, mid - far * 0.72),
            (pinch * 0.75, mid - far * 0.3),
            (pinch, mid - far * 0.13 - 1),
            (pinch + (c.w - pinch) * 0.45, mid - far * 0.3),
            (c.w + 20, mid - far * 0.85),
        ]

    shares = uneven(c.rng, 9, 5)
    ends = [sum(shares[: k + 1]) for k in range(len(shares))]
    for i in reversed(range(len(shares))):
        tone, second = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        a, b = strand(ends[i] - 0.006), strand(ends[i] - shares[i] + 0.006)
        heart = strand(ends[i] - shares[i] * 0.42)
        d = f"{smooth(a)} {smooth(b[::-1], move=False)} Z"
        shine = c.rng.uniform(0.15, 0.4)
        paint = c.linear(
            (0, 0), (c.w, 0), (0, darker(tone, 0.2), 1), (shine, lighter(tone, 0.25), 1), (shine + 0.16, tone, 1), (0.64, mix(tone, darker(second, 0.35), 0.5), 1), (0.84, lighter(tone, 0.2), 1), (1, tone, 1)
        )
        c.path(d, paint)
        c.line(smooth(b), hexc(darker(tone, 0.75)), 5, f'stroke-opacity="0.6" {c.blur(3)}')
        if shares[i] > 0.09:
            c.line(smooth(heart), hexc(lighter(tone, 0.6)), 60 * shares[i], f'stroke-opacity="0.5" {c.blur(5)}')
        c.line(smooth(a), hexc(lighter(tone, 0.75)), 1.5, 'stroke-opacity="0.85"')
    c.body = outer
    c.body.append(f'<g>{"".join(half)}</g><g transform="translate(0,{c.h}) scale(1,-1)" opacity="0.92">{"".join(half)}</g>')
    glow = max(pal, key=lum)
    c.fill(c.radial((pinch, mid), c.h * 0.34, (0, lighter(glow, 0.6), 0.75), (1, glow, 0)))


def _liquid(c: Canvas) -> None:
    """Molten glass flowing past the frame. Hues slide across broad curves and a bright bead rides one edge."""
    pal = c.shuffled()
    deep = darker(min(pal, key=lum), 0.85)
    c.fill(c.linear((0, 0), (0, c.h), (0, deep, 1), (1, mix(pal[0], deep, 0.2), 1)))
    side, turn = c.rng.choice((1, -1)), c.rng.uniform(-14, 14)
    c.body.append(f'<g transform="translate({n(c.w / 2)},{n(c.h / 2)}) scale({side},1) rotate({n(turn)}) translate({n(-c.w / 2)},{n(-c.h / 2)})">')
    hue = [pal[k % len(pal)] for k in range(5)]

    def flow(*points: tuple[float, float]) -> list[Point]:
        return [(c.w * (x + c.rng.uniform(-0.015, 0.015)), c.h * (y + c.rng.uniform(-0.03, 0.03))) for x, y in points]

    back = flow((-0.3, -0.5), (0.05, 0.2), (0.3, 0.75), (0.62, 1.0), (0.95, 0.85), (1.3, 0.3)), flow((0.3, -0.6), (0.42, -0.05), (0.52, 0.3), (0.68, 0.48), (0.88, 0.32), (1.1, -0.5))
    bulb = flow((0.5, 1.5), (0.56, 0.95), (0.72, 0.5), (0.8, 0.2), (0.9, -0.1), (1.0, -0.5)), flow((1.0, 1.5), (0.9, 1.05), (0.95, 0.72), (1.1, 0.45), (1.25, 0.2), (1.4, -0.3))
    tail = flow((-0.3, 0.1), (-0.02, 0.62), (0.2, 1.0), (0.46, 1.2), (0.7, 1.24), (0.9, 1.5)), flow((-0.3, -0.5), (0.04, 0.2), (0.28, 0.74), (0.52, 0.98), (0.72, 1.02), (1.0, 1.3))
    sheets = (
        (back, [hue[1], lighter(hue[1], 0.45), hue[2], darker(hue[3], 0.35), darker(hue[2], 0.88)]),
        (bulb, [darker(hue[3], 0.85), hue[3], lighter(hue[4], 0.3), hue[4], darker(hue[0], 0.6), lighter(hue[0], 0.2)]),
        (tail, [darker(hue[0], 0.8), hue[0], darker(hue[2], 0.7), lighter(hue[2], 0.35), darker(hue[4], 0.75), hue[4]]),
    )
    for (a, b), tones in sheets:
        c.path(f"{smooth(a)} {smooth(b[::-1], move=False)} Z", "#000", f'fill-opacity="0.65" {c.blur(16)}')
        c.blend(a, b, tones, steps=34, soft=3)
        c.line(smooth(b), hexc(lighter(tones[-1], 0.4)), 1.4, f'stroke-opacity="0.7" {c.blur(0.6)}')
    bead = tail[1]
    c.line(smooth(bead), hexc(darker(hue[1], 0.6)), 24, f'stroke-opacity="0.7" {c.blur(5)}')
    c.line(smooth(bead), hexc(mix(lighter(hue[1], 0.6), hue[0], 0.2)), 17)
    c.line(smooth(shifted(bead, -1, 2)), hexc(mix(hue[1], hue[0], 0.5)), 8, f'stroke-opacity="0.6" {c.blur(2.5)}')
    c.line(smooth(shifted(bead, 2, -4)), "#fff", 4, f'stroke-opacity="0.9" {c.blur(1)}')
    c.body.append("</g>")


def _pills(c: Canvas) -> None:
    """Frosted capsules standing in an even grid. Colour rises and sinks inside them like a level."""
    tones = ramp(c.cols, 6)
    c.fill(c.linear((0, 0), (0, c.h), (0, lighter(tones[0], 0.5), 1), (1, lighter(tones[2], 0.45), 1)))
    pitch = c.h * 0.23
    wide = pitch * 0.95
    count = math.ceil(c.w / pitch) + 1
    x0 = (c.w - count * pitch) / 2
    lead = c.rng.uniform(0, math.tau)
    for col in range(count):
        x = x0 + col * pitch + (pitch - wide) / 2
        slots = [(-0.1, 0.27)]
        split = c.rng.choice(("whole", "whole", "whole", "long", "short", "beads"))
        slots += {"whole": [(0.19, 0.8)], "long": [(0.19, 0.585), (0.605, 0.8)], "short": [(0.19, 0.43), (0.45, 0.8)], "beads": [(0.19, 0.385), (0.405, 0.6), (0.62, 0.8)]}[split]
        slots[0] = (-0.1, 0.17)
        slots.append((0.82, 1.2))
        for j, (top, foot) in enumerate(slots):
            y, tall = c.h * top, max(c.h * (foot - top), wide)
            r = wide / 2
            d = f"M{n(x)},{n(y + r)} a{n(r)},{n(r)} 0 0 1 {n(wide)},0 v{n(tall - wide)} a{n(r)},{n(r)} 0 0 1 {n(-wide)},0 Z"
            vivid = c.rng.random() < (0.72 if 0 < j < len(slots) - 1 else 0.4)
            level = 0.42 + 0.2 * math.sin(col * 1.1 + lead)
            if vivid:
                up, core, low = tones[1], c.rng.choice((tones[4], tones[5], tones[3])), tones[c.rng.choice((0, 2))]
                paint = c.linear((0, y), (0, y + tall), (0, lighter(up, 0.15), 1), (level - 0.22, up, 1), (level, rich(core), 1), (level + 0.12, rich(core), 1), (level + 0.32, mix(core, low, 0.8), 1), (1, lighter(low, 0.45), 1))
            else:
                soft = tones[c.rng.choice((1, 2, 3))]
                paint = c.linear((0, y), (0, y + tall), (0, lighter(soft, 0.5), 1), (0.6, soft, 1), (1, lighter(soft, 0.35), 1))
            clip = c._id()
            c.defs.append(f'<clipPath id="{clip}"><path d="{d}"/></clipPath>')
            c.path(d, hexc(darker(tones[4], 0.2)), f'fill-opacity="0.28" transform="translate(0,4)" {c.blur(4)}')
            c.path(d, paint)
            c.body.append(f'<g clip-path="url(#{clip})">')
            c.line(d, hexc(darker(tones[4], 0.1)), 9, f'stroke-opacity="0.4" {c.blur(4)}')
            c.line(d, "#fff", 5, f'stroke-opacity="0.75" transform="translate(0,-3)" {c.blur(2)}')
            c.path(d, c.linear((x, 0), (x + wide, 0), (0, BLACK, 0.06), (0.3, WHITE, 0.24), (0.62, WHITE, 0), (1, BLACK, 0.12)))
            c.body.append("</g>")


def _tubes(c: Canvas) -> None:
    """Soft inflated tubes packed side by side, turning back on themselves like a folded hose."""
    tones = ramp(c.cols, 5)
    pal = c.shuffled()
    c.fill(hexc(lighter(tones[0], 0.72)))
    pitch = c.h * 0.2
    size = pitch * 0.99
    lean = -0.2
    c.body.append(f'<g transform="translate({n(c.h * 0.1)},0) skewX({n(math.degrees(math.atan(lean)))})">')
    bands = [(-0.62, 0.06), (0.26, 0.745), (0.945, 1.62)]
    first = -c.h * 0.3
    count = math.ceil((c.w + c.h * 0.7) / pitch)
    for row, (up, down) in enumerate(bands):
        col = -c.rng.randint(0, 2)
        while col < count:
            run = c.rng.choice((1, 2, 3, 4, 4))
            x = first + (col + 0.5 * (row % 2)) * pitch
            low = c.rng.random() < 0.5
            y1, y2 = c.h * up, c.h * down
            r = pitch / 2
            d = f"M{n(x)},{n(y2 if low else y1)}"
            for k in range(run):
                rising = low == (k % 2 == 0)
                d += f" V{n(y1 if rising else y2)}"
                if k < run - 1:
                    d += f" a{n(r)},{n(r)} 0 0 {1 if rising else 0} {n(pitch)},0"
            tone, second = pal[(col + row) % len(pal)], pal[(col + row + 1) % len(pal)]
            a, b = (x - r, c.h * up), (x + run * pitch, c.h * down)
            body = c.linear(a, b, (0, lighter(tone, 0.22), 1), (0.35, tone, 1), (0.65, mix(tone, second, 0.7), 1), (1, lighter(second, 0.28), 1))
            cap = 'stroke-linecap="round" stroke-linejoin="round"'
            c.line(d, body, size, cap)
            c.line(d, hexc(darker(tone, 0.45)), size * 0.98, f'{cap} stroke-opacity="0.3"')
            c.line(d, body, size * 0.8, f'{cap} transform="translate(-3,-2)" {c.blur(7)}')
            c.line(d, hexc(lighter(mix(tone, second, 0.5), 0.55)), size * 0.3, f'{cap} stroke-opacity="0.75" transform="translate({n(-size * 0.17)},-4)" {c.blur(8)}')
            col += run
    c.body.append("</g>")


def _gradient(c: Canvas) -> None:
    """The palette alone, as one clean gradient from its lightest colour to its deepest."""
    cols = sorted(distinct(c.cols), key=lum, reverse=True)
    if len(cols) == 1:
        cols = [lighter(cols[0], 0.7), cols[0], darker(cols[0], 0.12)]
    side = c.rng.choice((0, 1))
    a, b = (c.w * (0.1 + 0.8 * side), 0), (c.w * (0.9 - 0.8 * side), c.h)
    steps = 6 * (len(cols) - 1)
    stops: list[Stop] = []
    for i in range(steps + 1):
        k = min(i // 6, len(cols) - 2)
        stops.append((round(i / steps, 3), oklab_mix(cols[k], cols[k + 1], i / 6 - k), 1))
    c.fill(c.linear(a, b, *stops))
    c.fill(c.radial(a, c.h * 1.1, (0, lighter(cols[0], 0.6), 0.55), (1, cols[0], 0)))


def _snow_kaleidoscope(c: Canvas) -> None:
    """A snowflake seen through a kaleidoscope. One sliver of ice facets and branches, mirrored twelve times."""
    pal = c.shuffled()
    deep = min(pal, key=lum)
    reach = math.hypot(c.w, c.h) / 2 + 8
    c.fill(hexc(darker(deep, 0.6)))
    third = math.pi / 6
    outer, c.body = c.body, []

    def pt(r: float, a: float) -> str:
        return f"{n(r * math.cos(a))},{n(r * math.sin(a))}"

    # Facets fill the sliver. Points on its two edges keep their angle, so the mirrored slivers meet.

    rings = [0.0]
    while rings[-1] < reach / math.cos(third):
        rings.append(rings[-1] + c.rng.uniform(0.11, 0.2) * c.h)
    cross = (0.0, 0.36, 0.7, 1.0)
    net = [[(max(0.0, r + (c.rng.uniform(-0.035, 0.035) * c.h if r else 0)), third * (u + (c.rng.uniform(-0.1, 0.1) if 0 < u < 1 else 0))) for u in cross] for r in rings]
    for i in range(len(net) - 1):
        for j in range(len(cross) - 1):
            p, q, r, s = net[i][j], net[i][j + 1], net[i + 1][j + 1], net[i + 1][j]
            for k, tri in enumerate(((p, r, s), (p, q, r)) if (i + j) % 2 else ((p, q, s), (q, r, s))):
                if len({pt(*v) for v in tri}) < 3:
                    continue
                tone = pal[(i + j + k) % len(pal)]
                shade = c.rng.choice((lighter(tone, 0.72), lighter(tone, 0.45), lighter(tone, 0.2), tone, tone, mix(tone, deep, 0.3)))
                c.path("M" + " L".join(pt(*v) for v in tri) + " Z", hexc(shade), 'stroke="#fff" stroke-opacity="0.3" stroke-width="0.7"')

    # Half of an arm lies along each edge of the sliver.

    lines: list[tuple[str, float]] = []

    def arm(angle: float, start: float, size: float, thick: float, twigs: int) -> None:
        inward = 1 if angle == 0 else -1
        lines.append((f"M{pt(start, angle)} L{pt(start + size, angle)}", thick))
        for k in range(twigs):
            r = start + size * (0.3 + 0.6 * k / max(twigs - 1, 1))
            twig = size * 0.34 * (1 - 0.55 * abs(k / max(twigs - 1, 1) - 0.35))
            x, y = r * math.cos(angle), r * math.sin(angle)
            lean = angle + inward * math.pi / 3
            lines.append((f"M{n(x)},{n(y)} l{pt(twig, lean)}", thick * 0.62))

    arm(0, 0, c.h * 0.46, 7, 4)
    arm(third, 0, c.h * 0.24, 4, 2)
    arm(third, c.h * 0.5, c.h * 0.42, 5, 3)
    arm(0, c.h * 0.62, c.h * 0.36, 5, 3)
    lines.append((f"M{pt(c.h * 0.115, 0)} L{pt(c.h * 0.115 * math.cos(third), third)}", 3))

    # A deep edge under the ice keeps it clear on a pale palette.

    under = hexc(darker(rich(deep), 0.35))
    for d, thick in lines:
        c.line(d, under, thick + 4.5, 'stroke-opacity="0.5" stroke-linecap="round"')
    for d, thick in lines:
        c.line(d, "#fff", round(thick, 1), 'stroke-linecap="round"')
    sliver, clip = c._id(), c._id()
    far = reach * 1.3
    c.defs.append(f'<clipPath id="{clip}"><path d="M0,0 L{pt(far, -0.004)} L{pt(far, third + 0.004)} Z"/></clipPath><g id="{sliver}" clip-path="url(#{clip})">{"".join(c.body)}</g>')
    c.body = outer
    c.body.append(f'<g transform="translate({n(c.w / 2)},{n(c.h / 2)}) rotate({c.rng.choice((0, 30))})">')
    for k in range(6):
        c.body.append(f'<use href="#{sliver}" transform="rotate({k * 60})"/><use href="#{sliver}" transform="rotate({k * 60}) scale(1,-1)"/>')
    c.body.append("</g>")
    middle = (c.w / 2, c.h / 2)
    c.fill(c.radial(middle, reach, (0, WHITE, 0.2), (0.25, WHITE, 0.02), (0.6, darker(deep, 0.7), 0), (1, darker(deep, 0.75), 0.6)))


def _facets(c: Canvas) -> None:
    """Low-poly crystal. A jittered net of triangles, coloured across the palette and shaded as if each one leaned its own way."""
    tones = [*c.shuffled()]
    tones = tones if len(tones) > 1 else ramp(tones, 4)
    size = c.h / 4.6
    cols, rows = math.ceil(c.w / size) + 2, math.ceil(c.h / size) + 2
    net = [[((i - 0.7 + c.rng.uniform(-0.33, 0.33)) * size, (j - 0.7 + c.rng.uniform(-0.33, 0.33)) * size, c.rng.random()) for i in range(cols + 1)] for j in range(rows + 1)]
    c.fill(hexc(tones[0]))
    lean = c.rng.uniform(0.15, 0.5)
    for j in range(rows):
        for i in range(cols):
            p, q, r, s = net[j][i], net[j][i + 1], net[j + 1][i + 1], net[j + 1][i]
            for tri in ((p, q, r), (p, r, s)) if c.rng.random() < 0.5 else ((p, q, s), (q, r, s)):
                x, y = sum(v[0] for v in tri) / 3, sum(v[1] for v in tri) / 3
                hue = along(tones, (x / c.w + lean * (y / c.h - 0.5)) * (1 - 0.08) + c.rng.uniform(-0.04, 0.04))
                light = (tri[0][2] - tri[1][2]) * 0.6 + (tri[1][2] - tri[2][2]) * 0.35
                tone = lighter(hue, min(0.6, light * 0.85)) if light > 0 else darker(hue, min(0.6, -light * 0.75))
                c.path("M" + " L".join(f"{n(v[0])},{n(v[1])}" for v in tri) + " Z", hexc(tone), f'stroke="{hexc(tone)}" stroke-width="0.8"')


def _contours(c: Canvas) -> None:
    """A map in cut paper. Each contour is a sheet with a hole, and the colours step down toward the middle."""
    pal = c.shuffled()
    levels = 11
    x, y = c.w * c.rng.uniform(0.3, 0.7), c.h * c.rng.uniform(0.35, 0.65)
    waves = [(k, c.rng.uniform(0.04, 0.17) / k**0.35, c.rng.uniform(0, math.tau), c.rng.uniform(-0.16, 0.16)) for k in (2, 3, 4, 5)]
    drift = (c.rng.uniform(-0.03, 0.03) * c.w, c.rng.uniform(-0.03, 0.03) * c.h)
    run = [pal[i % len(pal)] for i in range(len(pal) + 1)] if len(pal) > 1 else ramp(pal, 4)
    c.fill(hexc(lighter(run[0], 0.1)))
    for i in range(levels):
        size = c.h * 0.075 * (levels - i) ** 1.12
        ring = []
        for k in range(36):
            a = math.tau * k / 36
            r = size * (1 + sum(amp * math.sin(m * a + p + turn * i) for m, amp, p, turn in waves))
            ring.append((x + drift[0] * i + r * 1.45 * math.cos(a), y + drift[1] * i + r * math.sin(a)))
        tone = along(run, (i + 1) / levels)
        tone = lighter(tone, 0.12) if i % 2 else darker(tone, 0.1)
        d = f"{smooth([ring[-1], *ring, ring[0], ring[1]])}"
        c.sheet(d, hexc(tone), lighter(tone, 0.3), shadow=0.42, cast=(0, -5), glow=0.0, rim=0.55)


def _loops(c: Canvas) -> None:
    """Truchet tiles. Each square holds two banded quarter turns, and the bands always meet the ones next door."""
    pal = c.shuffled()
    tones = pal if len(pal) > 2 else ramp(pal, 4)
    ground = darker(min(tones, key=lum), 0.35)
    size = c.h / 3.2
    c.fill(hexc(ground))
    bands = [(1.0, tones[0]), (0.6, tones[1 % len(tones)]), (0.36, tones[2 % len(tones)]), (0.13, tones[3 % len(tones)])]
    first, second = c._id(), c._id()
    r = size / 2

    # Each turn runs a little past its square, so no seam shows between neighbours.

    def turn(start: str, end: str) -> str:
        d = f"M{start} A{n(r)},{n(r)} 0 0 1 {end}"
        return "".join(f'<path d="{d}" fill="none" stroke="{hexc(tone)}" stroke-width="{size * wide:.1f}"/>' for wide, tone in bands)

    corner = turn(f"{n(r)},-1 v1", f"0,{n(r)} h-1")
    other = turn(f"{n(r)},{n(size + 1)} v-1", f"{n(size)},{n(r)} h1")
    c.defs.append(f'<g id="{first}">{corner}{other}</g><g id="{second}">{other}{corner}</g>')
    for j in range(-1, 5):
        for i in range(-1, math.ceil(c.w / size) + 1):
            flip = c.rng.random() < 0.5
            x, y = (i + 0.4) * size, (j + 0.6) * size
            move = f"translate({n(x + size)},{n(y)}) scale(-1,1)" if flip else f"translate({n(x)},{n(y)})"
            c.body.append(f'<use href="#{c.rng.choice((first, second))}" transform="{move}"/>')
    c.fill(c.linear((0, 0), (c.w, c.h), (0, WHITE, 0.2), (0.5, WHITE, 0), (1, BLACK, 0.28)))


def _mosaic(c: Canvas) -> None:
    """Stained glass. Voronoi cells in the palette's colours, lit from behind and held in dark lead."""
    pal = c.shuffled()
    lead = darker(min(pal, key=lum), 0.8)
    c.fill(hexc(lead))
    sun = (c.w * c.rng.uniform(0.25, 0.75), c.h * c.rng.uniform(0.2, 0.6))
    pitch = c.h / 3.7
    seeds = [((i + 0.5 * (j % 2) + c.rng.uniform(-0.34, 0.34)) * pitch, (j + c.rng.uniform(-0.34, 0.34)) * pitch) for j in range(-1, 6) for i in range(-2, math.ceil(c.w / pitch) + 2)]
    for k, (x, y) in enumerate(seeds):
        cell = [(-pitch, -pitch), (c.w + pitch, -pitch), (c.w + pitch, c.h + pitch), (-pitch, c.h + pitch)]
        for u, v in seeds:
            if (u, v) == (x, y) or not cell:
                continue
            length = math.hypot(u - x, v - y)
            nx, ny = (u - x) / length, (v - y) / length
            cell = cut(cell, nx, ny, nx * (x + u) / 2 + ny * (y + v) / 2 - 1.8)
        if len(cell) < 3 or max(p[0] for p in cell) < 0 or min(p[0] for p in cell) > c.w or max(p[1] for p in cell) < 0 or min(p[1] for p in cell) > c.h:
            continue
        tone = pal[(k * 2 + k // 7) % len(pal)] if len(pal) > 2 else along(ramp(pal, 4), c.rng.random())
        glow = max(0.0, 1 - math.hypot(x - sun[0], y - sun[1]) / (c.h * 1.1))
        away = math.hypot(sun[0] - x, sun[1] - y) or 1
        ux, uy = (sun[0] - x) / away * pitch * 0.7, (sun[1] - y) / away * pitch * 0.7
        core = c.linear((x + ux, y + uy), (x - ux, y - uy), (0, lighter(tone, 0.2 + 0.4 * glow), 1), (0.5, lighter(tone, 0.2 * glow), 1), (1, darker(tone, 0.34 - 0.24 * glow), 1))
        d = "M" + " L".join(f"{n(px)},{n(py)}" for px, py in cell) + " Z"
        c.path(d, core, f'stroke="{hexc(lighter(tone, 0.45))}" stroke-opacity="0.55" stroke-width="0.9" stroke-linejoin="round"')


def _great_wave(c: Canvas) -> None:
    """Waves in the manner of a ukiyo-e woodblock print. The bluest colours make the great wave, and the rest follow in the seas around it."""
    pal = bluest(distinct(c.cols))
    if len(pal) < 3:
        pal = bluest([*pal, *(lighter(p, 0.35) for p in pal), *(darker(p, 0.35) for p in pal)])
    ink = hexc(darker(rich(pal[0]), 0.72))
    paper = mix([250, 240, 218], max(pal, key=lum), 0.16)
    warm = pal[-1]
    c.fill(c.linear((0, 0), (0, c.h), (0, mix(paper, warm, 0.5), 1), (0.45, paper, 1), (1, lighter(pal[0], 0.7), 1)))
    flip = c.rng.choice((-1, 1))
    c.body.append(f'<g transform="translate({n(c.w / 2)},0) scale({flip},1) translate({n(-c.w / 2)},0)">')
    ox, u = c.w * 0.3, c.h

    def curve(points: Sequence[Point], t: float) -> Point:
        s = max(0.0, min(0.9999, t)) * (len(points) - 1)
        k, f = int(s), s - int(s)
        p0, p1, p2, p3 = (points[max(0, min(len(points) - 1, k + d))] for d in (-1, 0, 1, 2))
        x, y = (0.5 * (2 * b + (e - a) * f + (2 * a - 5 * b + 4 * e - d) * f * f + (3 * b - a - 3 * e + d) * f**3) for a, b, e, d in zip(p0, p1, p2, p3, strict=True))
        return x, y

    def foam(claws: list[tuple[float, float, float, float]], lumps: list[tuple[float, float, float]]) -> None:
        """White water. Lumps and hooked claws share one ink outline."""
        d = []
        for x, y, r in lumps:
            d.append(f"M{n(x - r)},{n(y)} a{n(r)},{n(r)} 0 1 1 {n(2 * r)},0 a{n(r)},{n(r)} 0 1 1 {n(-2 * r)},0 Z")
        for x, y, size, a in claws:
            for turn, scale in ((-0.55, 0.62), (0.0, 1.0), (0.6, 0.7)):
                b, z = a + turn, size * scale
                ca, sa = math.cos(b), math.sin(b)
                shape = ((-0.2, -0.34), (0.45, -0.5), (0.95, -0.32), (1.1, 0.26), (0.8, 0.0), (0.45, 0.02), (-0.2, 0.34))
                q = [f"{n(x + z * (px * ca - py * sa))},{n(y + z * (px * sa + py * ca))}" for px, py in shape]
                d.append(f"M{q[0]} C{q[1]} {q[2]} {q[3]} C{q[4]} {q[5]} {q[6]} Z")
        name = c._id()
        c.defs.append(f'<path id="{name}" d="{" ".join(d)}"/>')
        c.body.append(f'<use href="#{name}" fill="{ink}" stroke="{ink}" stroke-width="3.4" stroke-linejoin="round"/><use href="#{name}" fill="#fffdf6"/>')

    # The far mountain stands in the trough.

    fx, fy, fw, fh = ox + u * 0.98, u * 0.84, u * 0.5, u * 0.34
    stone = mix(pal[len(pal) // 2], pal[0], 0.35)
    c.path(f"M{n(fx - fw)},{n(fy)} Q{n(fx - fw * 0.3)},{n(fy - fh * 0.45)} {n(fx - fw * 0.09)},{n(fy - fh)} L{n(fx + fw * 0.09)},{n(fy - fh)} Q{n(fx + fw * 0.3)},{n(fy - fh * 0.45)} {n(fx + fw)},{n(fy)} Z", hexc(stone), f'stroke="{ink}" stroke-width="1.6"')
    c.path(f"M{n(fx - fw * 0.24)},{n(fy - fh * 0.62)} L{n(fx - fw * 0.09)},{n(fy - fh)} L{n(fx + fw * 0.09)},{n(fy - fh)} L{n(fx + fw * 0.24)},{n(fy - fh * 0.62)} L{n(fx + fw * 0.12)},{n(fy - fh * 0.72)} L{n(fx + fw * 0.03)},{n(fy - fh * 0.56)} L{n(fx - fw * 0.07)},{n(fy - fh * 0.73)} Z", "#fffdf6")

    def sea(y: float, high: float, tones: Sequence[Sequence[int]], phase: float, size: float) -> None:
        """A low sea with one or more peaks, banded along its own crest."""
        span = u * 0.95
        count = max(12, math.ceil(c.w / span * 12))
        crest = []
        for k in range(count + 1):
            x = -20 + (c.w + 40) * k / count
            s = (x / span + phase) % 1
            crest.append((x, y - high * (s / 0.72) ** 2.1 if s < 0.72 else y - high * (0.5 + 0.5 * math.cos((s - 0.72) / 0.28 * math.pi))))
        for k, tone in enumerate(tones):
            line = [(px, py + k * k * u * 0.011 + k * u * 0.024) for px, py in crest]
            c.path(c.below(line, u + 20), hexc(tone), f'stroke="{ink}" stroke-width="1.6"')
        claws, lumps = [], []
        for j in range(-1, math.ceil(c.w / span) + 2):
            peak = (j + 0.72 - phase) * span
            for k in range(9):
                s = 0.72 - 0.036 * k
                x, py = peak - (0.72 - s) * span, y - high * (s / 0.72) ** 2.1
                lumps.append((x, py, size * (1 - 0.085 * k)))
                if k < 6:
                    claws.append((x + size * 0.3, py - size * 0.1, size * (1.45 - 0.12 * k), -0.35 + 0.1 * k + c.rng.uniform(-0.2, 0.2)))
        foam(claws, lumps)

    sea(u * 0.8, u * 0.1, [mix(pal[1], paper, 0.3), lighter(pal[1], 0.5), pal[1]], c.rng.random(), u * 0.017)

    # The great wave is a sheaf of bands. They part at the lip and run down its back and its hollow.

    outer = [(0.6, 0.35), (0.5, 0.19), (0.27, 0.075), (0.0, 0.11), (-0.26, 0.33), (-0.6, 0.62), (-1.0, 0.8), (-1.3 - c.w / u, 0.95)]
    inner = [(0.6, 0.35), (0.42, 0.28), (0.24, 0.32), (0.14, 0.47), (0.16, 0.66), (0.32, 0.84), (0.62, 0.97), (1.1, 1.08)]
    outer, inner = ([(ox + px * u, py * u) for px, py in edge] for edge in (outer, inner))
    blues = pal[: max(2, min(3, len(pal) - 1))]
    bands = 13
    edges = []
    for k in range(bands + 1):
        f = k / bands
        edges.append([(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f) for a, b in ((curve(outer, s / 28), curve(inner, s / 28)) for s in range(29))])
    c.path(f"{smooth(edges[0])} L{n(-c.w - u)},{n(u * 1.3)} L{n(ox + u * 1.1)},{n(u * 1.3)} {smooth(edges[-1][::-1], move=False)} Z", hexc(blues[0]), f'stroke="{ink}" stroke-width="3" stroke-linejoin="round"')
    for k in range(bands):
        tone = blues[(k // 2) % len(blues)]
        tone = darker(rich(tone), 0.18) if k % 2 == 0 else lighter(tone, (0.62, 0.3, 0.78)[(k // 2) % 3])
        c.path(f"{smooth(edges[k])} {smooth(edges[k + 1][::-1], move=False)} Z", hexc(tone), f'stroke="{ink}" stroke-width="1.1"')

    claws, lumps = [], []
    for k in range(17):
        s = 0.01 + 0.031 * k
        (x, y), (x2, y2) = curve(outer, s), curve(outer, s + 0.01)
        ahead = math.atan2(y - y2, x - x2)
        size = u * (0.052 - 0.0021 * k)
        lumps.append((x, y, size * 0.72))
        claws.append((x + size * 0.25 * math.cos(ahead - 0.9), y + size * 0.25 * math.sin(ahead - 0.9), size * 1.25, ahead - 0.45 + c.rng.uniform(-0.25, 0.25)))
    for k in range(8):
        s = 0.012 + 0.026 * k
        x, y = curve(inner, s)
        size = u * (0.05 - 0.0036 * k)
        lumps.append((x, y - size * 0.3, size * 0.62))
        claws.append((x, y, size * 1.35, 1.25 + 0.07 * k + c.rng.uniform(-0.25, 0.25)))
    foam(claws, lumps)
    for _ in range(46):
        a, r = c.rng.uniform(-1.0, 0.75), u * c.rng.uniform(0.08, 0.42) ** 1.15
        c.body.append(f'<circle cx="{n(ox + u * 0.42 + r * 1.3 * math.cos(a))}" cy="{n(u * 0.27 + r * math.sin(a))}" r="{c.rng.uniform(1.3, 4.2):.1f}" fill="#fffdf6" stroke="{ink}" stroke-width="0.8"/>')

    near, last = pal[2 % len(pal)], pal[-1]
    sea(u * 0.95, u * 0.2, [darker(rich(pal[0]), 0.12), lighter(pal[0], 0.55), near, lighter(near, 0.45), rich(near)], 0.72 - (ox + u * 1.02) / (u * 0.95), u * 0.03)
    sea(u * 1.03, u * 0.13, [last, lighter(last, 0.5), rich(last), lighter(last, 0.25)], 0.72 - (ox + u * 0.42) / (u * 0.95), u * 0.022)
    c.body.append("</g>")


def _bubbles(c: Canvas) -> None:
    """A raft of bubbles under water. Surface tension pulls them together and flattens the walls they share, and some carry a fractal on their skin."""
    pal = c.shuffled()
    deep = min(pal, key=lum)
    pale = max(pal, key=lum)
    water = bluest(pal)[0]
    c.fill(c.linear((0, 0), (0, c.h), (0, lighter(water, 0.25), 1), (0.45, mix(water, darker(deep, 0.3), 0.45), 1), (1, darker(mix(water, deep, 0.6), 0.62), 1)))
    for _ in range(4):
        x, wide = c.rng.uniform(-0.1, 1) * c.w, c.h * c.rng.uniform(0.08, 0.24)
        c.path(f"M{n(x)},0 L{n(x + wide)},0 L{n(x + wide * 1.9 - 90)},{c.h} L{n(x - 90)},{c.h} Z", c.linear((0, 0), (0, c.h), (0, lighter(pale, 0.5), 0.26), (0.8, pale, 0)), c.blur(9))

    # Each new bubble touches one already in the raft. The spot nearest the middle wins.

    mid = (c.w * c.rng.uniform(0.46, 0.54), c.h * c.rng.uniform(0.46, 0.54))
    stretch = max(1.0, c.w / c.h)
    raft = [(mid[0], mid[1], c.h * c.rng.uniform(0.2, 0.24))]
    sizes = [c.h * v for v in [*(c.rng.uniform(0.13, 0.19) for _ in range(6)), *(c.rng.uniform(0.07, 0.12) for _ in range(12)), *(c.rng.uniform(0.03, 0.06) for _ in range(22))]]
    for r in sizes:
        best: tuple[float, float, float] | None = None
        for _ in range(70):
            x, y, near = c.rng.choice(raft)
            a = c.rng.uniform(0, math.tau)
            px, py = x + (near + r) * 0.88 * math.cos(a), y + (near + r) * 0.88 * math.sin(a)
            if any(math.hypot(px - qx, py - qy) < (r + q) * 0.86 for qx, qy, q in raft):
                continue
            far = math.hypot((px - mid[0]) / stretch, py - mid[1])
            if best is None or far < best[0]:
                best = (far, px, py)
        if best:
            raft.append((best[1], best[2], r))
    loose = [(c.rng.uniform(0, c.w), c.rng.uniform(0, c.h), c.h * c.rng.uniform(0.008, 0.028)) for _ in range(26)]
    loose = [b for b in loose if all(math.hypot(b[0] - x, b[1] - y) > b[2] + r + 3 for x, y, r in raft)]
    marked = 0
    for k, (x, y, r) in enumerate([*loose, *raft]):
        tone, second = pal[k % len(pal)], pal[(k + 1) % len(pal)]
        paint = c.radial((x, y), r, (0, lighter(tone, 0.2), 0.16), (0.55, tone, 0.36), (0.8, second, 0.62), (0.93, lighter(second, 0.35), 0.85), (1, lighter(tone, 0.75), 0.95))
        rim = f'stroke="{hexc(lighter(tone, 0.72))}" stroke-width="{1 + r / 70:.1f}" stroke-linejoin="round"'
        if r < c.h * 0.029:
            c.body.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{paint}" {rim}/>')
            continue
        points = 24 + int(r / 4)
        skin: list[Point] = [(x + r * math.cos(math.tau * i / points), y + r * math.sin(math.tau * i / points)) for i in range(points)]
        for qx, qy, q in raft:
            gap = math.hypot(qx - x, qy - y)
            if 0 < gap < r + q and len(skin) > 2:
                nx, ny = (qx - x) / gap, (qy - y) / gap
                skin = cut(skin, nx, ny, nx * x + ny * y + (gap * gap + r * r - q * q) / (2 * gap))
        if len(skin) < 3:
            continue
        d = "M" + " L".join(f"{n(px)},{n(py)}" for px, py in skin) + " Z"
        c.path(d, paint, rim)
        if r > c.h * 0.085 and marked < 8 and (marked < 2 or c.rng.random() < 0.7):
            clip = c._id()
            c.defs.append(f'<clipPath id="{clip}"><path d="{d}"/></clipPath>')
            c.body.append(f'<g clip-path="url(#{clip})">{fractal(marked % 3, (x, y), r, lighter(second, 0.6), c.rng.uniform(0, math.tau))}</g>')
            marked += 1
        a1, a2 = math.radians(196), math.radians(262)
        c.line(f"M{n(x + r * 0.8 * math.cos(a1))},{n(y + r * 0.8 * math.sin(a1))} A{n(r * 0.8)},{n(r * 0.8)} 0 0 1 {n(x + r * 0.8 * math.cos(a2))},{n(y + r * 0.8 * math.sin(a2))}", "#fff", round(max(1.2, r * 0.07), 1), 'stroke-linecap="round" stroke-opacity="0.8"')
        c.body.append(f'<circle cx="{n(x + r * 0.5)}" cy="{n(y + r * 0.56)}" r="{n(r * 0.05)}" fill="#fff" fill-opacity="0.7"/>')


def fractal(kind: int, at: Point, r: float, tone: Sequence[int], turn: float) -> str:
    """A fractal wrapped over a ball of radius `r`: frost, a rosette of rings or a set of spiral arms."""

    def ball(x: float, y: float) -> Point:
        far = math.hypot(x, y)
        bulge = math.sin(min(far, 1) * 1.45) / math.sin(1.45) / far if far else 1
        return at[0] + x * bulge * r, at[1] + y * bulge * r

    ink = hexc(tone)
    if kind == 0:
        lines: dict[int, list[str]] = {}

        def grow(x: float, y: float, a: float, size: float, depth: int) -> None:
            x2, y2 = x + size * math.cos(a), y + size * math.sin(a)
            (p, q), (s, v) = ball(x, y), ball(x2, y2)
            lines.setdefault(depth, []).append(f"M{n(p)},{n(q)}L{n(s)},{n(v)}")
            if depth:
                for lean in (-0.75, 0.0, 0.75):
                    grow(x2, y2, a + lean, size * (0.62 if lean else 0.74), depth - 1)

        for k in range(6):
            grow(0, 0, turn + math.tau * k / 6, 0.36, 3)
        return "".join(f'<path d="{"".join(d)}" fill="none" stroke="{ink}" stroke-opacity="0.85" stroke-linecap="round" stroke-width="{r * (0.011 + 0.008 * depth):.1f}"/>' for depth, d in lines.items())
    solids: list[str] = []
    rings: list[str] = []

    def dot(x: float, y: float, size: float, solid: bool) -> None:
        px, py = ball(x, y)
        flat = size * r * (1.25 - 0.6 * min(1, math.hypot(x, y)) ** 2)
        (solids if solid else rings).append(f'<circle cx="{n(px)}" cy="{n(py)}" r="{flat:.1f}"/>')

    if kind == 1:

        def rosette(x: float, y: float, size: float, depth: int) -> None:
            dot(x, y, size, solid=depth == 0)
            if depth:
                rosette(x, y, size / 3, depth - 1)
                for k in range(6):
                    a = turn + math.tau * k / 6
                    rosette(x + size * 0.667 * math.cos(a), y + size * 0.667 * math.sin(a), size / 3, depth - 1)

        rosette(0, 0, 0.86, 2)
    else:
        for arm in range(5):
            for k in range(15):
                far = 0.93 * 0.83**k
                a = turn + math.tau * arm / 5 + k * 0.33
                x, y = far * math.cos(a), far * math.sin(a)
                dot(x, y, far * 0.13, solid=k % 2 == 1)
                if k < 7:
                    for m in range(1, 4):
                        b = a + 0.9 + m * 0.5
                        dot(x + far * 0.2 * math.cos(b), y + far * 0.2 * math.sin(b), far * 0.045 / m**0.4, solid=True)
    return f'<g fill="{ink}" fill-opacity="0.8">{"".join(solids)}</g><g fill="{ink}" fill-opacity="0.1" stroke="{ink}" stroke-opacity="0.85" stroke-width="{max(0.7, r * 0.014):.1f}">{"".join(rings)}</g>'


_DRAW = {
    "ribbons": _ribbons,
    "arcs": _arcs,
    "wave": _wave,
    "hills": _hills,
    "petals": _petals,
    "horizon": _horizon,
    "rays": _rays,
    "glass": _glass,
    "tiles": _tiles,
    "blades": _blades,
    "streams": _streams,
    "liquid": _liquid,
    "pills": _pills,
    "tubes": _tubes,
    "gradient": _gradient,
    "snow_kaleidoscope": _snow_kaleidoscope,
    "facets": _facets,
    "contours": _contours,
    "loops": _loops,
    "mosaic": _mosaic,
    "great_wave": _great_wave,
    "bubbles": _bubbles,
}
TYPES = tuple(_DRAW)

# Names an older catalogue or image address can still hold, and the type that took each one over.

RETIRED_TYPES = {"layers": "hills", "canyon": "hills"}

# The type a mood draws when its record names none. A scene in no mood, and a mood
# that is not listed here, draw the default.

DEFAULT_TYPE = "gradient"
MOOD_TYPES = {
    "Adaptive": "horizon",
    "Halloween": "rays",
    "Christmas": "snow_kaleidoscope",
    "Cozy": "hills",
    "Lush": "hills",
    "Dreamy": "glass",
    "Luxurious": "blades",
    "Romantic": "petals",
    "Sunrise": "horizon",
    "Refreshing": "petals",
    "Peaceful": "glass",
    "Pure": "gradient",
    "Wanderlust": "contours",
    "Rustic": "hills",
    "Winter": "snow_kaleidoscope",
    "Party": "liquid",
    "Sports": "streams",
    "Occasions": "arcs",
    "Serenity": "wave",
    "Vibrant": "tubes",
    "Futuristic": "tiles",
}


# --- Document ---------------------------------------------------------------------


def render(name: str, palette: Sequence[Sequence[int]], kind: str, width: int, height: int) -> str:
    """An SVG document for a scene in one type, sized `width` x `height`.

    An empty palette draws warm to cool whites. Raises ValueError for an unknown type.
    """
    if kind not in _DRAW:
        raise ValueError(f"unknown art type {kind!r}")
    cols = tuple(tuple(int(v) for v in c[:3]) for c in palette) or tuple(kelvin_palette(*DEFAULT_KELVIN))
    return _render(name, cols, kind, width, height)


@lru_cache(maxsize=512)
def _render(name: str, cols: tuple[tuple[int, ...], ...], kind: str, width: int, height: int) -> str:
    w = round(HEIGHT * width / height)
    uid = hashlib.sha256(repr((ART_VERSION, kind, name, cols, w)).encode()).hexdigest()[:8]
    canvas = Canvas(name, kind, cols, w, HEIGHT, uid)
    _DRAW[kind](canvas)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {HEIGHT}" width="{width}" height="{height}" '
        f'preserveAspectRatio="xMidYMid slice"><defs>{"".join(canvas.defs)}</defs>{"".join(canvas.body)}</svg>'
    )
