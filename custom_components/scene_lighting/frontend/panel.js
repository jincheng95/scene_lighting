// Scene Lighting configurator: the integration's sidebar panel.
//
// Home Assistant sets `hass`, `narrow`, `route` and `panel` on the element.
// Every view talks to the integration over its websocket commands.

import { Api, errorText } from "./lib/api.js";
import { h, replace } from "./lib/dom.js";
import { STYLES } from "./lib/styles.js";
import { AreasView } from "./views/areas.js";
import { DecisionsView } from "./views/decisions.js";
import { DefaultsView } from "./views/defaults.js";
import { LightsView } from "./views/lights.js";
import { PreviewView } from "./views/preview.js";
import { SceneEditorView } from "./views/scene-editor.js";
import { ScenesView } from "./views/scenes.js";
import { TransferView } from "./views/transfer.js";

// mdi:menu
const MENU_PATH = "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z";

const TABS = [
  { id: "scenes", title: "Scenes", View: ScenesView },
  { id: "editor", title: "Scene editor", View: SceneEditorView },
  { id: "lights", title: "Lights", View: LightsView },
  { id: "preview", title: "Preview", View: PreviewView },
  { id: "areas", title: "Areas", View: AreasView },
  { id: "defaults", title: "Defaults", View: DefaultsView },
  { id: "decisions", title: "Decisions", View: DecisionsView },
  { id: "transfer", title: "Import / export", View: TransferView },
];

class SceneLightingPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.api = new Api(() => this._hass);
    this._views = {};
    this._tab = "scenes";
    this._catalogue = null;
    this._lights = null;
    this._images = null;
    this._onBeforeUnload = (ev) => {
      if (this._anyDirty()) {
        ev.preventDefault();
        ev.returnValue = "";
      }
    };
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first && this._built) this._open(this._tab, {});
  }

  get hass() {
    return this._hass;
  }

  set narrow(value) {
    const changed = this.hasAttribute("narrow") !== Boolean(value);
    this.toggleAttribute("narrow", Boolean(value));
    if (changed) this._views[this._tab]?.narrowChanged?.();
  }

  set route(route) {
    const id = String(route?.path || "").replace(/^\//, "").split("/")[0];
    if (TABS.some((t) => t.id === id)) this._tab = id;
  }

  set panel(panel) {
    this._version = panel?.config?.version || "";
  }

  connectedCallback() {
    window.addEventListener("beforeunload", this._onBeforeUnload);
    if (this._built) return;
    this._build();
    if (this._hass) this._open(this._tab, {});
  }

  disconnectedCallback() {
    window.removeEventListener("beforeunload", this._onBeforeUnload);
  }

  // Context shared with the views.

  get ctx() {
    return {
      api: this.api,
      hass: () => this._hass,
      open: (tab, params) => this._open(tab, params || {}),
      toast: (text) => this._toast(text),
      catalogue: (force) => this._loadCatalogue(force),
      lights: (force) => this._loadLights(force),
      images: (force) => this._loadImages(force),
      invalidate: () => {
        this._catalogue = null;
        this._images = null;
      },
      errorText,
    };
  }

  _loadCatalogue(force) {
    if (force || !this._catalogue) this._catalogue = this.api.catalogue().catch((err) => ((this._catalogue = null), Promise.reject(err)));
    return this._catalogue;
  }

  _loadImages(force) {
    if (force || !this._images) this._images = this.api.images().catch((err) => ((this._images = null), Promise.reject(err)));
    return this._images;
  }

  _loadLights(force) {
    if (force || !this._lights) this._lights = this.api.lights().catch((err) => ((this._lights = null), Promise.reject(err)));
    return this._lights;
  }

  _build() {
    this._built = true;
    const menu = h(
      "button",
      { class: "icon-button menu-button", type: "button", "aria-label": "Sidebar", onclick: () => this._toggleMenu() },
      svgIcon(MENU_PATH),
    );
    this._tabsEl = h(
      "nav",
      { class: "tabs", role: "tablist", "aria-label": "Scene Lighting", onkeydown: (ev) => this._tabKey(ev) },
      TABS.map((t) =>
        h(
          "button",
          {
            class: "tab",
            type: "button",
            role: "tab",
            id: `tab-${t.id}`,
            "aria-controls": "tabpanel",
            "data-tab": t.id,
            "aria-selected": String(t.id === this._tab),
            tabindex: t.id === this._tab ? "0" : "-1",
            onclick: () => this._open(t.id, {}),
          },
          t.title,
        ),
      ),
    );
    this._content = h("main", { class: "content", id: "tabpanel", role: "tabpanel", "aria-labelledby": `tab-${this._tab}`, tabindex: "0" });
    this._toastEl = h("div", { class: "toast", role: "status", hidden: true });
    replace(
      this.shadowRoot,
      h("style", null, STYLES),
      h("header", { class: "toolbar" }, menu, h("div", { class: "title" }, "Scene Lighting")),
      this._tabsEl,
      this._content,
      this._toastEl,
    );
  }

  // Arrow keys, Home and End move between tabs and open the one they reach.

  _tabKey(ev) {
    const ids = TABS.map((t) => t.id);
    const at = ids.indexOf(this._tab);
    const next = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: ids.length - 1 }[ev.key];
    if (next === undefined) return;
    ev.preventDefault();
    const id = ids[(next + ids.length) % ids.length];
    this._open(id, {});
    this._tabsEl.querySelector(`[data-tab="${this._tab}"]`)?.focus();
  }

  _toggleMenu() {
    this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
  }

  _anyDirty() {
    return Object.values(this._views).some((v) => v.isDirty?.());
  }

  _open(tab, params) {
    const current = this._views[this._tab];
    const leaving = tab !== this._tab || (params && Object.keys(params).length > 0);
    if (current && leaving && current.isDirty?.()) {
      if (!window.confirm("Discard unsaved changes?")) return;
      current.discard?.();
    }
    this._tab = tab;
    for (const btn of this._tabsEl.children) {
      btn.setAttribute("aria-selected", String(btn.dataset.tab === tab));
      btn.setAttribute("tabindex", btn.dataset.tab === tab ? "0" : "-1");
    }
    this._content.setAttribute("aria-labelledby", `tab-${tab}`);
    const spec = TABS.find((t) => t.id === tab);
    if (!this._views[tab]) this._views[tab] = new spec.View(this.ctx);
    const view = this._views[tab];
    replace(this._content, view.el);
    view.show(params).catch?.((err) => this._toast(errorText(err)));
  }

  _toast(text) {
    this._toastEl.textContent = text;
    this._toastEl.hidden = false;
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => (this._toastEl.hidden = true), 4000);
  }
}

function svgIcon(path) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", path);
  svg.append(p);
  return svg;
}

if (!customElements.get("scene-lighting-panel")) customElements.define("scene-lighting-panel", SceneLightingPanel);
