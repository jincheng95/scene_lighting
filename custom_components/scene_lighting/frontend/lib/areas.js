// Pure logic for the Areas view: options, override times and season windows.

export const ADAPTIVE = "Adaptive";
export const SLEEP = "Sleep";
export const BOUNDS = [
  ["min_brightness", "Lowest %", 100, 1],
  ["max_brightness", "Highest %", 100, 1],
  ["min_kelvin", "Warmest K", 10000, 50],
  ["max_kelvin", "Coolest K", 10000, 50],
];

const MONTH_DAY = /^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;

// The scenes a mood offers in an area, Sleep included under Adaptive.

export function sceneOptions(moods, mood, offersSleep) {
  const scenes = [...(moods[mood]?.scenes || [])];
  if (mood === ADAPTIVE && offersSleep && !scenes.includes(SLEEP)) scenes.push(SLEEP);
  return scenes;
}

// Minutes left on a keep override, or null when it is off or has no start.

export function minutesLeft(meta, on, expiryMinutes, now = Date.now()) {
  if (!on || !meta?.changed) return null;
  const end = Date.parse(meta.changed) + expiryMinutes * 60000;
  return Number.isNaN(end) ? null : Math.max(0, Math.ceil((end - now) / 60000));
}

export function remainingText(minutes) {
  if (minutes === null) return "";
  if (minutes < 60) return `${minutes} min left`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours} h ${rest} min left` : `${hours} h left`;
}

// A season window check: both ends MM-DD, or both empty for no window.

export function windowProblem(start, end) {
  if (!start && !end) return "";
  if (!MONTH_DAY.test(start || "") || !MONTH_DAY.test(end || "")) return "Use MM-DD for both dates, for example 10-01.";
  return "";
}

export function inWindow(window, today) {
  if (!window) return true;
  const now = `${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  return window.start <= window.end ? window.start <= now && now <= window.end : now >= window.start || now <= window.end;
}

// A mood record with its window set, or dropped when both ends are empty.

export function withWindow(record, start, end) {
  const next = { ...record };
  if (start || end) next.window = { start, end };
  else delete next.window;
  return next;
}

export function stateLabel(zone) {
  if (!zone?.state) return "Unknown";
  return zone.state.charAt(0).toUpperCase() + zone.state.slice(1);
}

export function lightText(zone, threshold) {
  if (zone.lux === null || zone.lux === undefined) return "No light sensor, so it counts as dark";
  const lux = Number(zone.lux);
  return `${Number.isFinite(lux) ? Math.round(lux) : zone.lux} lx against ${threshold} lx, so ${zone.dark ? "dark" : "lit"}`;
}

// The bound a zone shows: 0 means the house-wide bound applies.

export function boundValue(raw) {
  const value = Number(raw);
  return Number.isFinite(value) ? value : 0;
}
