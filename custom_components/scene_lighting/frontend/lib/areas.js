// Pure logic for the Areas view: options, override times and season windows.

export const ADAPTIVE = "Adaptive";
export const SLEEP = "Sleep";
export const BOUNDS = [
  ["min_brightness", "Lowest %", 100, 1],
  ["max_brightness", "Highest %", 100, 1],
  ["min_kelvin", "Warmest K", 10000, 50],
  ["max_kelvin", "Coolest K", 10000, 50],
];

export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
export const DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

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
  if (!MONTH_DAY.test(start || "") || !MONTH_DAY.test(end || "")) return "Pick a month and a day for both dates.";
  return "";
}

// "10-01" as "1 October".

export function dayText(value) {
  const [month, day] = String(value || "").split("-").map(Number);
  return MONTHS[month - 1] ? `${day} ${MONTHS[month - 1]}` : "";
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

// --- State list -------------------------------------------------------------

const SLOT_LABELS = {
  tracker: "Lighting state",
  keep_on: "Keep on",
  keep_off: "Keep off",
  mood: "Mood",
  scene: "Scene",
  lux_threshold: "Light threshold",
  pre_sleep: "Pick before Sleep",
};

const WLED_LABELS = {
  external_preset_change: "WLED preset changed outside",
  ha_preset_requests: "WLED presets asked for",
  exact_preset_active: "WLED exact preset shown",
};

// What a slot is called in the state list. `zoneName` is set when its area has several zones.

export function slotLabel(slot, zoneName = "") {
  let label = SLOT_LABELS[slot.kind];
  if (slot.kind === "bound") label = `Adaptive ${lowerFirst(BOUNDS.find(([name]) => name === slot.name)?.[1] || slot.name)}`;
  if (slot.kind === "season") label = `${slot.name} season`;
  if (slot.kind === "wled") label = WLED_LABELS[slot.name] || slot.name;
  label = label || slot.kind;
  return zoneName ? `${zoneName}: ${lowerFirst(label)}` : label;
}

function lowerFirst(text) {
  return /^[A-Z][a-z]/.test(text) ? text.charAt(0).toLowerCase() + text.slice(1) : text;
}

// The slots of one area in list order, or the house's own when `key` is empty.

export function slotsOf(slots, key) {
  return (slots || []).filter((slot) => (slot.area || "") === key);
}

// A slot's value as the list shows it: an unset value reads as a dash.

export function slotValue(slot) {
  const value = slot.value;
  if (value === null || value === undefined || value === "" || value === "unknown" || value === "unavailable") return "–";
  if (slot.kind === "bound" && Number(value) === 0) return "house limit";
  return String(value);
}

// How long ago an ISO stamp was, in the largest unit that fits.

export function agoText(stamp, now = Date.now()) {
  const at = Date.parse(stamp || "");
  if (Number.isNaN(at)) return "";
  const minutes = Math.max(0, Math.floor((now - at) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)} h ago`;
  return `${Math.floor(minutes / (60 * 24))} d ago`;
}

// --- Area records ------------------------------------------------------------

const AREA_KEY = /^[a-z0-9_]+$/;

// A key from a name: lower case, runs of other characters become one underscore.

export function keyFromName(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

// The HA area that already belongs to another lighting area, by zone id.

export function ownedZones(areas, except = "") {
  const out = {};
  for (const [key, area] of Object.entries(areas || {})) {
    if (key === except) continue;
    for (const zone of area.ha_areas || []) out[zone] = area.name;
  }
  return out;
}

// Problems that stop an area form from saving.

export function areaProblems(form, areas, isNew) {
  const problems = [];
  if (!form.name.trim()) problems.push("Give the area a name.");
  if (isNew && !AREA_KEY.test(form.key)) problems.push("The key takes lower-case letters, digits and underscores.");
  if (isNew && form.key in (areas || {})) problems.push(`An area with the key ${form.key} exists.`);
  if (!form.zones.length) problems.push("Tick at least one Home Assistant area.");
  const threshold = Number(form.lux_threshold);
  if (!Number.isFinite(threshold) || threshold < 0) problems.push("The light threshold is a number from 0.");
  return problems;
}

// The catalogue record an area form stands for. Legacy helper names survive
// for the zones that stay; an empty sensor entry is left out.

export function areaRecord(form, existing = null) {
  const zones = [...form.zones];
  const record = { name: form.name.trim(), ha_areas: zones, lux_threshold: Number(form.lux_threshold) || 0, sleep: Boolean(form.sleep) };
  const presence = {};
  const lux = {};
  for (const zone of zones) {
    const ids = String(form.presence[zone] || "")
      .split(",")
      .map((id) => id.trim())
      .filter(Boolean);
    if (ids.length) presence[zone] = ids;
    const light = String(form.lux[zone] || "").trim();
    if (light) lux[zone] = light;
  }
  if (Object.keys(presence).length) record.presence = presence;
  if (Object.keys(lux).length) record.lux = lux;
  const legacy = {};
  for (const [name, value] of Object.entries(existing?.legacy || {})) {
    if (typeof value === "string") legacy[name] = value;
    else {
      const kept = Object.fromEntries(Object.entries(value).filter(([zone]) => zones.includes(zone)));
      if (Object.keys(kept).length) legacy[name] = kept;
    }
  }
  if (Object.keys(legacy).length) record.legacy = legacy;
  return record;
}
