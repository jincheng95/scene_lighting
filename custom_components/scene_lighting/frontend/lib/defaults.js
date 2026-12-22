// Pure logic for the Settings forms: which record an entry edits, and which fields show.

export const DEFAULT_BACKEND = "entities";

export const backendOf = (defaults) => defaults?.state?.backend || DEFAULT_BACKEND;

// The entries of `defaults_help` a view shows: the `only` keys in their order, or all but `except`.

export function helpEntries(help, { only = [], except = [] } = {}) {
  const keys = only.length ? only.filter((k) => k in help) : Object.keys(help).filter((k) => !except.includes(k));
  return Object.fromEntries(keys.map((k) => [k, help[k]]));
}

export const recordOf = (help, key) => help[key]?.record || key;

// Sections and fields that do something under this backend. An emptied section goes.

export function visibleSections(spec, backend) {
  const shows = (x) => !x.backends || x.backends.includes(backend);
  return spec.sections
    .filter(shows)
    .map((s) => ({ ...s, fields: s.fields.filter(shows) }))
    .filter((s) => s.fields.length);
}

// Top-level keys of a record that no help field reaches, in any entry for that record.

export function uncovered(record, help, name) {
  const paths = Object.keys(help)
    .filter((key) => recordOf(help, key) === name)
    .flatMap((key) => help[key].sections.flatMap((s) => s.fields.map((f) => f.path)));
  if (paths.includes("")) return [];
  const tops = new Set(paths.map((p) => p.split(".")[0]));
  return Object.keys(record || {}).filter((k) => !tops.has(k));
}

// What an entity reads now: `{ ok, text }`. Null when the page has no states to ask.

export function liveValue(states, entityId, { unit = "", missing = "" } = {}) {
  if (!states || !entityId) return null;
  const state = states[entityId]?.state;
  if (state === undefined || state === "unknown" || state === "unavailable" || Number.isNaN(Number(state))) return { ok: false, text: missing };
  return { ok: true, text: `Now ${Number(state)}${unit ? ` ${unit}` : ""}` };
}
