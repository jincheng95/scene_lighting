"""Abstract art: SVG drawn from a scene palette.

The functions are pure. The output depends only on the scene name (the
random seed), the palette, the type and the aspect, so identical input
gives identical bytes. The SVG holds numbers and colours only, never text.

Geometry is drawn at a viewBox height of 400; the width follows the aspect.

Each type is one function that draws on a `Canvas`. Most shapes go through
`Canvas.sheet`, which gives a shape its depth: a cast shadow below, a
gradient fill, a blurred light just inside the edge and a thin bright rim.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
import hashlib
import math
import random

# Bump when a drawing changes, so cached revisions and ETags move on.

ART_VERSION = 2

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
    """Paper sheets stacked up the picture, each lit along its top."""
    tones = ramp(c.cols, 6)
    c.fill(c.linear((0, 0), (0, c.h), (0, lighter(tones[0], 0.25), 1), (1, tones[0], 1)))
    for i in range(1, 6):
        base = c.h * (0.08 + i * 0.165) + c.rng.uniform(-10, 10)
        paint = c.linear((0, base - 30), (0, base + 170), (0, lighter(tones[i], 0.16), 1), (1, darker(tones[i], 0.28), 1))
        c.sheet(c.below(c.swell(base, c.h * 0.07), c.h + 60), paint, lighter(tones[i], 0.4), shadow=0.36, cast=(0, -7), glow=0.3, reach=26, rim=0.55)


def _ribbons(c: Canvas) -> None:
    """Satin ribbons on the diagonal. Light runs along each one and dies in the fold."""
    tones = ramp(c.cols, 9)
    c.fill(hexc(tones[0]))
    big = 1000 if c.w <= 900 else c.w + 300
    c.body.append(f'<g transform="translate({n(c.w / 2)},{n(c.h / 2)}) rotate(-58) translate({n(-big / 2)},{n(-big / 2)})">')
    for i in range(1, 9):
        base = big * (0.18 + 0.071 * i)
        shine = c.rng.uniform(0.3, 0.7)
        paint = c.linear((0, 0), (big, 0), (0.1, darker(tones[i], 0.35), 1), (shine, lighter(tones[i], 0.5), 1), (0.95, darker(tones[i], 0.15), 1))
        top = c.swell(base, 34, big)
        c.sheet(c.below(top, big + 100), paint, lighter(tones[i], 0.5), shadow=0.4, cast=(0, -6), glow=0.25, reach=18, rim=0.5)
        c.line(smooth([(x, y + 26) for x, y in top]), hexc(darker(tones[i], 0.6)), 10, f'stroke-opacity="0.3" {c.blur(5)}')
    c.body.append("</g>")


def _arcs(c: Canvas) -> None:
    """Overlapping discs. Each fades toward the next colour and carries a thin bright edge."""
    pal = c.shuffled()[:9]
    r = c.h * 0.78
    step = c.w / (5 + c.rng.randint(0, 2))
    c.fill(hexc(darker(pal[-1], 0.3)))
    x, k = -r * 1.6, 0
    while x < c.w + r:
        tone = pal[k % len(pal)]
        after = pal[(k + 1) % len(pal)] if len(pal) > 1 else lighter(tone, 0.6)
        cx = x + r
        d = f"M{n(cx - r)},{n(c.h / 2)} a{n(r)},{n(r)} 0 1 1 {n(2 * r)},0 a{n(r)},{n(r)} 0 1 1 {n(-2 * r)},0 Z"
        paint = c.linear((cx - r, 0), (cx + r * 0.3, c.h * 0.5), (0, lighter(tone, 0.12), 1), (0.35, tone, 1), (1, darker(mix(tone, after, 0.7), 0.25), 1))
        c.sheet(d, paint, lighter(tone, 0.35), shadow=0.4, cast=(-8, 0), glow=0.35, reach=24, rim=0.75)
        x += step
        k += 1


def _wave(c: Canvas) -> None:
    """Great S-curved sheets sweeping up from the left, bright on the fold and dark behind it."""
    pal = c.shuffled()
    count = 5
    foot = -c.w * c.rng.uniform(0.16, 0.24)
    c.fill(c.linear((0, 0), (c.w * 0.5, c.h), (0, darker(pal[0], 0.7), 1), (1, darker(pal[-1], 0.35), 1)))
    for i in range(count):
        tone = pal[i % len(pal)]
        bulge = foot + c.w * c.rng.uniform(0.34, 0.56)
        lift = c.rng.uniform(0.4, 0.55)
        d = (
            f"M{n(foot)},{c.h + 40} C{n(foot)},{n(c.h * 0.72)} {n(foot + 40)},{n(c.h * 0.62)} {n((foot + bulge) / 2)},{n(c.h * lift)} "
            f"C{n(bulge - 10)},{n(c.h * (lift - 0.16))} {n(bulge + 46)},{n(c.h * 0.1)} {n(bulge - 34)},-40 L{n(c.w + 200)},-40 L{n(c.w + 200)},{c.h + 40} Z"
        )
        paint = c.linear((foot, c.h * 0.8), (bulge + 120, c.h * 0.35), (0, lighter(tone, 0.08), 1), (0.42, darker(tone, 0.3), 1), (1, darker(tone, 0.86), 1))
        c.sheet(d, paint, lighter(tone, 0.4), shadow=0.6, cast=(-10, -2), glow=0.6, reach=38, rim=0.9)
        foot += c.w * c.rng.uniform(0.16, 0.32)


def _hills(c: Canvas) -> None:
    """Rolling bands lit from one side, with furrows following the ground."""
    tones = ramp(c.cols, 6)
    c.fill(c.linear((0, 0), (c.w, c.h), (0, lighter(tones[0], 0.35), 1), (1, tones[1], 1)))
    tilt = c.rng.choice((-1, 1)) * c.h * 0.5
    for i in range(6):
        tone = tones[i]
        other = tones[(i + 2) % 6]
        base = c.h * (0.2 + 0.155 * i)
        top = c.swell(base, c.h * 0.09, tilt=tilt * (1 - i * 0.13))
        side = (0, c.w) if tilt > 0 else (c.w, 0)
        paint = c.linear((side[0], base - 60), (side[1], base + 120), (0, lighter(tone, 0.25), 1), (0.5, mix(tone, other, 0.35), 1), (1, darker(tone, 0.45), 1))
        c.sheet(c.below(top, c.h + 260), paint, lighter(tone, 0.45), shadow=0.32, cast=(0, -8), glow=0.4, reach=34, rim=0.5)
        if i % 2:
            for k in range(1, 9):
                c.line(smooth([(x, y + k * (7 + k * 0.7)) for x, y in top]), hexc(darker(tone, 0.55) if k % 2 else lighter(tone, 0.4)), 1.6, f'stroke-opacity="{0.42 - k * 0.04:.2f}"')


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
    """Clear sheets of water over a soft sky. Where they overlap, the colours add up."""
    tones = ramp(c.cols, 5)
    c.fill(c.linear((0, 0), (c.w * 0.3, c.h), (0, darker(tones[4], 0.15), 1), (0.5, tones[2], 1), (1, tones[1], 1)))
    for k in range(4):
        at = (c.w * c.rng.uniform(0, 1), c.h * c.rng.uniform(0.1, 1))
        c.fill(c.radial(at, c.h * c.rng.uniform(0.5, 0.8), (0, lighter(tones[k], 0.25), 0.7), (1, tones[k], 0)))
    for i in range(6):
        tone = tones[(i * 2 + 1) % 5]
        base = c.h * (0.28 + 0.125 * i)
        top = c.swell(base, c.h * 0.12, steps=5, tilt=c.rng.uniform(-90, 90))
        paint = c.linear((0, base - 50), (0, base + c.h * 0.5), (0, lighter(tone, 0.45), 0.62), (0.35, tone, 0.42), (1, darker(tone, 0.3), 0.3))
        c.sheet(c.below(top, c.h + 220), paint, lighter(tone, 0.75), shadow=0.16, cast=(0, -6), glow=0.5, reach=14, rim=0.9)
        c.line(smooth([(x, y + 9) for x, y in top]), "#fff", 5, f'stroke-opacity="0.16" {c.blur(3)}')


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
    """Thick glossy tubes sweeping past the frame, with colour sliding around them and a wet highlight."""
    pal = c.shuffled()
    deep = darker(min(pal, key=lum), 0.75)
    c.fill(c.radial((c.w * 0.5, c.h * 0.4), c.w * 0.7, (0, mix(deep, pal[0], 0.3), 1), (1, darker(deep, 0.5), 1)))
    turn = c.rng.uniform(0, math.tau)
    span = math.hypot(c.w, c.h)
    for i in range(4):
        tone, second, third = (pal[(i + k) % len(pal)] for k in range(3))
        size = c.h * (0.62 - 0.1 * i) * c.rng.uniform(0.9, 1.1)
        angle = turn + i * 0.8 + c.rng.uniform(-0.15, 0.15)
        ux, uy = math.cos(angle), math.sin(angle)
        mid = (c.w * (0.5 + 0.3 * math.cos(turn + i * 1.9)), c.h * (0.5 + 0.3 * math.sin(turn + i * 1.9)))
        bend = c.h * c.rng.uniform(0.3, 0.6) * (1 if i % 2 else -1)
        line = [(mid[0] + ux * span * u - uy * bend * v, mid[1] + uy * span * u + ux * bend * v) for u, v in ((-0.95, 1.1), (-0.45, 0.55), (0, -0.6), (0.45, 0.35), (0.95, 1.4))]
        d = smooth(line)
        body = c.linear(line[0], line[-1], (0.12, tone, 1), (0.36, second, 1), (0.52, darker(third, 0.3), 1), (0.68, lighter(tone, 0.25), 1), (0.88, third, 1))
        c.line(d, "#000", size + 16, f'stroke-opacity="0.55" {c.blur(10)}')
        c.line(d, hexc(darker(tone, 0.85)), size)
        c.line(d, body, size * 0.8, c.blur(12))
        lean = (uy, -ux) if ux > 0 else (-uy, ux)

        def shifted(by: float) -> str:
            return f'transform="translate({n(lean[0] * size * by)},{n(lean[1] * size * by)})"'

        c.line(d, hexc(lighter(second, 0.5)), size * 0.24, f'stroke-opacity="0.55" {shifted(0.17)} {c.blur(12)}')
        c.line(d, "#fff", size * 0.025, f'stroke-opacity="0.85" {shifted(0.33)} {c.blur(1.5)}')
        c.line(d, hexc(lighter(third, 0.35)), size * 0.05, f'stroke-opacity="0.85" {shifted(-0.41)} {c.blur(3)}')
        c.line(d, hexc(darker(second, 0.8)), size * 0.07, f'stroke-opacity="0.5" {shifted(-0.3)} {c.blur(5)}')


def _pills(c: Canvas) -> None:
    """Frosted capsules and discs standing in rows, each with its own sunrise inside."""
    tones = ramp(c.cols, 6)
    c.fill(c.linear((0, 0), (0, c.h), (0, lighter(tones[0], 0.25), 1), (1, mix(tones[1], tones[3], 0.5), 1)))
    wide = c.h * c.rng.uniform(0.25, 0.3)
    x, k = -wide * c.rng.uniform(0.2, 0.8), 0
    while x < c.w:
        y = -c.h * c.rng.uniform(0, 0.55)
        while y < c.h:
            tall = wide if c.rng.random() < 0.3 else c.h * c.rng.uniform(0.45, 0.95)
            up, low = tones[(k * 2 + 1) % 6], tones[(k * 2 + 4) % 6]
            r = wide / 2
            d = f"M{n(x)},{n(y + r)} a{n(r)},{n(r)} 0 0 1 {n(wide)},0 v{n(tall - wide)} a{n(r)},{n(r)} 0 0 1 {n(-wide)},0 Z"
            if k % 2:
                up, low = low, up
            paint = c.linear((0, y), (0, y + tall), (0, lighter(up, 0.1), 0.95), (0.55, mix(up, low, 0.5), 0.92), (1, lighter(low, 0.3), 0.95))
            c.sheet(d, paint, lighter(up, 0.55), shadow=0.26, cast=(5, 8), glow=0.55, reach=13, rim=0.9)
            sheen = c.linear((x, 0), (x + wide, 0), (0, WHITE, 0.34), (0.35, WHITE, 0), (0.8, BLACK, 0), (1, BLACK, 0.16))
            c.path(d, sheen)
            y += tall + c.h * 0.03
            k += 1
        x += wide + c.h * 0.03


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
    "Occasions": "rays",
    "Serenity": "wave",
    "Vibrant": "arcs",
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
