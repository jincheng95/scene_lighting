// Label class logic with no DOM. Ranges, steps and texts come from the
// backend's class metadata (`classes` in lights/list); nothing is hardcoded.

export const STATUS = { UNSET: "unset", SET: "set", INVALID: "invalid", CONFLICT: "conflict" };

// The label id a value writes, or null when the value clears the class.

export function labelFor(meta, value) {
  if (value === null || value === undefined) return null;
  if (meta.kind === "numeric") return `${meta.label_pattern.replace("<n>", "")}${value}`;
  if (meta.kind === "toggle") return value ? meta.label : null;
  return value;
}

// Null when the class accepts the value, else a message.

export function validateValue(meta, value) {
  if (value === null || value === undefined) return null;
  if (meta.kind === "numeric") {
    if (typeof value !== "number" || !Number.isInteger(value)) return `${meta.title} takes a whole number.`;
    if (value < meta.min || (meta.max !== null && meta.max !== undefined && value > meta.max)) return `${meta.title} takes ${meta.range_text}.`;
    return null;
  }
  if (meta.kind === "toggle") return typeof value === "boolean" ? null : `${meta.title} is on or off.`;
  return meta.choices.some((c) => c.value === value) ? null : `${meta.title} takes one of ${meta.choices.map((c) => c.value).join(", ")}.`;
}

// Parse a number field. Empty text means "not set".

export function parseNumber(text) {
  const t = String(text ?? "").trim();
  if (t === "") return null;
  return /^-?\d+$/.test(t) ? Number(t) : NaN;
}

// The labels of one class among a light's labels.

export function members(meta, labels) {
  if (meta.kind === "numeric") {
    const prefix = meta.label_pattern.replace("<n>", "");
    return labels.filter((l) => l.startsWith(prefix));
  }
  if (meta.kind === "toggle") {
    const ids = meta.labels || [meta.label];
    return labels.filter((l) => ids.includes(l));
  }
  const ids = meta.choices.map((c) => c.value);
  return labels.filter((l) => ids.includes(l));
}

// Floor and ceiling classes that bound the same level, as in labels.py.

const BOUND_PAIRS = [
  ["bri_floor", "bri_ceiling"],
  ["task_floor", "task_ceiling"],
];

// Per-class state from raw labels, the same rules the backend applies. The
// dev harness uses it; the panel reads the backend's own `classes` state.

export function classState(classes, labels) {
  const out = {};
  for (const meta of classes) {
    const own = members(meta, labels);
    const state = { labels: own, value: null, status: STATUS.UNSET };
    if (meta.kind === "numeric") {
      const prefix = meta.label_pattern.replace("<n>", "");
      const tails = own.map((l) => l.slice(prefix.length));
      const inRange = (n) => n >= meta.min && (meta.max === null || meta.max === undefined || n <= meta.max);
      const numbers = [...new Set(tails.filter((t) => /^\d+$/.test(t)).map(Number).filter(inRange))];
      if (own.length > 1) Object.assign(state, { status: STATUS.INVALID, reason: "duplicate", candidates: numbers });
      else if (own.length === 1 && !/^\d+$/.test(tails[0])) Object.assign(state, { status: STATUS.INVALID, reason: "not_a_number", candidates: [] });
      else if (own.length === 1 && !inRange(Number(tails[0]))) Object.assign(state, { status: STATUS.INVALID, reason: "out_of_range", candidates: [] });
      else if (own.length === 1) Object.assign(state, { status: STATUS.SET, value: Number(tails[0]) });
    } else if (meta.kind === "toggle") {
      Object.assign(state, { status: own.length ? STATUS.SET : STATUS.UNSET, value: own.length > 0 });
    } else if (own.length === 1) {
      Object.assign(state, { status: STATUS.SET, value: own[0] });
    } else if (own.length > 1) {
      state.status = STATUS.CONFLICT;
    }
    out[meta.key] = state;
  }
  for (const [low, high] of BOUND_PAIRS) {
    const floor = out[low];
    const ceiling = out[high];
    if (floor?.status === STATUS.SET && ceiling?.status === STATUS.SET && floor.value > ceiling.value) {
      out[low] = { ...floor, value: null, status: STATUS.INVALID, reason: "floor_above_ceiling", candidates: [floor.value] };
    }
  }
  return out;
}

// Labels after setting one class, as the backend's `relabel` does. A toggle
// turned on that already carries one of its labels keeps them.

export function relabel(meta, labels, value) {
  const own = members(meta, labels);
  if (meta.kind === "toggle" && value === true && own.length) return { labels: [...labels], added: null, removed: [] };
  const added = labelFor(meta, value);
  const kept = labels.filter((l) => !own.includes(l));
  return { labels: added ? [...kept, added] : kept, added, removed: own.filter((l) => l !== added) };
}

// Ways to repair an invalid or conflicting class: keep one value, or clear.

export function repairOptions(meta, state) {
  const keep =
    meta.kind === "numeric"
      ? (state.candidates || []).map((n) => ({ value: n, text: `Keep ${labelFor(meta, n)}` }))
      : state.labels.map((l) => ({ value: l, text: `Keep ${l}` }));
  return [...keep, { value: null, text: "Remove all labels of this class" }];
}

// A short sentence on what a write does to the light's labels.

export function describeWrite(meta, state, value) {
  const next = labelFor(meta, value);
  const drop = state.labels.filter((l) => l !== next);
  const parts = [];
  if (next && !state.labels.includes(next)) parts.push(`writes label ${next}`);
  if (next && state.labels.includes(next) && drop.length === 0) parts.push(`keeps label ${next}`);
  if (drop.length) parts.push(`removes ${drop.join(", ")}`);
  return parts.length ? parts.join(" and ") : "no label";
}

export function formatValue(meta, value) {
  if (value === null || value === undefined) return "not set";
  if (meta.kind === "numeric") return `${value}${meta.unit === "%" ? "%" : meta.unit ? ` ${meta.unit}` : ""}`;
  if (meta.kind === "toggle") return value ? "on" : "off";
  return meta.choices.find((c) => c.value === value)?.title ?? value;
}

// Lights grouped by area, filtered by a search query. Areas keep the
// backend's order; lights with no area come last.

export function groupLights(lights, areas, query = "", { onlyIssues = false, ...facets } = {}) {
  const q = query.trim().toLowerCase();
  const match = (l) =>
    matchesFacets(l, facets) &&
    (!q || l.entity_id.toLowerCase().includes(q) || String(l.name).toLowerCase().includes(q) || l.labels.some((x) => x.toLowerCase().includes(q)));
  const issue = (l) => hasIssue(l);
  const groups = [];
  const known = new Set(areas.map((a) => a.area_id));
  for (const area of [...areas, { area_id: null, name: "No area" }]) {
    const items = lights.filter((l) => (area.area_id === null ? !known.has(l.area_id) : l.area_id === area.area_id)).filter(match);
    const shown = onlyIssues ? items.filter(issue) : items;
    if (shown.length) groups.push({ area_id: area.area_id, name: area.name, icon: area.icon || null, lights: shown });
  }
  return groups;
}

// The white range of a light with adjustable white, or an empty string.

export function whiteRange(light) {
  return (light.abilities || []).includes("white_range") && light.min_kelvin && light.max_kelvin ? `${light.min_kelvin}–${light.max_kelvin} K` : "";
}

// The list filters. `abilities` must all be there; `warm` and `cool` are the
// kelvin a light has to reach at each end of its white range.

export const noFacets = () => ({ abilities: [], warm: null, cool: null, maker: "", protocol: "" });

export function anyFacet(chosen) {
  return Boolean(chosen.abilities?.length || chosen.warm || chosen.cool || chosen.maker || chosen.protocol);
}

const FACETS = {
  maker: (l) => [l.maker].filter(Boolean),
  protocol: (l) => [l.protocol].filter(Boolean),
};

export function matchesFacets(light, chosen) {
  const has = light.abilities || [];
  const white = Boolean(whiteRange(light));
  if (!(chosen.abilities || []).every((a) => has.includes(a))) return false;
  if (chosen.warm && !(white && light.min_kelvin <= chosen.warm)) return false;
  if (chosen.cool && !(white && light.max_kelvin >= chosen.cool)) return false;
  return Object.entries(FACETS).every(([key, read]) => !chosen[key] || read(light).includes(chosen[key]));
}

// The choices of one filter with how many lights each would show under the other filters.

export function facetOptions(lights, facet, chosen = {}) {
  const others = { ...chosen, [facet]: "" };
  const counts = new Map();
  for (const light of lights) {
    const shown = matchesFacets(light, others);
    for (const value of FACETS[facet](light)) counts.set(value, (counts.get(value) || 0) + (shown ? 1 : 0));
  }
  return [...counts.keys()].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).map((value) => ({ value, text: `${value} (${counts.get(value)})` }));
}

// Each ability some light has, and how many lights would show with it chosen as well.

export function abilityOptions(lights, chosen, titles) {
  const shown = lights.filter((l) => matchesFacets(l, chosen));
  const count = (list, value) => list.filter((l) => (l.abilities || []).includes(value)).length;
  return titles.filter((t) => count(lights, t.value)).map((t) => ({ ...t, count: count(shown, t.value), on: (chosen.abilities || []).includes(t.value) }));
}

// The reach of the two white sliders in steps of 100 K, or null when every
// light has the same end. The warm slider rests at its top and the cool one
// at its bottom, where every light passes.

export function whiteLimits(lights) {
  const white = lights.filter(whiteRange);
  const span = (key) => {
    const values = white.map((l) => l[key]);
    const [min, max] = [Math.floor(Math.min(...values) / 100) * 100, Math.ceil(Math.max(...values) / 100) * 100];
    return white.length && max > min ? { min, max } : null;
  };
  return { warm: span("min_kelvin"), cool: span("max_kelvin") };
}

export function hasIssue(light) {
  return Object.values(light.profile?.classes || {}).some((s) => s.status === STATUS.INVALID || s.status === STATUS.CONFLICT);
}

// The toast text for a landed write.

export function writeSummary(done) {
  const parts = [];
  if (done.added) parts.push(`wrote ${done.added}${done.created ? " (new label)" : ""}`);
  if (done.removed?.length) parts.push(`removed ${done.removed.join(", ")}`);
  return parts.length ? parts.join(", ") : "no change";
}

// Which lights the painters read a class on, by its `applies_to`.

const APPLIES = {
  all: () => true,
  wled: (l) => Boolean(l.wled),
  colour: (l) => (l.abilities || []).includes("colour"),
  white_only: (l) => !(l.abilities || []).includes("colour"),
  white_channel: (l) => (l.abilities || []).includes("white_channel"),
  zoned: (l) => Boolean(l.zoned),
};

// The classes the editor shows for one light. A class the painters do not read
// on this light is hidden, unless the light carries one of its labels; then it
// shows with a note.

export function classesFor(classes, light, states) {
  const applies = (m) => (APPLIES[m.applies_to] || APPLIES.all)(light);
  return classes
    .filter((m) => applies(m) || (states[m.key]?.labels || []).length > 0)
    .map((m) => ({ meta: m, note: applies(m) ? "" : "The painters ignore this setting on this kind of light. Clear it to tidy up." }));
}
