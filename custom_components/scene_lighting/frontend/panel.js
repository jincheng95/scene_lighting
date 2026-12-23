// Scene Lighting configurator: the integration's sidebar panel.
//
// Home Assistant sets `hass`, `narrow`, `route` and `panel` on the element.
// Every view talks to the integration over its websocket commands.

import { Api, errorText } from "./lib/api.js";
import { fire, h, replace } from "./lib/dom.js";
import { loadPickers, refreshPickers } from "./lib/ha.js";
import { STYLES } from "./lib/styles.js";
import { svgPath } from "./lib/icons.js";
import { AreaDialog } from "./views/area-dialog.js";
import { AreasView } from "./views/areas.js";
import { DecisionsView } from "./views/decisions.js";
import { DefaultsView } from "./views/defaults.js";
import { GroupView } from "./views/group.js";
import { HouseView } from "./views/house.js";
import { LightsView } from "./views/lights.js";
import { MoodsView } from "./views/moods.js";
import { PlaylistsView } from "./views/playlists.js";
import { PreviewView } from "./views/preview.js";
import { SceneEditorView } from "./views/scene-editor.js";
import { ScenesView } from "./views/scenes.js";
import { SeasonsView } from "./views/seasons.js";
import { TransferView } from "./views/transfer.js";

// mdi:menu
const MENU_PATH = "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z";

// mdi:close
const CLOSE_PATH = "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z";

// The entries with a part of their own in Settings. Defaults holds the rest.

const ADAPTIVE = ["adaptive", "scene_limits", "lut"];
const OWN_PART = [...ADAPTIVE, "area_state", "sleep", "wled_roles"];

// A tab is one view, or a group of parts behind segments. `options` go to a part's view.

const TABS = [
  {
    id: "scenes",
    title: "Scenes",
    parts: [
      { id: "scenes", title: "Scenes", View: ScenesView },
      { id: "moods", title: "Moods", View: MoodsView },
      { id: "seasons", title: "Seasons", View: SeasonsView },
    ],
  },
  { id: "playlists", title: "Playlists", View: PlaylistsView },
  { id: "areas", title: "Areas", View: AreasView },
  { id: "lights", title: "Lights", View: LightsView },
  {
    id: "inspect",
    title: "Inspect",
    parts: [
      { id: "preview", title: "Preview", View: PreviewView },
      { id: "decisions", title: "Decisions", View: DecisionsView },
    ],
  },
  {
    id: "settings",
    title: "Settings",
    parts: [
      { id: "adaptive", title: "Adaptive", View: DefaultsView, options: { only: ADAPTIVE } },
      { id: "sleep", title: "Sleep", View: DefaultsView, options: { only: ["sleep"] } },
      { id: "scene-browser", title: "Scene browser", View: DefaultsView, options: { only: ["area_state"] } },
      { id: "wled-effects", title: "WLED effects", View: DefaultsView, options: { only: ["wled_roles"] } },
      { id: "defaults", title: "Defaults", View: DefaultsView, options: { except: OWN_PART } },
      { id: "house", title: "House", View: HouseView },
      { id: "transfer", title: "Import / export", View: TransferView },
    ],
  },
];

// Views that open in the dialog, by the id `ctx.open` takes.

const DIALOGS = {
  editor: { title: "Scene", View: SceneEditorView },
  area: { title: "Lighting area", View: AreaDialog },
};

// The tab an id names, and the part inside it. An id that names both means the part.

export function resolveTab(id) {
  for (const tab of TABS) {
    if (tab.parts?.some((p) => p.id === id)) return [tab.id, { part: id }];
    if (tab.id === id) return [tab.id, {}];
  }
  return [null, {}];
}

class SceneLightingPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.api = new Api(() => this._hass);
    this._views = {};
    this._dialogViews = {};
    this._dialogView = null;
    this._startParams = {};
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
    const last = this._hass;
    const first = !last;
    this._hass = hass;
    if (last && ["entities", "devices", "areas", "locale"].some((key) => last[key] !== hass[key])) refreshPickers(this.shadowRoot, hass);
    if (first && this._built) this._show(this._tab, this._startParams);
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
    const [tab, params] = resolveTab(id);
    if (tab) [this._tab, this._startParams] = [tab, params];
  }

  set panel(panel) {
    this._version = panel?.config?.version || "";
  }

  connectedCallback() {
    window.addEventListener("beforeunload", this._onBeforeUnload);
    if (this._built) return;
    this._build();
    if (this._hass) this._show(this._tab, this._startParams);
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
      close: () => this._closeDialog(),
      ha: (path) => this._leave(path),
      entity: (entityId, view) => fire(this, "hass-more-info", { entityId, ...(view ? { view } : {}) }),
      toast: (text) => this._toast(text),
      catalogue: (force) => this._loadCatalogue(force),
      lights: (force) => this._loadLights(force),
      images: (force) => this._loadImages(force),
      invalidate: () => {
        this._catalogue = null;
        this._images = null;
      },
      pickers: () => loadPickers(this._hass, this.shadowRoot),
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
      svgPath(MENU_PATH),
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
            onclick: () => this._show(t.id, {}),
          },
          t.title,
        ),
      ),
    );
    this._content = h("main", { class: "content", id: "tabpanel", role: "tabpanel", "aria-labelledby": `tab-${this._tab}`, tabindex: "0" });
    this._toastEl = h("div", { class: "toast", role: "status", hidden: true });
    this._dialogTitle = h("h2", { class: "dialog-title", id: "dialog-title" });
    this._dialogBody = h("div", { class: "dialog-body" });
    this._dialog = h(
      "dialog",
      {
        class: "dialog",
        "aria-labelledby": "dialog-title",
        oncancel: (ev) => (ev.preventDefault(), this._closeDialog()),

        // A click that starts and ends on the backdrop closes; a drag out of a field does not.

        onmousedown: (ev) => (this._downOnBackdrop = ev.target === this._dialog),
        onclick: (ev) => ev.target === this._dialog && this._downOnBackdrop && this._closeDialog(),
      },
      h(
        "div",
        { class: "dialog-frame" },
        h(
          "header",
          { class: "dialog-head" },
          this._dialogTitle,
          h("button", { class: "icon-button", type: "button", "aria-label": "Close", onclick: () => this._closeDialog() }, svgPath(CLOSE_PATH)),
        ),
        this._dialogBody,
      ),
    );
    replace(
      this.shadowRoot,
      h("style", null, STYLES),
      h("header", { class: "toolbar" }, menu, h("div", { class: "title" }, "Scene Lighting")),
      this._tabsEl,
      this._content,
      this._dialog,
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
    this._show(id, {});
    this._tabsEl.querySelector(`[data-tab="${this._tab}"]`)?.focus();
  }

  _toggleMenu() {
    this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
  }

  // A Home Assistant page outside the panel.

  _leave(path) {
    if (this._anyDirty() && !window.confirm("Discard unsaved changes?")) return;
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  _anyDirty() {
    return Object.values(this._views).some((v) => v.isDirty?.()) || Boolean(this._dialogView?.isDirty?.());
  }

  // A view in the modal dialog. Closing it redraws the tab underneath.

  _openDialog(id, params) {
    if (!this._closeDialog(true)) return;
    const spec = DIALOGS[id];
    if (!this._dialogViews[id]) this._dialogViews[id] = new spec.View(this.ctx);
    const view = this._dialogViews[id];
    this._dialogView = view;
    this._dialogTitle.textContent = spec.title;
    replace(this._dialogBody, view.el);
    this._dialog.showModal();
    view.show(params).catch?.((err) => this._toast(errorText(err)));
  }

  // False when the user keeps unsaved changes. `quiet` skips the redraw underneath.

  _closeDialog(quiet = false) {
    const view = this._dialogView;
    if (!view) return true;
    if (view.isDirty?.()) {
      if (!window.confirm("Discard unsaved changes?")) return false;
    }
    view.discard?.();
    this._dialogView = null;
    this._dialog.close();
    replace(this._dialogBody);
    if (!quiet) this._views[this._tab]?.show({}).catch?.((err) => this._toast(errorText(err)));
    return true;
  }

  _open(id, params) {
    if (id in DIALOGS) return this._openDialog(id, params);
    const [tab, extra] = resolveTab(id);
    if (tab) this._show(tab, { ...params, ...extra });
  }

  // Opens a tab. Without a part, a tab that has parts returns to its last one.

  _show(tab, params) {
    if (!this._closeDialog(true)) return;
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
    if (!this._views[tab]) this._views[tab] = spec.parts ? new GroupView(this.ctx, spec.parts) : new spec.View(this.ctx);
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

if (!customElements.get("scene-lighting-panel")) customElements.define("scene-lighting-panel", SceneLightingPanel);
