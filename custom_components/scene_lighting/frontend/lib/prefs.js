// Panel preferences in localStorage, read synchronously so a view applies
// them before its first paint. A browser without storage gets the fallback.

const PREFIX = "scene_lighting.";

export function loadPref(key, fallback, storage = globalThis.localStorage) {
  try {
    const raw = storage?.getItem(PREFIX + key);
    return raw === null || raw === undefined ? fallback : JSON.parse(raw);
  } catch {
    return fallback;
  }
}

export function savePref(key, value, storage = globalThis.localStorage) {
  try {
    storage?.setItem(PREFIX + key, JSON.stringify(value));
  } catch {
    // Private mode or a full quota: the choice lasts until reload.
  }
}

// Which sections of one view are collapsed. Only explicit choices are
// stored; a section nobody touched takes its default.

export class FoldState {
  constructor(view, storage = globalThis.localStorage) {
    this.key = `collapsed.${view}`;
    this.storage = storage;
    this.choices = loadPref(this.key, {}, storage) || {};
  }

  isCollapsed(id, byDefault = false) {
    return id in this.choices ? Boolean(this.choices[id]) : byDefault;
  }

  set(id, collapsed) {
    this.choices[id] = Boolean(collapsed);
    savePref(this.key, this.choices, this.storage);
  }

  setAll(ids, collapsed) {
    for (const id of ids) this.choices[id] = Boolean(collapsed);
    savePref(this.key, this.choices, this.storage);
  }
}
