// Playlist logic with no DOM: entries, texts, and the maths of the day and
// year charts. The odds themselves come from the server's simulator.

import { dayText } from "./areas.js";

export const MINUTES = 24 * 60;
export const DEFAULT_FIT = { night: 15, day: 88, tolerance: 15, min_pool: 8 };
export const MAX_WEIGHT = 100;

// The randomizer modes a playlist can stand in for, by what a button does.

export const MODES = [
  ["time_fit", "Time-of-day press", "Plays when a button or script asks for a scene that fits the time of day."],
  ["colorful", "Colourful press", "Plays when a button or script asks for a colourful scene."],
];

export const SPREADS = [
  ["scenes", "Every scene equally", "A mood with many scenes comes up more often."],
  ["moods", "Every mood equally", "The mood is picked first, so a scene in a small mood comes up more often."],
];

export const emptyPlaylist = () => ({ moods: {}, scenes: {}, spread: "scenes", brightness: { ...DEFAULT_FIT }, modes: [] });

export const sceneKey = (mood, scene) => `${mood} / ${scene}`;

// The stored form: a weight of its own, and only the windows that are set.

export function normaliseEntry(entry) {
  const out = { weight: entry?.weight ?? 1 };
  if (entry?.dates) out.dates = { ...entry.dates };
  if (entry?.hours) out.hours = { ...entry.hours };
  return out;
}

// --- Entries; each returns a new record ---------------------------------------

export function setMood(record, mood, entry) {
  const moods = { ...record.moods };
  if (entry) moods[mood] = normaliseEntry(entry);
  else delete moods[mood];
  return { ...record, moods };
}

export function setScene(record, mood, scene, entry) {
  const scenes = { ...record.scenes };
  if (entry) scenes[sceneKey(mood, scene)] = normaliseEntry(entry);
  else delete scenes[sceneKey(mood, scene)];
  return { ...record, scenes };
}

export function sceneIn(record, mood, scene) {
  const own = record.scenes?.[sceneKey(mood, scene)];
  return own ? own.weight > 0 : mood in (record.moods || {});
}

// Put one scene in or out. A scene that already follows its mood needs no entry.

export function toggleScene(record, mood, scene, on) {
  const follows = mood in (record.moods || {});
  if (on) return setScene(record, mood, scene, follows ? null : { weight: 1 });
  return setScene(record, mood, scene, follows ? { weight: 0 } : null);
}

// Take a mood in or out. Its scenes' own entries go with it.

export function toggleMood(record, mood, on) {
  const scenes = Object.fromEntries(Object.entries(record.scenes || {}).filter(([key]) => !key.startsWith(`${mood} / `)));
  return setMood({ ...record, scenes }, mood, on ? { weight: 1 } : null);
}

export function weightOf(text) {
  const value = Number.parseFloat(text);
  return Number.isFinite(value) && value >= 0 && value <= MAX_WEIGHT ? value : null;
}

// What an entry's windows say, or an empty string.

export function whenText(entry) {
  const parts = [];
  if (entry?.dates) parts.push(`${dayText(entry.dates.start)} to ${dayText(entry.dates.end)}`);
  if (entry?.hours) parts.push(`${entry.hours.start} to ${entry.hours.end}`);
  return parts.join(", ");
}

export function summaryText(record) {
  const moods = Object.keys(record.moods || {}).length;
  const alone = Object.entries(record.scenes || {}).filter(([key, e]) => e.weight > 0 && !(key.split(" / ")[0] in (record.moods || {}))).length;
  const parts = [`${moods} ${moods === 1 ? "mood" : "moods"}`];
  if (alone) parts.push(`${alone} more ${alone === 1 ? "scene" : "scenes"}`);
  parts.push(record.brightness ? "follows the sun" : "any brightness");
  return parts.join(" · ");
}

export function nameProblem(name, taken) {
  if (!name.trim()) return "Give the playlist a name.";
  if (taken.includes(name.trim())) return `A playlist named ${name.trim()} exists already.`;
  return null;
}

export function freeName(base, taken) {
  if (!taken.includes(base)) return base;
  let n = 2;
  while (taken.includes(`${base} ${n}`)) n += 1;
  return `${base} ${n}`;
}

// --- Time and dates -----------------------------------------------------------

export function clockText(minute) {
  const pad = (v) => String(v).padStart(2, "0");
  return `${pad(Math.floor(minute / 60))}:${pad(minute % 60)}`;
}

// Day of the year, from 0, and back to YYYY-MM-DD.

export function dayIndex(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 1)) / 86400000);
}

export function dayAt(year, index) {
  return new Date(Date.UTC(year, 0, 1 + index)).toISOString().slice(0, 10);
}

export const daysIn = (year) => dayIndex(`${year}-12-31`) + 1;

export const dateText = (iso) => dayText(iso.slice(5));

// --- Charts -------------------------------------------------------------------

export function percentText(share) {
  if (!share) return "0%";
  const pct = share * 100;
  return pct < 1 ? "<1%" : `${pct < 10 ? +pct.toFixed(1) : Math.round(pct)}%`;
}

// The highest chance in a table of rows, which gets the full colour.

export function peakOf(chance) {
  return Math.max(0, ...Object.values(chance).flat());
}

// A row of cells as one hard-stopped gradient. Zero shows the empty track.

export function rowGradient(values, peak) {
  const n = values.length;
  const colour = (v) => (v > 0 && peak > 0 ? `color-mix(in srgb, var(--primary-color) ${Math.round(18 + (82 * v) / peak)}%, var(--sl-empty))` : "var(--sl-empty)");
  const stops = [];
  for (let i = 0, from = 0; i < n; i = from) {
    while (from < n && colour(values[from]) === colour(values[i])) from += 1;
    stops.push(`${colour(values[i])} ${+((i / n) * 100).toFixed(3)}% ${+((from / n) * 100).toFixed(3)}%`);
  }
  return `linear-gradient(to right, ${stops.join(", ")})`;
}

// The target line and the band around it, in a 100 x 100 box with 0 % at the bottom.

export function bandPaths({ target, low, high }) {
  const n = target.length;
  const at = (i, v) => `${+(((i + 0.5) / n) * 100).toFixed(2)},${+(100 - v).toFixed(2)}`;
  const line = (list) => list.map((v, i) => at(i, v));
  return { line: `M${line(target).join(" L")}`, band: `M${line(high).join(" L")} L${line(low).reverse().join(" L")} Z` };
}

// Runs of moments when nothing fits, as [first, last] indexes.

export function gaps(count) {
  const out = [];
  count.forEach((c, i) => {
    if (c > 0) return;
    if (out.length && out[out.length - 1][1] === i - 1) out[out.length - 1][1] = i;
    else out.push([i, i]);
  });
  return out;
}

export function gapText(sim) {
  const day = gaps(sim.day.count).map(([a, b]) => (b - a + 1 === sim.day.count.length ? "all day" : `${clockText(a * sim.day.step)} to ${clockText(((b + 1) * sim.day.step) % MINUTES)}`));
  if (day.length) return `Nothing can play on this date ${day[0] === "all day" ? "at any hour" : `from ${day.join(" and from ")}`}.`;
  const year = gaps(sim.year.count).map(([a, b]) => `the week of ${dateText(sim.year.dates[a])}${a === b ? "" : ` to the week of ${dateText(sim.year.dates[b])}`}`);
  return year.length ? `At this hour nothing can play in ${year.join(" and in ")}.` : "";
}

const REASONS = {
  left_out: () => "Left out",
  out_of_season: () => "Out of season",
  out_of_hours: () => "Outside its hours",
  too_dim: () => "Too dim now",
  too_bright: () => "Too bright now",
  no_level: () => "No brightness known",
};

export const reasonText = (state) => REASONS[state]?.() || state;

// The scenes that can play, most likely first, and the rest by reason.

export function sortCandidates(candidates) {
  const playing = candidates.filter((c) => c.state === "fits").sort((a, b) => b.chance - a.chance || a.scene.localeCompare(b.scene));
  const resting = candidates.filter((c) => c.state !== "fits").sort((a, b) => a.state.localeCompare(b.state) || a.mood.localeCompare(b.mood));
  return { playing, resting };
}

export function moodChances(candidates) {
  const out = {};
  for (const c of candidates) out[c.mood] = (out[c.mood] || 0) + c.chance;
  return out;
}
