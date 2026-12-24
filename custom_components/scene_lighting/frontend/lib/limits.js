// The two kinds of limit pair a slider edits, and how each end reads. Pure.

export const LIMITS = {
  brightness: { title: "Brightness", unit: "%", min: 0, max: 100, step: 1, highMin: 1, ends: ["Lowest", "Highest"] },
  kelvin: { title: "Colour temperature", unit: " K", min: 2000, max: 6500, step: 50, highMin: 2000, ends: ["Warmest", "Coolest"] },
};

export const isSet = (value) => Number(value) > 0;

// The track for a pair: the usual reach, stretched to hold a stored value outside it.

export function limitScale(kind, low, high) {
  const { min, max, step } = LIMITS[kind];
  const held = [low, high].filter(isSet).map(Number);
  return { min: Math.min(min, ...held), max: Math.max(max, ...held), step };
}

// One end in words. `unset` is what a 0 falls back to; without it 0 is a plain value.

export function limitText(kind, side, value, unset = "") {
  const { unit, ends } = LIMITS[kind];
  const name = ends[side === "low" ? 0 : 1];
  return unset && !isSet(value) ? `${name}: ${unset}` : `${name} ${Number(value) || 0}${unit}`;
}
