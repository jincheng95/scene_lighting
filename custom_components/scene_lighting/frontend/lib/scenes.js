// Pure logic for the Scenes view: grouping, filtering and tile text.

import { roleKey, sceneSource } from "./scene.js";

export const UNLISTED = "\u0000unlisted";

// Scenes grouped under their moods in mood order, then the scenes no mood lists.
// A source filter drops computed moods, whose scenes have no record.

export function sceneGroups(data, { query = "", mood = "", source = "" } = {}) {
  const { moods = {}, scenes = {} } = data;
  const computed = new Set(data.computed_moods || []);
  const q = query.trim().toLowerCase();
  const match = (name) => (!q || name.toLowerCase().includes(q)) && (!source || (scenes[name] && sceneSource(scenes[name]) === source));
  const groups = [];
  for (const [key, record] of Object.entries(moods)) {
    if (mood && mood !== key) continue;
    if (source && computed.has(key)) continue;
    const names = (record.scenes || []).filter(match);
    if (names.length) groups.push({ title: key, mood: key, names, seasonal: Boolean(record.seasonal), computed: computed.has(key) });
  }
  if (!mood || mood === UNLISTED) {
    const listed = new Set(Object.values(moods).flatMap((m) => m.scenes || []));
    const names = Object.keys(scenes).filter((n) => !listed.has(n) && match(n));
    if (names.length) groups.push({ title: "In no mood", mood: "", names, seasonal: false, computed: false });
  }
  return groups;
}

// The tooltip of a scene tile: what the long row used to spell out.

export function tileTitle(name, scene, { mood = "", roles = {}, sourceTitle = (v) => v } = {}) {
  if (!scene) return `${name}: listed in the mood but missing from scenes`;
  const parts = [`bri ${scene.bri}`, `warm ${scene.warm}%`, sourceTitle(sceneSource(scene))];
  if (scene.dominant) parts.push("dominant colour");
  if (scene.effects) parts.push(`${Object.keys(scene.effects).length} effects`);
  if (mood) parts.push(roleKey(mood, name) in roles ? "own role map" : "default roles");
  return `${name}: ${parts.join(" · ")}`;
}

export function computedTitle(name, bounds) {
  if (!bounds) return `${name}: computed within the area's bounds`;
  const bound = (v, unit) => (v ? `${v}${unit}` : "area");
  return `${name}: bri ${bound(bounds.bri_min, "%")}–${bound(bounds.bri_max, "%")} · ${bound(bounds.k_min, " K")}–${bound(bounds.k_max, " K")}`;
}

// Whether an area shows this mood and scene now.

export function isShowing(live, mood, name) {
  return Boolean(live) && live.mood === mood && live.scene === name;
}
