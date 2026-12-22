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
import math
import random

# Bump when a drawing changes, so cached revisions and ETags move on.

ART_VERSION = 3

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


def _layers(c: Canvas) -> None:
    """Broad soft land seen from above. Each fold is bright at its crest and sinks into the dark below."""
    tones = ramp(c.cols, 6)
    c.fill(c.linear((0, 0), (c.w * 0.3, c.h * 0.8), (0, darker(tones[4], 0.3), 1), (1, lighter(tones[1], 0.25), 1)))
    flip = c.rng.choice((False, True))
    order = (3, 0, 4, 2, 5)
    peaks = [c.rng.uniform(0.5, 0.85), c.rng.uniform(0.75, 1), c.rng.uniform(0.02, 0.22), c.rng.uniform(0.6, 0.95), c.rng.uniform(0.1, 0.4)]
    drops = (0.3, 0.3, 0.62, 0.34, 0.2)
    for i, k in enumerate(order):
        base = c.h * (0.24, 0.42, 0.5, 0.76, 0.9)[i]
        top = []
        for s in range(-1, 10):
            u = s / 8
            rise = math.exp(-((u - peaks[i]) ** 2) / (0.05 + 0.03 * (i % 3) + 0.12 * (i == 4)))
            top.append((c.w * (1 - u if flip else u), base + c.h * drops[i] * (0.45 - rise)))
        if flip:
            top.reverse()
        tone, after = tones[k], tones[order[(i + 1) % 5]]
        c.fall(top, c.h * (0.2, 0.24, 0.46, 0.26, 0.2)[i], [lighter(tone, 0.22), tone, mix(rich(tone), rich(after), 0.6), darker(rich(after), 0.4)], flatten=0.35, shadow=0.3)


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
    """A fan of blades around one corner. Each blade ends in a rounded scoop that catches the light and falls into black."""
    pal = sorted(c.shuffled(), key=lum, reverse=True)
    deep = darker(pal[-1], 0.93)
    left = c.rng.random() < 0.5
    eye = (c.w * (0.06 if left else 0.94), c.h * c.rng.uniform(0.86, 0.98))
    reach = math.hypot(c.w, c.h)
    c.fill(hexc(deep))
    turn = math.radians(5.6)
    phase = c.rng.uniform(0, math.tau)

    def at(r: float, a: float) -> str:
        return f"{n(eye[0] + r * math.cos(a))},{n(eye[1] + r * math.sin(a))}"

    rings = (1.12, 0.86, 0.65, 0.48, 0.35, 0.25, 0.17, 0.11)
    start = math.radians(-104 if left else -196)
    for s in range(24):
        a = start + s * turn
        b = a + turn * 0.9
        mid = (a + b) / 2
        hue = along([*pal, pal[0]], (s / 23 + phase / math.tau) % 1) if len(pal) > 1 else pal[0]
        for j, ring in enumerate(rings):
            r = reach * ring * (1 + 0.13 * math.sin(s * 0.5 + j * 1.3 + phase))
            root, cap = r * 0.55, r * turn * 0.55
            d = f"M{at(root, a)} L{at(r - cap, a)} C{at(r + cap * 0.35, a)} {at(r + cap * 0.35, b)} {at(r - cap, b)} L{at(root, b)} Z"
            tone = mix(hue, pal[j % len(pal)], 0.25)
            spine, edge = (eye[0] + r * math.cos(mid), eye[1] + r * math.sin(mid)), (eye[0] + root * math.cos(mid), eye[1] + root * math.sin(mid))
            c.path(d, c.linear(spine, edge, (0, lighter(tone, 0.6), 1), (0.2, tone, 1), (0.55, darker(tone, 0.72), 1), (0.85, deep, 1)), f'stroke="{hexc(deep)}" stroke-width="{1.2 + 2 * ring:.1f}"')
    c.fill(c.linear((eye[0], 0), (c.w - eye[0], 0), (0, BLACK, 0.45), (0.4, BLACK, 0), (1, BLACK, 0.2)))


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
    """Ploughed slopes in low light, with coloured hills folding away behind them."""
    tones = ramp(c.cols, 6)
    pal = c.shuffled()
    c.fill(c.linear((0, 0), (c.w, c.h * 0.6), (0, lighter(pal[-1], 0.35), 1), (1, darker(pal[-1], 0.1), 1)))
    side = c.rng.choice((1, -1))
    c.body.append(f'<g transform="translate({n(c.w / 2)},0) scale({side},1) translate({n(-c.w / 2)},0)">')
    for i in range(3):
        tone, after = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        bend, lift = c.rng.uniform(0.05, 0.1), 0.02 + 0.13 * i
        top = [(c.w * s / 6, c.h * (lift + 0.4 * (s / 6) ** 1.3 - bend * math.sin(math.pi * s / 6 * 1.6 + i))) for s in range(7)]
        top = [(-60, top[0][1] - 10), *top, (c.w + 60, top[-1][1] + 16)]
        c.fall(top, c.h * 0.3, [lighter(tone, 0.36), tone, mix(tone, after, 0.6), darker(after, 0.4)], flatten=0.1, shadow=0.2)
    light, body, dark = lighter(tones[0], 0.12), mix(tones[1], tones[4], 0.4), darker(tones[5], 0.62)
    top = [(-60, c.h * 0.36), (c.w * 0.12, c.h * 0.36), (c.w * 0.34, c.h * 0.45), (c.w * 0.56, c.h * 0.6), (c.w * 0.76, c.h * 0.66), (c.w * 0.92, c.h * 0.58), (c.w + 60, c.h * 0.46)]
    c.fall(top, c.h * 0.42, [darker(body, 0.55), darker(body, 0.3), body, light], flatten=0.3, shadow=0.35)
    rows = 13
    for k in range(rows):
        u = k / (rows - 1)
        x, y = c.w * (-0.02 + 0.62 * u), c.h * (0.5 + 0.28 * u + 0.1 * u * u)
        wide, tall = c.w * (0.2 - 0.07 * u), c.h * (0.7 - 0.2 * u)
        d = f"M{n(x - wide * 0.2)},{n(y + tall)} C{n(x - wide * 0.9)},{n(y + tall * 0.55)} {n(x - wide * 0.75)},{n(y + tall * 0.05)} {n(x)},{n(y)} C{n(x + wide * 0.6)},{n(y - tall * 0.03)} {n(x + wide * 0.95)},{n(y + tall * 0.3)} {n(x + wide * 0.9)},{n(y + tall)} Z"
        paint = c.linear((x - wide * 0.62, y + tall * 0.2), (x + wide * 0.25, y + tall * 0.42), (0, light, 1), (0.22, mix(light, body, 0.45), 0.95), (0.6, mix(body, dark, 0.55), 0.8), (1, body, 0))
        c.path(d, paint, c.blur(1.1))
    c.fill(c.linear((0, c.h * 0.8), (0, c.h), (0, dark, 0), (1, dark, 0.5)))
    c.body.append("</g>")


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


def _canyon(c: Canvas) -> None:
    """Ridges stepping back into haze, with shafts of light falling across them."""
    tones = ramp(c.cols, 7)
    c.fill(c.linear((0, 0), (0, c.h), (0, tones[3], 1), (0.45, lighter(tones[0], 0.35), 1), (1, tones[1], 1)))
    for i in range(1, 7):
        tone = tones[i]
        base = c.h * (0.26 + 0.115 * i)
        rough = c.h * (0.2 - 0.012 * i)
        slope = c.rng.choice((-1, 1)) * c.h * c.rng.uniform(0.08, 0.26)
        steps = 11
        peaks = [c.rng.uniform(-0.05, 1.05) for _ in range(2)]
        top = []
        for k in range(-1, steps + 2):
            u = k / steps
            rise = max(math.exp(-((u - at) ** 2) / 0.018) for at in peaks)
            top.append((c.w * u, base - rough * rise + slope * (u - 0.5) + c.rng.uniform(-0.09, 0.09) * rough))
        deep = darker(tone, 0.1 + 0.09 * i)
        mist = lighter(mix(tone, tones[max(i - 2, 0)], 0.6), 0.22 - 0.03 * i)
        c.sheet(c.below(top, c.h + 60), c.linear((0, base - rough), (0, base + c.h * 0.3), (0, deep, 1), (1, mist, 1)), lighter(tone, 0.45), shadow=0.12, cast=(0, -4), glow=0.3, reach=20, rim=0.4)
        if i in (2, 4):
            for _ in range(2):
                x, pane = c.rng.uniform(-0.2, 0.75) * c.w, c.w * c.rng.uniform(0.1, 0.2)
                beam = c.linear((x + 190, 0), (x, c.h), (0, WHITE, 0.3), (1, WHITE, 0))
                c.path(f"M{n(x + 230)},0 L{n(x + 230 + pane)},0 L{n(x + pane)},{c.h} L{n(x)},{c.h} Z", beam)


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
    """Dark panels cut by straight lines, each lit from one of its edges like neon."""
    pal = c.shuffled()
    c.fill(hexc(darker(min(pal, key=lum), 0.93)))
    boxes, out = [(0.0, 0.0, float(c.w), float(c.h))], []
    while boxes:
        x, y, w, h = boxes.pop()
        if w * h > c.w * c.h * 0.05 and max(w, h) > c.h * 0.3 and (w * h > c.w * c.h * 0.16 or c.rng.random() < 0.72):
            cut = c.rng.uniform(0.3, 0.7)
            boxes += [(x, y, w * cut, h), (x + w * cut, y, w * (1 - cut), h)] if w > h else [(x, y, w, h * cut), (x, y + h * cut, w, h * (1 - cut))]
        else:
            out.append((x + 3, y + 3, w - 6, h - 6))
    for k, (x, y, w, h) in enumerate(out):
        tone = pal[k % len(pal)]
        side = c.rng.randint(0, 3)
        a, b = [((x, y), (x + w, y + h * 0.3)), ((x + w, y), (x, y + h * 0.3)), ((x, y), (x + w * 0.2, y + h)), ((x, y + h), (x + w * 0.2, y))][side]
        strong = c.rng.uniform(0.7, 1)
        rect = f"M{n(x)},{n(y)} h{n(w)} v{n(h)} h{n(-w)} Z"
        c.path(rect, c.linear(a, b, (0, lighter(tone, 0.12), strong), (0.3, tone, strong * 0.6), (1, darker(tone, 0.85), 0.35)))
        edge = [f"M{n(x)},{n(y)} v{n(h)}", f"M{n(x + w)},{n(y)} v{n(h)}", f"M{n(x)},{n(y)} h{n(w)}", f"M{n(x)},{n(y + h)} h{n(w)}"][side]
        c.line(edge, hexc(tone), 9, f'stroke-opacity="{strong * 0.8:.2f}" {c.blur(5)}')
        c.line(edge, hexc(lighter(tone, 0.6)), 2)
        c.line(rect, hexc(lighter(tone, 0.2)), 0.8, 'stroke-opacity="0.35"')


def _blades(c: Canvas) -> None:
    """Curved blades on black. A white-hot edge falls away into the colour, then into nothing."""
    pal = c.shuffled()
    c.fill(hexc(darker(min(pal, key=lum), 0.94)))
    flip = c.rng.choice((-1, 1))
    c.body.append(f'<g transform="translate({n(c.w / 2)},0) scale({flip},1) translate({n(-c.w / 2)},0)">')
    tip = (-c.w * 0.08, c.h * c.rng.uniform(0.95, 1.12))
    for i in range(6):
        tone, second = pal[i % len(pal)], pal[(i + 1) % len(pal)]
        end = (c.w * (0.4 + 0.3 * i), -c.h * 0.14) if i < 2 else (c.w * 1.1, c.h * (0.02 + 0.32 * (i - 2)))
        dx, dy = end[0] - tip[0], end[1] - tip[1]
        long = math.hypot(dx, dy)
        nx, ny = dy / long, -dx / long
        bow, thick = long * c.rng.uniform(0.2, 0.28) * (1 - 0.1 * i), c.h * c.rng.uniform(0.3, 0.4)

        def at(u: float, out: float) -> Point:
            return tip[0] + dx * u + nx * out, tip[1] + dy * u + ny * out

        a1, a2, b1, b2 = at(0.3, bow * 1.3), at(0.75, bow * 1.2), at(0.78, bow * 1.2 - thick), at(0.34, bow * 1.3 - thick)
        d = f"M{n(tip[0])},{n(tip[1])} C" + " ".join(f"{n(x)},{n(y)}" for x, y in (a1, a2, end)) + " C" + " ".join(f"{n(x)},{n(y)}" for x, y in (b1, b2, tip)) + " Z"
        hot, cold = at(0.52, bow), at(0.52, bow - thick * 0.85)
        paint = c.linear(hot, cold, (0, lighter(tone, 0.35), 1), (0.25, tone, 1), (0.6, mix(tone, darker(second, 0.45), 0.7), 1), (1, darker(second, 0.92), 1))
        c.sheet(d, paint, tone, shadow=0.8, cast=(6, 9), glow=0.55, reach=20, rim=0.95)
    c.body.append("</g>")


def _streams(c: Canvas) -> None:
    """Bright metal streams rushing to one point, mirrored above and below."""
    pal = c.shuffled()
    dark = darker(min(pal, key=lum), 0.9)
    c.fill(hexc(dark))
    pinch = c.w * c.rng.uniform(0.62, 0.74)
    mid = c.h / 2
    half: list[str] = []
    outer, c.body = c.body, half
    count = 13

    def strand(u: float) -> list[Point]:
        far = c.h * (0.03 + 1.05 * u**1.35)
        return [
            (-20, mid - far),
            (pinch * 0.4, mid - far * 0.72),
            (pinch * 0.75, mid - far * 0.27),
            (pinch, mid - far * 0.1 - 1),
            (pinch + (c.w - pinch) * 0.45, mid - far * 0.24),
            (c.w + 20, mid - far * 0.75),
        ]

    for i in reversed(range(count)):
        tone = pal[i % len(pal)]
        a, b = strand((i + 1) / count), strand(i / count + c.rng.uniform(0.012, 0.045))
        d = f"{smooth(a)} {smooth(b[::-1], move=False)} Z"
        shine = c.rng.uniform(0.15, 0.4)
        paint = c.linear(
            (0, 0), (c.w, 0), (0, darker(tone, 0.55), 1), (shine, lighter(tone, 0.55), 1), (shine + 0.16, tone, 1), (0.62, darker(tone, 0.6), 1), (0.82, lighter(tone, 0.4), 1), (1, darker(tone, 0.3), 1)
        )
        c.path(d, paint)
        c.line(smooth(a), hexc(lighter(tone, 0.75)), 1.5, 'stroke-opacity="0.85"')
        c.line(smooth([(x, y + 7) for x, y in a]), hexc(dark), 9, f'stroke-opacity="0.45" {c.blur(5)}')
    c.body = outer
    c.body.append(f'<g>{"".join(half)}</g><g transform="translate(0,{c.h}) scale(1,-1)" opacity="0.9">{"".join(half)}</g>')
    glow = max(pal, key=lum)
    c.path(f"M0,{n(mid - 26)} H{c.w} V{n(mid + 26)} H0 Z", c.linear((0, mid - 26), (0, mid + 26), (0, dark, 0), (0.5, dark, 0.85), (1, dark, 0)))
    c.fill(c.radial((pinch, mid), c.h * 0.32, (0, lighter(glow, 0.5), 0.55), (1, glow, 0)))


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


_DRAW = {
    "layers": _layers,
    "ribbons": _ribbons,
    "arcs": _arcs,
    "wave": _wave,
    "hills": _hills,
    "petals": _petals,
    "canyon": _canyon,
    "horizon": _horizon,
    "rays": _rays,
    "glass": _glass,
    "tiles": _tiles,
    "blades": _blades,
    "streams": _streams,
    "liquid": _liquid,
    "pills": _pills,
    "tubes": _tubes,
}
TYPES = tuple(_DRAW)

# The type a mood draws when its record names none.

DEFAULT_TYPE = "layers"
MOOD_TYPES = {
    "Adaptive": "horizon",
    "Halloween": "rays",
    "Christmas": "ribbons",
    "Cozy": "layers",
    "Lush": "hills",
    "Dreamy": "glass",
    "Luxurious": "blades",
    "Romantic": "petals",
    "Sunrise": "horizon",
    "Refreshing": "petals",
    "Peaceful": "glass",
    "Pure": "pills",
    "Wanderlust": "canyon",
    "Rustic": "hills",
    "Winter": "canyon",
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
