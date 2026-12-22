// Scenes: a grid of scene tiles under each mood. With an area picked, a tap
// shows the scene there, as the scene browser does, and the pencil opens the
// editor. With no area picked, a tap opens the editor.
//
// A computed mood (the server lists them) has no scene records; its pencil
// opens the bounds under Settings. Images and palettes can be hidden. That
// choice, the picked area and each mood's collapsed state persist in
// localStorage and apply before the first paint.

import { button, sceneThumb, toggleSwitch } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { icon, moodIcon, svgPath } from "../lib/icons.js";
import { loadPref, savePref } from "../lib/prefs.js";
import { VARIANTS } from "../lib/images.js";
import { rgbToHex } from "../lib/scene.js";
import { UNLISTED, computedTitle, isShowing, sceneGroups, tileTitle } from "../lib/scenes.js";

const SHOW_KEY = "scenes.show";
const TARGET_KEY = "scenes.target";

// mdi:pencil
const PENCIL = "M20.71,7.04C21.1,6.65 21.1,6 20.71,5.63L18.37,3.29C18,2.9 17.35,2.9 16.96,3.29L15.12,5.12L18.87,8.87M3,17.25V21H6.75L17.81,9.93L14.06,6.18L3,17.25Z";

export class ScenesView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.query = "";
    this.mood = "";
    this.source = "";
    this.target = loadPref(TARGET_KEY, "");
    this.visible = { images: true, palettes: true, abstract: false, ...loadPref(SHOW_KEY, {}) };
    this.folds = new Folds("scenes");
    this.tiles = [];
    this.found = "";
  }

  // `scene` and `mood` bring one scene's tile into view, whatever the filters were.

  async show({ scene = "", mood = "" } = {}) {
    if (!this.data) replace(this.el, h("div", { class: "loading" }, "Loading catalogue…"));
    try {
      this.data = await this.ctx.catalogue();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    [this.images, this.state] = await Promise.all([this.ctx.images().catch(() => null), this.ctx.api.areasState().catch(() => null)]);
    if (!(this.target in (this.data.areas || {}))) this.target = "";
    this.found = scene;
    if (scene) {
      Object.assign(this, { query: "", mood: "", source: "" });
      this.folds.reveal(mood || UNLISTED);
    }
    this.render();
    if (scene) this.listEl.querySelector(".scene-tile.found")?.scrollIntoView({ block: "center" });
  }

  get live() {
    return this.target ? this.state?.areas?.[this.target] : null;
  }

  sourceTitle(value) {
    return (this.data.scene_sources || []).find((s) => s.value === value)?.title ?? value;
  }

  setVisible(part, on) {
    this.visible[part] = on;
    savePref(SHOW_KEY, this.visible);
    if (part === "abstract") this.renderList();
    else this.listEl.classList.toggle(`hide-${part}`, !on);
  }

  setTarget(key) {
    this.target = key;
    savePref(TARGET_KEY, key);
    this.hintEl.textContent = this.hint();
    this.renderList();
  }

  hint() {
    const area = this.data.areas?.[this.target];
    return area ? `A tap shows the scene in ${area.name}. The pencil opens it for editing.` : "A tap opens a scene for editing. Pick an area to show scenes there instead.";
  }

  render() {
    const { moods, areas = {} } = this.data;
    const search = h("input", {
      type: "search",
      placeholder: "Search scenes",
      value: this.query,
      class: "grow",
      "aria-label": "Search scenes",
      oninput: (ev) => {
        this.query = ev.target.value;
        this.renderList();
      },
    });
    const moodPick = h(
      "select",
      { "aria-label": "Mood", onchange: (ev) => ((this.mood = ev.target.value), this.renderList()) },
      h("option", { value: "", selected: this.mood === "" }, "All moods"),
      Object.keys(moods).map((m) => h("option", { value: m, selected: this.mood === m }, m)),
      h("option", { value: UNLISTED, selected: this.mood === UNLISTED }, "In no mood"),
    );
    const sourcePick = h(
      "select",
      { "aria-label": "Source", onchange: (ev) => ((this.source = ev.target.value), this.renderList()) },
      h("option", { value: "", selected: this.source === "" }, "All sources"),
      (this.data.scene_sources || []).map((s) => h("option", { value: s.value, selected: this.source === s.value }, s.title)),
    );
    const targetPick = Object.keys(areas).length
      ? h(
          "select",
          { "aria-label": "Show scenes in", onchange: (ev) => this.setTarget(ev.target.value) },
          h("option", { value: "", selected: this.target === "" }, "Edit only"),
          Object.entries(areas).map(([key, area]) => h("option", { value: key, selected: this.target === key }, `Show in ${area.name}`)),
        )
      : null;
    this.hintEl = h("span", { class: "muted grow hint" }, this.hint());
    this.listEl = h("div", {
      class: ["scene-list", this.visible.images ? "" : "hide-images", this.visible.palettes ? "" : "hide-palettes"].filter(Boolean).join(" "),
    });
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h(
          "div",
          { class: "row" },
          search,
          moodPick,
          sourcePick,
          targetPick,
          button("New scene", () => this.ctx.open("editor", { create: true, mood: this.mood && this.mood !== UNLISTED ? this.mood : "" }), "primary"),
        ),
        h(
          "div",
          { class: "row" },
          this.hintEl,
          toggleSwitch(this.visible.images, (on) => this.setVisible("images", on), "Images"),
          toggleSwitch(this.visible.abstract, (on) => this.setVisible("abstract", on), "Abstract art"),
          toggleSwitch(this.visible.palettes, (on) => this.setVisible("palettes", on), "Palettes"),
          this.folds.controls(),
        ),
      ),
      this.listEl,
    );
    this.renderList();
  }

  renderList() {
    const groups = sceneGroups(this.data, { query: this.query, mood: this.mood, source: this.source });
    this.folds.reset();
    this.tiles = [];
    replace(
      this.listEl,
      groups.length === 0 ? h("div", { class: "card muted" }, "No scene matches.") : null,
      groups.map((g) =>
        this.folds.section({
          id: g.mood || UNLISTED,
          cls: "card",
          open: Boolean(this.query.trim()),
          header: [
            g.mood ? moodIcon(g.mood, this.data.moods[g.mood]) : icon("mdi:layers-off-outline"),
            h("span", { class: "grow" }, g.title),
            g.seasonal ? h("span", { class: "chip" }, "seasonal") : null,
            g.computed ? h("span", { class: "chip" }, "computed") : null,
            h("span", { class: "muted" }, `${g.names.length}`),
          ],
          body: h("ul", { class: "scene-grid" }, g.names.map((name) => this.tile(name, g))),
        }),
      ),
    );
    this.mark();
  }

  thumb(name) {
    const info = this.images?.images?.[name];
    return sceneThumb(info ? this.ctx.api.imageUrl("thumb", name, info.revision, this.visible.abstract ? { variant: VARIANTS.ABSTRACT } : {}) : "");
  }

  // One tile: the main button, and a pencil beside it while taps apply.

  tile(name, group) {
    const { scenes, wled_roles: roles } = this.data;
    const scene = scenes[name];
    const mood = group.mood;
    const edit = group.computed
      ? () => this.ctx.open("adaptive", { key: "scene_limits" })
      : () => this.ctx.open("editor", scene ? { scene: name, mood } : { scene: name, mood, create: true });
    const applies = Boolean(this.target) && Boolean(mood) && (group.computed || Boolean(scene));
    const title = group.computed
      ? computedTitle(name, this.data.defaults?.areas?.preset_bounds?.[name])
      : tileTitle(name, scene, { mood, roles, sourceTitle: (v) => this.sourceTitle(v) });
    const strip = h("span", { class: "swatches strip" }, (scene?.rgb || []).slice(0, 6).map((c) => colourBar(c)));
    const main = h(
      "button",
      { class: "tile-main", type: "button", title, onclick: applies ? () => this.apply(mood, name) : edit },
      this.thumb(name),
      strip,
      h("span", { class: "tile-name" }, name),
      !scene && !group.computed ? h("span", { class: "chip error" }, "missing") : null,
    );
    const pencil = applies ? h("button", { class: "icon-button tile-edit", type: "button", "aria-label": `Edit ${name}`, onclick: edit }, svgPath(PENCIL)) : null;
    const el = h("li", { class: name === this.found ? "scene-tile found" : "scene-tile" }, main, pencil);
    if (applies) this.tiles.push({ el, main, mood, name });
    return el;
  }

  // Ring the tile the picked area shows.

  mark() {
    for (const { el, main, mood, name } of this.tiles) {
      const on = isShowing(this.live, mood, name);
      el.classList.toggle("showing", on);
      main.setAttribute("aria-pressed", String(on));
    }
  }

  async apply(mood, name) {
    const key = this.target;
    const area = this.data.areas[key];
    try {
      await this.ctx.api.pickScene(key, mood, name);
    } catch (err) {
      this.ctx.toast(this.ctx.errorText(err));
      return;
    }
    this.ctx.toast(`${area.name} now shows ${mood} / ${name}`);
    this.state = await this.ctx.api.areasState().catch(() => this.state);
    this.mark();
  }
}

function colourBar(rgb) {
  const el = h("span", { class: "swatch" });
  el.style.background = rgbToHex(rgb);
  return el;
}
