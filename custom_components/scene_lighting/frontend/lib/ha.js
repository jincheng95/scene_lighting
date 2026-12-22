// Home Assistant's own form elements. Home Assistant loads them with the
// pages that use them, so the panel asks for one of those pages first. Where
// that fails, and in the dev harness, a plain input stands in.

import { datalist } from "./controls.js";
import { h } from "./dom.js";

const WAIT_MS = 4000;
const SELECTOR = "ha-selector";
const ENTITY = "ha-selector-entity";
const PICKERS = [SELECTOR, "ha-icon-picker"].join(",");

const has = (tag) => Boolean(customElements.get(tag));

let loading = null;
let serial = 0;

async function loadConfigPage() {
  const resolver = document.createElement("partial-panel-resolver");
  resolver.hass = { panels: { config: { url_path: "config", component_name: "config" } } };
  resolver._updateRoutes();
  await resolver.routerOptions.routes.config.load();
  await customElements.whenDefined("ha-panel-config");
  await document.createElement("ha-panel-config").routerOptions.routes.automation.load();
  await customElements.whenDefined(SELECTOR);
}

// `ha-selector` fetches the entity selector on its first render. It draws only
// inside Home Assistant's page tree, so the probe goes under the panel.

async function loadEntitySelector(hass, host) {
  const probe = document.createElement(SELECTOR);
  probe.hidden = true;
  probe.style.display = "none";
  Object.assign(probe, { hass, selector: { entity: {} } });
  host.append(probe);
  try {
    await customElements.whenDefined(ENTITY);
  } finally {
    probe.remove();
  }
}

async function load(hass, host) {
  if (!has(SELECTOR) && !has("partial-panel-resolver")) return;
  if (!has(SELECTOR) || !has("ha-icon-picker")) await loadConfigPage();
  if (!has(ENTITY)) await loadEntitySelector(hass, host);
}

// Settles once the pickers can draw, or after a few seconds without them. It never rejects.
// A failed load is tried again on the next call.

export function loadPickers(hass, host) {
  loading ||= Promise.race([load(hass, host), new Promise((resolve) => setTimeout(resolve, WAIT_MS))]).catch((err) => {
    loading = null;
    console.warn("Scene Lighting: Home Assistant's pickers did not load", err);
  });
  return loading;
}

// Hand a new `hass` to the pickers on screen.

export function refreshPickers(root, hass) {
  for (const el of root.querySelectorAll(PICKERS)) el.hass = hass;
}

export function entityName(hass, id) {
  return hass?.states?.[id]?.attributes?.friendly_name || id;
}

// One entity, or a list of them with `multiple`. `onChange` gets an id or "",
// or a list. `domains` narrows the choices; a stored value outside them still
// shows. `exclude` drops ids from the choices.

export function entityPicker({ hass, value, domains, exclude, multiple = false, label, onChange }) {
  if (!has(ENTITY)) return plainEntity({ hass, value, domains, multiple, label, onChange });
  const el = h(SELECTOR, { class: "entity-pick", "aria-label": label });
  el.hass = hass;
  el.selector = {
    entity: {
      multiple,
      ...(domains?.length ? { filter: { domain: domains } } : {}),
      ...(exclude?.length ? { exclude_entities: exclude } : {}),
    },
  };
  el.required = false;
  el.value = multiple ? [...(value || [])] : value || undefined;
  el.addEventListener("value-changed", (ev) => {
    ev.stopPropagation();
    const next = ev.detail.value ?? (multiple ? [] : "");
    el.value = multiple ? next : next || undefined;
    onChange(next);
  });
  return el;
}

function plainEntity({ hass, value, domains, multiple, label, onChange }) {
  if (multiple) {
    return h("textarea", {
      rows: Math.min(12, Math.max(3, (value || []).length + 1)),
      value: (value || []).join("\n"),
      "aria-label": label,
      placeholder: "One entity id per line",
      oninput: (ev) => onChange(ev.target.value.split(/[\n,]/).map((s) => s.trim()).filter(Boolean)),
    });
  }
  const id = `entities-${++serial}`;
  const ids = Object.keys(hass?.states || {}).filter((e) => !domains?.length || domains.includes(e.split(".")[0]));
  return h("span", { class: "entity-pick" }, h("input", { type: "text", class: "wide", value: value || "", list: id, "aria-label": label, placeholder: "domain.object_id", onchange: (ev) => onChange(ev.target.value.trim()) }), datalist(id, ids));
}
